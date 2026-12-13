from __future__ import annotations

import asyncio
import logging
import time
import uuid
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
from .dialogue.planner import Action, Planner
from .dialogue.responder import Responder
from .dialogue.script import InterviewScript
from .dialogue.transcript import Turn
from .dialogue.understanding import Understander
from .providers.base import LLM, STT, TTS, Transcription
from .report.writer import Evidence, build_report, write_report

logger = logging.getLogger(__name__)

JsonSender = Callable[[dict], Awaitable[None]]
AudioSender = Callable[[bytes], Awaitable[None]]


class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ENDED = "ended"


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
        barge_in: bool = False,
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
        self._barge_in = barge_in
        self._min_rms = min_rms
        self._clock = clock
        self.state = State.IDLE
        self.history: list[Turn] = []
        self.evidence: list[Evidence] = []
        self.ttfa_ms: list[int] = []
        self.report_paths: tuple[Path, Path] | None = None
        self._task: asyncio.Task | None = None
        self._carry = b""
        self._carry_ms = 0
        self._pending = b""
        self._pending_ms = 0
        self._track_playback = False
        self._playing = False
        self._audio_sent = 0
        self._t_end: float | None = None
        self._started_at: datetime | None = None
        self._closed = False
        self._finished = False
        self._lock = asyncio.Lock()

    async def start(self, playback_ack: bool = False) -> None:
        if self.state is not State.IDLE:
            return
        self._track_playback = playback_ack
        self.state = State.SPEAKING
        self._started_at = datetime.now(timezone.utc)
        await self._send(
            {
                "type": "ready",
                "interviewer": self.script.interviewer_name,
                "title": self.script.title,
                "company": self.script.company,
                "role": self.script.role,
            }
        )
        action = self.planner.start()
        self._t_end = None
        self._launch(self._guard(self._agent_turn(action, "")))

    async def on_audio(self, data: bytes) -> None:
        if self._closed or self.state in (State.IDLE, State.ENDED):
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
        if self._closed or self.state is not State.LISTENING or not self._pending:
            return
        logger.info("playback finished, answering queued speech")
        await self._start_pending_turn()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self._cancel_task()
        status = self._final_status() if self.planner.state.finished else "incomplete"
        await self._finish(status)

    async def wait_idle(self) -> None:
        while self._task is not None and not self._task.done():
            await asyncio.gather(self._task, return_exceptions=True)

    def _final_status(self) -> str:
        return "terminated" if self.planner.state.terminated else "completed"

    def _audible(self) -> bool:
        if self.state is State.SPEAKING:
            return True
        return self._track_playback and self._playing

    def _merge_pending(self) -> None:
        if self._pending:
            self._carry = self._pending + self._carry
            self._carry_ms += self._pending_ms
            self._pending = b""
            self._pending_ms = 0

    async def _start_pending_turn(self) -> None:
        self._merge_pending()
        self._t_end = self._clock()
        await self._set_state(State.THINKING)
        self._launch(self._guard(self._utterance_turn(self._carry, self._carry_ms)))

    async def _on_speech_start(self) -> None:
        if self._audible() and not self._barge_in:
            logger.info("speech start while the agent is audible: not interrupting")
            return
        logger.info("speech start (state=%s)", self.state.value)
        await self._send({"type": "user_speaking"})
        self._playing = False
        if self.state in (State.SPEAKING, State.THINKING):
            logger.info("cancelling current task")
            await self._cancel_task()
            if self.state is State.ENDED:
                return
            if self.planner.state.finished:
                await self._finish(self._final_status())
                return
            await self._set_state(State.LISTENING)

    async def _on_speech_end(self, event: TurnEvent) -> None:
        if self._audible() and not self._barge_in:
            self._pending += event.pcm
            self._pending_ms += event.speech_ms
            logger.info(
                "queued %d ms of speech until the agent finishes", self._pending_ms
            )
            return
        logger.info("speech end (%d ms of speech)", event.speech_ms)
        if self._task is not None and not self._task.done():
            await self._cancel_task()
        self._merge_pending()
        self._carry += event.pcm
        self._carry_ms += event.speech_ms
        self._t_end = self._clock()
        await self._set_state(State.THINKING)
        self._launch(self._guard(self._utterance_turn(self._carry, self._carry_ms)))

    async def _utterance_turn(self, pcm: bytes, speech_ms: int) -> None:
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
            await self._set_state(State.LISTENING)
            return
        question = self.planner.current
        if question is None:
            await self._finish(self._final_status())
            return
        understanding = await self.understander.understand(
            text, question, self.planner.uncovered(question), self.history
        )
        logger.info(
            "intent=%s covered=%s fact_topic=%s",
            understanding.intent.value,
            understanding.covered_points,
            understanding.fact_topic,
        )
        self._carry = b""
        self._carry_ms = 0
        self.history.append(Turn("candidate", text))
        for point in understanding.covered_points:
            self.evidence.append(Evidence(question.id, point, text))
        action = self.planner.next(understanding)
        logger.info("action=%s", action.type.value)
        await self._send({"type": "transcript", "speaker": "candidate", "text": text})
        await self._agent_turn(action, text)

    async def _agent_turn(self, action: Action, candidate_text: str) -> None:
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
                await self._send({"type": "agent_text", "text": sentence})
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
        if self.planner.state.finished:
            await self._finish(self._final_status())
            return
        if self._pending and not (self._track_playback and self._playing):
            await self._start_pending_turn()
            return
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

    def _launch(self, coro: Awaitable[None]) -> None:
        task = asyncio.ensure_future(coro)
        task.add_done_callback(self._log_task)
        self._task = task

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
            await self._send(
                {
                    "type": "error",
                    "message": "Technical problem on our side. Please repeat that.",
                    "detail": str(exc)[:200],
                }
            )
            if self.state is not State.ENDED:
                await self._set_state(State.LISTENING)

    async def _cancel_task(self) -> None:
        task = self._task
        self._task = None
        if task is not None and not task.done():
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
