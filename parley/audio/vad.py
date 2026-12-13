from __future__ import annotations

import webrtcvad

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2


class FrameVAD:
    def __init__(self, aggressiveness: int = 2) -> None:
        self._vad = webrtcvad.Vad(aggressiveness)

    def is_speech(self, frame: bytes) -> bool:
        return self._vad.is_speech(frame, SAMPLE_RATE)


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
