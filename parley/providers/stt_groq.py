from __future__ import annotations

import asyncio
import io
import logging
import wave

import httpx

from ..config import Settings
from .base import (
    MAX_ATTEMPTS,
    RETRYABLE_STATUS,
    ProviderError,
    Transcription,
    backoff_delay,
)

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

NO_SPEECH_MAX = 0.6
LOGPROB_MIN = -1.0
COMPRESSION_MAX = 2.4


def pcm16_to_wav(pcm16: bytes, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16)
    return buffer.getvalue()


def parse_transcription(payload: dict) -> Transcription:
    segments = payload.get("segments")
    if not isinstance(segments, list) or not segments:
        return Transcription(text=(payload.get("text") or "").strip())
    kept: list[str] = []
    dropped = 0
    worst_no_speech = 0.0
    worst_logprob = 0.0
    for segment in segments:
        text = (segment.get("text") or "").strip()
        if not text:
            continue
        no_speech = float(segment.get("no_speech_prob") or 0.0)
        logprob = float(segment.get("avg_logprob") or 0.0)
        compression = float(segment.get("compression_ratio") or 0.0)
        worst_no_speech = max(worst_no_speech, no_speech)
        worst_logprob = min(worst_logprob, logprob)
        if (
            no_speech > NO_SPEECH_MAX
            or logprob < LOGPROB_MIN
            or compression > COMPRESSION_MAX
        ):
            dropped += 1
            continue
        kept.append(text)
    return Transcription(
        text=" ".join(kept),
        dropped_segments=dropped,
        no_speech_prob=worst_no_speech,
        avg_logprob=worst_logprob,
    )


class GroqSTT:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = settings.require_groq_key()
        self._model = settings.stt_model
        self._language = settings.stt_language
        self._client = httpx.AsyncClient(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> Transcription:
        if not pcm16:
            return Transcription(text="")
        wav = pcm16_to_wav(pcm16, sample_rate)
        data = {
            "model": self._model,
            "language": self._language,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        for attempt in range(MAX_ATTEMPTS):
            response = await self._client.post(
                "/audio/transcriptions",
                data=data,
                files={"file": ("audio.wav", wav, "audio/wav")},
            )
            if response.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(backoff_delay(response, attempt))
                continue
            if response.status_code != 200:
                raise ProviderError(
                    f"groq stt {response.status_code}: {response.text[:300]}"
                )
            return parse_transcription(response.json())
        raise ProviderError("groq stt: retries exhausted")

    async def aclose(self) -> None:
        await self._client.aclose()
