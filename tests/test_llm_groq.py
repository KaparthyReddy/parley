import json

import httpx
import pytest

from parley.config import Settings
from parley.providers.base import ProviderError
from parley.providers.llm_groq import GroqLLM

MESSAGES = [{"role": "user", "content": "hi"}]

LLAMA = dict(llm_model="llama-3.3-70b-versatile", llm_fast_model="llama-3.1-8b-instant")
GPT_OSS = dict(llm_model="openai/gpt-oss-120b", llm_fast_model="openai/gpt-oss-20b")


def completion(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}]}


def make_llm(handler, **models) -> GroqLLM:
    settings = Settings(groq_api_key="test", **(models or LLAMA))
    return GroqLLM(settings, transport=httpx.MockTransport(handler))


async def test_falls_back_when_configured_model_is_missing():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "llama-3.1-8b-instant", "active": True},
                        {"id": "whisper-large-v3", "active": True},
                    ]
                },
            )
        body = json.loads(request.content)
        seen.append(body["model"])
        if body["model"] == "llama-3.3-70b-versatile":
            return httpx.Response(
                404,
                json={
                    "error": {
                        "message": "The model `llama-3.3-70b-versatile` does not exist or you do not have access to it.",
                        "code": "model_not_found",
                    }
                },
            )
        return httpx.Response(200, json=completion("hello"))

    llm = make_llm(handler)
    assert await llm.complete(MESSAGES) == "hello"
    assert llm._resolved[False] == "llama-3.1-8b-instant"
    assert seen[0] == "llama-3.3-70b-versatile"
    assert seen[-1] == "llama-3.1-8b-instant"
    await llm.aclose()


async def test_configured_model_is_kept_when_it_works():
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=completion("ok"))

    llm = make_llm(handler)
    assert await llm.complete(MESSAGES, fast=True) == "ok"
    assert llm._resolved[True] == "llama-3.1-8b-instant"
    assert not any(p.endswith("/models") for p in paths)
    await llm.aclose()


async def test_no_usable_model_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(
            404, json={"error": {"code": "model_not_found", "message": "does not exist"}}
        )

    llm = make_llm(handler)
    with pytest.raises(ProviderError):
        await llm.complete(MESSAGES)
    await llm.aclose()


async def test_stream_yields_deltas():
    sse = (
        'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n'
        "data: [DONE]\n\n"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("stream"):
            return httpx.Response(
                200,
                content=sse.encode(),
                headers={"content-type": "text/event-stream"},
            )
        return httpx.Response(200, json=completion("ok"))

    llm = make_llm(handler)
    pieces = [piece async for piece in llm.stream(MESSAGES)]
    assert "".join(pieces) == "Hello"
    await llm.aclose()


async def test_gpt_oss_gets_low_reasoning_effort():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=completion("fine"))

    llm = make_llm(handler, **GPT_OSS)
    assert await llm.complete(MESSAGES, fast=True, max_tokens=40) == "fine"
    sent = bodies[-1]
    assert sent["model"] == "openai/gpt-oss-20b"
    assert sent["reasoning_effort"] == "low"
    assert sent["max_tokens"] >= 1024
    await llm.aclose()


async def test_reasoning_effort_is_dropped_when_rejected():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(
                400, json={"error": {"message": "unsupported parameter: reasoning_effort"}}
            )
        return httpx.Response(200, json=completion("fine"))

    llm = make_llm(handler, **GPT_OSS)
    assert await llm.complete(MESSAGES) == "fine"
    assert "reasoning_effort" in bodies[1]
    assert "reasoning_effort" not in bodies[2]
    assert llm._no_effort is True
    assert await llm.complete(MESSAGES) == "fine"
    assert "reasoning_effort" not in bodies[3]
    await llm.aclose()


async def test_non_reasoning_models_get_no_effort_parameter():
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json=completion("fine"))

    llm = make_llm(handler)
    await llm.complete(MESSAGES)
    assert "reasoning_effort" not in bodies[-1]
    await llm.aclose()
