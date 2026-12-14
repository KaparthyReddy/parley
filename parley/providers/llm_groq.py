from __future__ import annotations

import asyncio
import json
import logging
import re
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

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

MAIN_PREFERENCE = [
    "openai/gpt-oss-120b",
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "moonshotai/kimi-k2-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-20b",
]

FAST_PREFERENCE = [
    "openai/gpt-oss-20b",
    "llama-3.1-8b-instant",
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "llama-3.3-70b-versatile",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "moonshotai/kimi-k2-instruct",
    "qwen/qwen3-32b",
    "openai/gpt-oss-120b",
]

NON_CHAT = (
    "whisper",
    "tts",
    "guard",
    "orpheus",
    "playai",
    "embed",
    "transcribe",
    "safeguard",
    "compound",
)
REASONING = ("gpt-oss", "qwen3", "deepseek-r1")
MISSING_MARKERS = (
    "model_not_found",
    "decommissioned",
    "does not exist",
    "do not have access",
    "model_permission",
    "blocked",
)
_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


def is_chat_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return not any(part in lowered for part in NON_CHAT)


def is_reasoning_model(model_id: str) -> bool:
    lowered = model_id.lower()
    return any(part in lowered for part in REASONING)


def reasoning_effort(model_id: str) -> str | None:
    lowered = model_id.lower()
    if "gpt-oss" in lowered:
        return "low"
    if "qwen3" in lowered:
        return "none"
    return None


def model_missing(status: int, body: str) -> bool:
    if status not in (400, 403, 404):
        return False
    lowered = body.lower()
    return any(marker in lowered for marker in MISSING_MARKERS)


class GroqLLM:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = settings.require_groq_key()
        self._configured = {False: settings.llm_model, True: settings.llm_fast_model}
        self._resolved: dict[bool, str] = {}
        self._bad: set[str] = set()
        self._available: list[str] | None = None
        self._no_effort = False
        self._resolve_lock = asyncio.Lock()
        self._client = httpx.AsyncClient(
            base_url=GROQ_BASE_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=transport,
        )

    async def _list_models(self) -> list[str]:
        if self._available is None:
            ids: list[str] = []
            try:
                response = await self._client.get("/models")
                if response.status_code == 200:
                    for item in response.json().get("data", []):
                        model_id = item.get("id")
                        if (
                            model_id
                            and item.get("active", True)
                            and is_chat_model(model_id)
                        ):
                            ids.append(model_id)
            except Exception as exc:
                logger.warning("could not list groq models: %s", exc)
            self._available = ids
        return self._available

    async def _next_model(self, fast: bool) -> str | None:
        available = await self._list_models()
        preference = FAST_PREFERENCE if fast else MAIN_PREFERENCE
        ordered = [m for m in preference if m in available]
        rest = [m for m in available if m not in ordered]
        ordered += sorted(rest, key=lambda m: ("llama" not in m, m))
        for model in ordered:
            if model not in self._bad:
                return model
        return None

    async def _ensure_model(self, fast: bool) -> str:
        cached = self._resolved.get(fast)
        if cached:
            return cached
        async with self._resolve_lock:
            cached = self._resolved.get(fast)
            if cached:
                return cached
            model: str | None = self._configured[fast]
            while model is not None:
                probe = {
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                }
                response = await self._client.post("/chat/completions", json=probe)
                if not model_missing(response.status_code, response.text):
                    if response.status_code != 200:
                        logger.warning(
                            "groq model probe for %s returned %s",
                            model,
                            response.status_code,
                        )
                    self._resolved[fast] = model
                    return model
                self._bad.add(model)
                replacement = await self._next_model(fast)
                if replacement is not None:
                    logger.warning(
                        "groq model %s is unavailable for this key, using %s",
                        model,
                        replacement,
                    )
                model = replacement
            raise ProviderError(
                "no usable groq chat model for this key; set LLM_MODEL in .env"
            )

    def _payload(
        self,
        model: str,
        messages: list[Message],
        max_tokens: int,
        temperature: float,
        stream: bool,
    ) -> dict:
        payload: dict = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": stream,
        }
        if is_reasoning_model(model):
            payload["max_tokens"] = max(max_tokens * 5, 1024)
            effort = reasoning_effort(model)
            if effort and not self._no_effort:
                payload["reasoning_effort"] = effort
        return payload

    def _drop_effort(self, payload: dict, status: int, body: str) -> bool:
        if (
            status == 400
            and "reasoning_effort" in payload
            and "reasoning" in body.lower()
        ):
            self._no_effort = True
            payload.pop("reasoning_effort", None)
            return True
        return False

    async def complete(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        json_mode: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> str:
        model = await self._ensure_model(fast)
        payload = self._payload(model, messages, max_tokens, temperature, False)
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        for attempt in range(MAX_ATTEMPTS):
            response = await self._client.post("/chat/completions", json=payload)
            if response.status_code != 200 and self._drop_effort(
                payload, response.status_code, response.text
            ):
                continue
            if response.status_code in RETRYABLE_STATUS and attempt < MAX_ATTEMPTS - 1:
                await asyncio.sleep(backoff_delay(response, attempt))
                continue
            if response.status_code != 200:
                raise ProviderError(
                    f"groq llm {response.status_code}: {response.text[:300]}"
                )
            content = response.json()["choices"][0]["message"]["content"] or ""
            return _THINK.sub("", content).strip()
        raise ProviderError("groq llm: retries exhausted")

    async def stream(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        model = await self._ensure_model(fast)
        payload = self._payload(model, messages, max_tokens, temperature, True)
        for attempt in range(MAX_ATTEMPTS):
            async with self._client.stream(
                "POST", "/chat/completions", json=payload
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")
                    if self._drop_effort(payload, response.status_code, body):
                        continue
                    if (
                        response.status_code in RETRYABLE_STATUS
                        and attempt < MAX_ATTEMPTS - 1
                    ):
                        await asyncio.sleep(backoff_delay(response, attempt))
                        continue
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
