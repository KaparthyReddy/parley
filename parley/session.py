from __future__ import annotations

import asyncio
import copy
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable

from .audio.quality import DEFAULT_MIN_RMS, judge_utterance, loud_rms
from .audio.turn_detector import (
    SpeechDetector,
    TurnConfig,
    TurnDetector,
    TurnEvent,
    TurnEventType,
)
from .config import ROOT
from .dialogue.planner import Action, Intent, Planner, PlannerState, Understanding
from .dialogue.responder import Responder
from .dialogue.script import InterviewScript, Question
from .dialogue.transcript import Turn
from .dialogue.understanding import InterjectionKind, Understander
from .providers.base import LLM, STT, TTS, Transcription
from .report.writer import Evidence, build_report, write_report

logger = logging.getLogger(__name__)

JsonSender = Callable[[dict], Awaitable[None]]
AudioSender = Callable[[bytes], Awaitable[None]]

INTERRUPT_LIMIT = 0.5


class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    TRANSCRIBING = "transcribing"
    REVIEW = "review"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ENDED = "ended"


@dataclass
class Snapshot:
    planner_state: PlannerState
    candidate_text: str
    history_len: int
    evidence_len: int


class InterviewSession:
    def __init__(
        self,
        script: InterviewScript,
        llm: LLM,
        stt: STT,
        tts: TTS,
        send_json: JsonSender,
        send_audio: AudioSender,
        *,
        vad: SpeechDetector | None = None,
        turn_config: TurnConfig | None = None,
        report_dir: str | Path | None = None,
        review: bool = False,
        min_rms: float = DEFAULT_MIN_RMS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.script = script
        self.session_id = uuid.uuid4().hex
        self.planner = Planner(script)
        self.understander = Understander(llm, script)
        self.responder = Responder(llm, script)
        self.stt = stt
        self.tts = tts
        self._send_json = send_json
        self._send_audio = send_audio
        if vad is None:
            from .audio.vad import FrameVAD

            vad = FrameVAD()
            logger.info("vad backend: %s", vad.backend)
        self._detector = TurnDetector(vad, turn_config)
        self._report_dir = Path(report_dir) if report_dir else ROOT / "reports"
        self._review = review
        self._min_rms = min_rms
        self._clock = clock
        self.state = State.IDLE
        self.history: list[Turn] = []
        self.evidence: list[Evidence] = []
        self.ttfa_ms: list[int] = []
        self.report_paths: tuple[Path, Path] | None = None
        self._agent_task: asyncio.Task | None = None
        self._work_task: asyncio.Task | None = None
        self._carry = b""
        self._carry_ms = 0
        self._draft = ""
        self._interject = False
        self._deferred_finish = False
        self._snapshot: Snapshot | None = None
        self._turn_no = 0
        self._track_playback = False
        self._playing = False
        self._audio_sent = 0
        self._t_end: float | None = None
        self._started_at: datetime | None = None
        self._closed = False
        self._finished = False
        self._lock = asyncio.Lock()

    async def start(self, playback_ack: bool = False, review: bool | None = None) -> None:
        if self.state is not State.IDLE:
            return
        self._track_playback = playback_ack
        if review is not None:
            self._review = review
        self.state = State.SPEAKING
        self._started_at = datetime.now(timezone.utc)
        await self._send(
            {
                "type": "ready",
                "interviewer": self.script.interviewer_name,
                "title": self.script.title,
                "company": self.script.company,
                "role": self.script.role,
                "review": self._review,
            }
        )
        action = self.planner.start()
        self._t_end = None
        self._start_agent(action, "")

    async def on_audio(self, data: bytes) -> None:
        if self._closed or self.state in (State.IDLE, State.ENDED):
            return
        if self.state is State.THINKING or self._audible():
            self._detector.reset()
            return
        for event in self._detector.feed(data):
            if self.state is State.ENDED:
                return
            if event.type is TurnEventType.SPEECH_START:
                await self._on_speech_start()
            elif event.type is TurnEventType.SPEECH_END:
                await self._on_speech_end(event)
            elif event.type is TurnEventType.DISCARDED:
                logger.info("blip discarded (%d ms of speech)", event.speech_ms)

    async def on_playback_idle(self, count: int) -> None:
        if not self._track_playback or count < self._audio_sent:
            return
        self._playing = False

    async def on_confirm(self) -> None:
        if self.state is not State.REVIEW or not self._draft:
            return
        text = self._draft
        self._draft = ""
        self._carry = b""
        self._carry_ms = 0
        await self._set_state(State.THINKING)
        self._launch_work(self._commit(text))

    async def on_retry(self) -> None:
        if self.state not in (State.REVIEW, State.LISTENING, State.TRANSCRIBING):
            return
        await self._cancel_work()
        self._carry = b""
        self._carry_ms = 0
        self._draft = ""
        self._detector.reset()
        await self._send({"type": "draft_cleared"})
        await self._set_state(State.LISTENING)

    async def on_interrupt(self, progress: float | None = None) -> None:
        if self._interject:
            return
        too_late = progress is not None and progress >= INTERRUPT_LIMIT
        possible = (
            not self._closed
            and self.state in (State.SPEAKING, State.LISTENING)
            and (self._agent_running() or (self._track_playback and self._playing))
        )
        if too_late or not possible:
            await self._send({"type": "interject_end", "result": "denied"})
            return
        self._interject = True
        self._carry = b""
        self._carry_ms = 0
        self._draft = ""
        self._detector.reset()
        await self._set_state(State.LISTENING)
        await self._send({"type": "interject", "active": True})

    async def on_interrupt_cancel(self) -> None:
        if not self._interject:
            return
        await self._cancel_work()
        self._detector.reset()
        await self._end_interject("resume")

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._cancel_work()
        await self._cancel_agent()
        status = self._final_status() if self.planner.state.finished else "incomplete"
        await self._finish(status)

    async def wait_idle(self) -> None:
        while True:
            tasks = [
                t
                for t in (self._work_task, self._agent_task)
                if t is not None and not t.done()
            ]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)

    def _final_status(self) -> str:
        return "terminated" if self.planner.state.terminated else "completed"

    def _audible(self) -> bool:
        if self._interject:
            return False
        if self.state is State.SPEAKING:
            return True
        return self._track_playback and self._playing

    def _agent_running(self) -> bool:
        task = self._agent_task
        return (
            task is not None
            and not task.done()
            and task is not asyncio.current_task()
        )

    async def _on_speech_start(self) -> None:
        if self.state is State.TRANSCRIBING:
            await self._cancel_work()
        elif self.state is State.REVIEW:
            await self._send({"type": "draft_pending"})
        if self.state is not State.LISTENING:
            await self._set_state(State.LISTENING)
        await self._send({"type": "user_speaking"})

    async def _on_speech_end(self, event: TurnEvent) -> None:
        logger.info("speech end (%d ms of speech)", event.speech_ms)
        self._carry += event.pcm
        self._carry_ms += event.speech_ms
        await self._set_state(State.TRANSCRIBING)
        self._launch_work(self._transcribe())

    async def _transcribe(self) -> None:
        pcm, speech_ms = self._carry, self._carry_ms
        result = await self.stt.transcribe(pcm)
        if isinstance(result, Transcription):
            raw = result.text
            dropped = result.dropped_segments
        else:
            raw = str(result or "")
            dropped = 0
        rms = loud_rms(pcm)
        logger.info(
            "stt (%d ms speech, rms %.0f, dropped segments %d): %r",
            speech_ms,
            rms,
            dropped,
            raw,
        )
        text, reason = judge_utterance(raw, speech_ms, rms, min_rms=self._min_rms)
        if reason is not None:
            logger.info("dropped (%s)", reason)
            self._carry = b""
            self._carry_ms = 0
            self._draft = ""
            await self._send({"type": "draft_cleared"})
            await self._set_state(State.LISTENING)
            return
        if self._review:
            self._draft = text
            await self._set_state(State.REVIEW)
            await self._send(
                {"type": "draft", "text": text, "interjection": self._interject}
            )
            return
        self._carry = b""
        self._carry_ms = 0
        await self._set_state(State.THINKING)
        await self._commit(text)

    async def _commit(self, text: str) -> None:
        self._t_end = self._clock()
        if self._interject:
            await self._interjection_turn(text)
        else:
            await self._answer_turn(text)

    async def _answer_turn(
        self, text: str, *, shown: str | None = None, added: bool = False
    ) -> None:
        question = self.planner.current
        if question is None:
            await self._finish(self._final_status())
            return
        snapshot = Snapshot(
            copy.deepcopy(self.planner.state),
            text,
            len(self.history),
            len(self.evidence),
        )
        understanding = await self.understander.understand(
            text, question, self.planner.uncovered(question), self.history
        )
        await self._apply(
            question, text, understanding, snapshot, shown=shown, added=added
        )

    async def _apply(
        self,
        question: Question,
        text: str,
        understanding: Understanding,
        snapshot: Snapshot | None,
        *,
        shown: str | None = None,
        added: bool = False,
    ) -> None:
        logger.info(
            "intent=%s covered=%s fact_topic=%s",
            understanding.intent.value,
            understanding.covered_points,
            understanding.fact_topic,
        )
        self.history.append(Turn("candidate", text))
        for point in understanding.covered_points:
            self.evidence.append(Evidence(question.id, point, text))
        self._snapshot = snapshot if understanding.intent is Intent.ANSWER else None
        action = self.planner.next(understanding)
        logger.info("action=%s", action.type.value)
        await self._send(
            {
                "type": "transcript",
                "speaker": "candidate",
                "text": shown if shown is not None else text,
                "added": added,
            }
        )
        self._start_agent(action, text)

    async def _interjection_turn(self, text: str) -> None:
        snapshot = self._snapshot
        question = self.planner.current
        if question is None:
            index = snapshot.planner_state.index if snapshot else len(self.script.questions) - 1
            question = self.script.questions[min(index, len(self.script.questions) - 1)]
        previous = snapshot.candidate_text if snapshot else ""
        result = await self.understander.interject(
            text, question, previous, self.history
        )
        logger.info(
            "interjection=%s fact_topic=%s", result.kind.value, result.fact_topic
        )
        kind = result.kind

        if kind is InterjectionKind.IGNORE:
            await self._send(
                {
                    "type": "transcript",
                    "speaker": "candidate",
                    "text": text,
                    "ignored": True,
                }
            )
            await self._end_interject("resume")
            return

        await self._cancel_agent()
        self._deferred_finish = False

        if kind is InterjectionKind.ADDITION:
            if snapshot is not None:
                self._restore(snapshot)
                await self._end_interject("revise")
                combined = f"{snapshot.candidate_text} {text}".strip()
                await self._answer_turn(combined, shown=text, added=True)
            else:
                await self._end_interject("replace")
                await self._answer_turn(text)
            return

        await self._end_interject("replace")
        current = self.planner.current
        if current is None:
            await self._finish(self._final_status())
            return
        understanding = Understanding(
            Intent(kind.value), fact_topic=result.fact_topic, utterance=text
        )
        await self._apply(current, text, understanding, None)

    def _restore(self, snapshot: Snapshot) -> None:
        self.planner.state = copy.deepcopy(snapshot.planner_state)
        del self.history[snapshot.history_len :]
        del self.evidence[snapshot.evidence_len :]
        self._snapshot = None

    async def _end_interject(self, result: str) -> None:
        if not self._interject:
            return
        self._interject = False
        self._carry = b""
        self._carry_ms = 0
        self._draft = ""
        await self._send({"type": "interject_end", "result": result})
        if result != "resume":
            return
        if self._deferred_finish:
            self._deferred_finish = False
            await self._finish(self._final_status())
            return
        if self.state is not State.ENDED:
            await self._set_state(
                State.SPEAKING if self._agent_running() else State.LISTENING
            )

    def _start_agent(self, action: Action, candidate_text: str) -> None:
        task = asyncio.ensure_future(
            self._guard(self._agent_turn(action, candidate_text))
        )
        task.add_done_callback(self._log_task)
        self._agent_task = task

    async def _agent_turn(self, action: Action, candidate_text: str) -> None:
        self._turn_no += 1
        turn = self._turn_no
        if not self._interject:
            await self._set_state(State.SPEAKING)
        spoken: list[str] = []
        interrupted = False
        first = True
        try:
            async for sentence in self.responder.respond(
                action, candidate_text=candidate_text, history=self.history
            ):
                audio = await self._synthesize(sentence)
                if first:
                    first = False
                    await self._record_ttfa()
                await self._send(
                    {
                        "type": "agent_text",
                        "text": sentence,
                        "audio": bool(audio),
                        "turn": turn,
                    }
                )
                if audio:
                    await self._send_bytes(audio)
                spoken.append(sentence)
        except asyncio.CancelledError:
            interrupted = True
            raise
        finally:
            if spoken:
                text = " ".join(spoken)
                if interrupted:
                    text += " [interrupted]"
                self.history.append(Turn("interviewer", text))
        await self._send({"type": "agent_turn_end", "turn": turn})
        if self.planner.state.finished:
            if self._interject:
                self._deferred_finish = True
                return
            await self._finish(self._final_status())
            return
        if not self._interject:
            await self._set_state(State.LISTENING)

    async def _record_ttfa(self) -> None:
        if self._t_end is None:
            return
        ttfa = int((self._clock() - self._t_end) * 1000)
        self._t_end = None
        self.ttfa_ms.append(ttfa)
        await self._send({"type": "metrics", "ttfa_ms": ttfa})

    async def _synthesize(self, text: str) -> bytes:
        try:
            chunks = [chunk async for chunk in self.tts.synthesize(text)]
        except Exception as exc:
            logger.warning("tts failed: %s", exc)
            await self._send({"type": "error", "message": "tts unavailable"})
            return b""
        return b"".join(chunks)

    async def _finish(self, status: str) -> None:
        if self._finished:
            return
        self._finished = True
        self.state = State.ENDED
        report_name = None
        if self._started_at is not None and any(
            t.speaker == "candidate" for t in self.history
        ):
            report = build_report(
                self.script,
                self.planner,
                self.history,
                self.evidence,
                self.ttfa_ms,
                status=status,
                session_id=self.session_id,
                started_at=self._started_at,
            )
            self.report_paths = await asyncio.to_thread(
                write_report, report, self._report_dir
            )
            report_name = self.report_paths[1].name
            logger.info("report written: %s", report_name)
        await self._send({"type": "ended", "status": status, "report": report_name})

    def _launch_work(self, coro: Awaitable[None]) -> None:
        old = self._work_task
        if old is not None and not old.done() and old is not asyncio.current_task():
            old.cancel()
        task = asyncio.ensure_future(self._guard(coro))
        task.add_done_callback(self._log_task)
        self._work_task = task

    @staticmethod
    def _log_task(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("session task failed", exc_info=exc)

    async def _guard(self, coro: Awaitable[None]) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("turn failed")
            self._carry = b""
            self._carry_ms = 0
            self._draft = ""
            await self._send(
                {
                    "type": "error",
                    "message": "Technical problem on our side. Please repeat that.",
                    "detail": str(exc)[:200],
                }
            )
            await self._send({"type": "draft_cleared"})
            if self.state is State.ENDED:
                return
            if self._interject:
                await self._end_interject("resume")
                return
            if not self._agent_running():
                await self._set_state(State.LISTENING)

    async def _cancel_work(self) -> None:
        task = self._work_task
        self._work_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _cancel_agent(self) -> None:
        task = self._agent_task
        self._agent_task = None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _set_state(self, state: State) -> None:
        self.state = state
        await self._send({"type": "state", "state": state.value})

    async def _send(self, event: dict) -> None:
        async with self._lock:
            try:
                await self._send_json(event)
            except Exception as exc:
                logger.debug("send failed: %s", exc)

    async def _send_bytes(self, data: bytes) -> None:
        async with self._lock:
            try:
                await self._send_audio(data)
                self._audio_sent += 1
                self._playing = True
            except Exception as exc:
                logger.debug("audio send failed: %s", exc)
