from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from .vad import FRAME_MS, Framer

TAIL_KEEP_FRAMES = 5


class SpeechDetector(Protocol):
    def is_speech(self, frame: bytes) -> bool: ...


class TurnEventType(str, Enum):
    SPEECH_START = "speech_start"
    SPEECH_END = "speech_end"
    DISCARDED = "discarded"


@dataclass
class TurnEvent:
    type: TurnEventType
    pcm: bytes = b""
    speech_ms: int = 0


@dataclass
class TurnConfig:
    start_ms: int = 150
    base_silence_ms: int = 800
    patient_silence_ms: int = 1200
    patient_after_ms: int = 6000
    min_speech_ms: int = 300
    preroll_ms: int = 300
    max_turn_ms: int = 60000


class TurnDetector:
    def __init__(self, vad: SpeechDetector, config: TurnConfig | None = None) -> None:
        self._vad = vad
        self._cfg = config or TurnConfig()
        self._framer = Framer()
        self._preroll: deque[bytes] = deque(
            maxlen=max(1, self._cfg.preroll_ms // FRAME_MS)
        )
        self._start_frames = max(1, self._cfg.start_ms // FRAME_MS)
        self._reset_state()

    def _reset_state(self) -> None:
        self._speaking = False
        self._run = 0
        self._buffer: list[bytes] = []
        self._speech_frames = 0
        self._silence_frames = 0
        self._preroll.clear()

    def reset(self) -> None:
        self._framer.reset()
        self._reset_state()

    def feed(self, data: bytes) -> list[TurnEvent]:
        events: list[TurnEvent] = []
        for frame in self._framer.push(data):
            speech = self._vad.is_speech(frame)
            if not self._speaking:
                self._preroll.append(frame)
                self._run = self._run + 1 if speech else 0
                if self._run >= self._start_frames:
                    self._speaking = True
                    self._buffer = list(self._preroll)
                    self._speech_frames = self._run
                    self._silence_frames = 0
                    self._preroll.clear()
                    events.append(TurnEvent(TurnEventType.SPEECH_START))
                continue
            self._buffer.append(frame)
            if speech:
                self._speech_frames += 1
                self._silence_frames = 0
            else:
                self._silence_frames += 1
            event = self._maybe_end()
            if event is not None:
                events.append(event)
        return events

    def _maybe_end(self) -> TurnEvent | None:
        cfg = self._cfg
        speech_ms = self._speech_frames * FRAME_MS
        silence_ms = self._silence_frames * FRAME_MS
        needed = (
            cfg.patient_silence_ms
            if speech_ms >= cfg.patient_after_ms
            else cfg.base_silence_ms
        )
        too_long = len(self._buffer) * FRAME_MS >= cfg.max_turn_ms
        if silence_ms < needed and not too_long:
            return None
        drop = max(0, self._silence_frames - TAIL_KEEP_FRAMES)
        frames = self._buffer[: len(self._buffer) - drop] if drop else self._buffer
        pcm = b"".join(frames)
        self._reset_state()
        if speech_ms < cfg.min_speech_ms:
            return TurnEvent(TurnEventType.DISCARDED, speech_ms=speech_ms)
        return TurnEvent(TurnEventType.SPEECH_END, pcm=pcm, speech_ms=speech_ms)
