from __future__ import annotations

import asyncio
import io
import wave

import httpx

from ..config import Settings
from .base import MAX_ATTEMPTS, RETRYABLE_STATUS, ProviderError, backoff_delay

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


def pcm16_to_wav(pcm16: bytes, sample_rate: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(pcm16)
    return buffer.getvalue()


class GroqSTT:
    def __init__(self, settings: Settings) -> None:
        key = settings.require_groq_key()
        self._model = settings.stt_model
        self._language = settings.stt_language
        self._client = httpx.AsyncClient(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> str:
        if not pcm16:
            return ""
        wav = pcm16_to_wav(pcm16, sample_rate)
        data = {
            "model": self._model,
            "language": self._language,
            "response_format": "json",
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
            return (response.json().get("text") or "").strip()
        raise ProviderError("groq stt: retries exhausted")

    async def aclose(self) -> None:
        await self._client.aclose()
