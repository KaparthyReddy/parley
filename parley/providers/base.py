from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Protocol

import httpx

Message = dict[str, str]

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 3


class ProviderError(RuntimeError):
    pass


@dataclass
class Transcription:
    text: str
    dropped_segments: int = 0
    no_speech_prob: float = 0.0
    avg_logprob: float = 0.0


def backoff_delay(response: httpx.Response, attempt: int) -> float:
    header = response.headers.get("retry-after")
    if header:
        try:
            return min(float(header), 5.0)
        except ValueError:
            pass
    return 0.5 * (2**attempt)


class LLM(Protocol):
    async def complete(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        json_mode: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> str: ...

    def stream(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]: ...


class STT(Protocol):
    async def transcribe(
        self, pcm16: bytes, sample_rate: int = 16000
    ) -> Transcription | str: ...


class TTS(Protocol):
    def synthesize(self, text: str) -> AsyncIterator[bytes]: ...
