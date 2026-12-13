from __future__ import annotations

import logging
import os

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2


class EnergyVAD:
    def __init__(
        self,
        min_rms: float = 350.0,
        factor: float = 3.0,
        floor_alpha: float = 0.05,
        max_floor: float = 1500.0,
    ) -> None:
        self._min_rms = min_rms
        self._factor = factor
        self._alpha = floor_alpha
        self._max_floor = max_floor
        self._noise = 100.0

    def is_speech(self, frame: bytes) -> bool:
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
        rms = float(np.sqrt(np.mean(samples * samples))) if samples.size else 0.0
        threshold = max(self._min_rms, self._noise * self._factor)
        speech = rms > threshold
        if not speech:
            blended = (1.0 - self._alpha) * self._noise + self._alpha * rms
            self._noise = min(self._max_floor, blended)
        return speech


class FrameVAD:
    def __init__(
        self, aggressiveness: int | None = None, backend: str | None = None
    ) -> None:
        level = (
            aggressiveness
            if aggressiveness is not None
            else int(os.getenv("PARLEY_VAD_AGGR", "3"))
        )
        choice = (backend or os.getenv("PARLEY_VAD", "auto")).lower()
        self._impl = None
        self.backend = "energy"
        if choice in ("auto", "webrtc"):
            try:
                import webrtcvad

                self._impl = webrtcvad.Vad(level)
                self.backend = "webrtc"
            except Exception as exc:
                logger.info("webrtcvad unavailable (%s), using energy VAD", exc)
        if self._impl is None:
            self._impl = EnergyVAD()

    def is_speech(self, frame: bytes) -> bool:
        if self.backend == "webrtc":
            return self._impl.is_speech(frame, SAMPLE_RATE)
        return self._impl.is_speech(frame)


class Framer:
    def __init__(self, frame_bytes: int = FRAME_BYTES) -> None:
        self._size = frame_bytes
        self._buffer = bytearray()

    def push(self, data: bytes) -> list[bytes]:
        self._buffer.extend(data)
        frames: list[bytes] = []
        while len(self._buffer) >= self._size:
            frames.append(bytes(self._buffer[: self._size]))
            del self._buffer[: self._size]
        return frames

    def reset(self) -> None:
        self._buffer.clear()
