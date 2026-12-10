from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

import httpx

from ..config import Settings
from .base import (
    MAX_ATTEMPTS,
    RETRYABLE_STATUS,
    Message,
    ProviderError,
    backoff_delay,
)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"


class GroqLLM:
    def __init__(self, settings: Settings) -> None:
        key = settings.require_groq_key()
        self._model = settings.llm_model
        self._fast_model = settings.llm_fast_model
        self._client = httpx.AsyncClient(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
        )

    def _payload(
        self,
        messages: list[Message],
        fast: bool,
        max_tokens: int,
        temperature: float,
        stream: bool,
    ) -> dict:
        return {
            "model": self._fast_model if fast else self._model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": stream,
        }

    async def complete(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        json_mode: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> str:
        payload = self._payload(messages, fast, max_tokens, temperature, False)
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        for attempt in range(MAX_ATTEMPTS):
            response = await self._client.post("/chat/completions", json=payload)
            if response.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(backoff_delay(response, attempt))
                continue
            if response.status_code != 200:
                raise ProviderError(
                    f"groq llm {response.status_code}: {response.text[:300]}"
                )
            return response.json()["choices"][0]["message"]["content"] or ""
        raise ProviderError("groq llm: retries exhausted")

    async def stream(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        payload = self._payload(messages, fast, max_tokens, temperature, True)
        for attempt in range(MAX_ATTEMPTS):
            async with self._client.stream(
                "POST", "/chat/completions", json=payload
            ) as response:
                if (
                    response.status_code in RETRYABLE_STATUS
                    and attempt < MAX_ATTEMPTS - 1
                ):
                    await response.aread()
                    await asyncio.sleep(backoff_delay(response, attempt))
                    continue
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise ProviderError(f"groq llm {response.status_code}: {body[:300]}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    chunk = line[5:].strip()
                    if chunk == "[DONE]":
                        return
                    choices = json.loads(chunk).get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {}).get("content")
                    if delta:
                        yield delta
                return

    async def aclose(self) -> None:
        await self._client.aclose()
