from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .audio.turn_detector import TurnConfig
from .config import ROOT, load_settings
from .dialogue.script import load_script
from .providers.mock import MockLLM, MockSTT, MockTTS
from .session import InterviewSession

logging.basicConfig(level=logging.INFO)

WEB_DIR = ROOT / "web"
REPORT_DIR = ROOT / "reports"
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "50"))
TRUTHY = {"1", "true", "yes"}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def create_app(mock: bool | None = None) -> FastAPI:
    use_mock = (
        mock if mock is not None else os.getenv("PARLEY_MOCK", "").lower() in TRUTHY
    )
    settings = load_settings()
    script = load_script(settings.interview_path)

    silence_ms = int(_env_float("PARLEY_SILENCE_MS", 1200))
    turn_config = TurnConfig(
        base_silence_ms=silence_ms, patient_silence_ms=silence_ms + 600
    )
    session_options = dict(
        turn_config=turn_config,
        listen_timeout=_env_float("PARLEY_LISTEN_TIMEOUT", 20.0),
        interject_timeout=_env_float("PARLEY_INTERJECT_TIMEOUT", 15.0),
        max_idle=_env_int("PARLEY_MAX_IDLE", 3),
        max_retries=_env_int("PARLEY_MAX_RETRIES", 3),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if use_mock:
            app.state.providers = (MockLLM(), MockSTT(), MockTTS())
        else:
            from .providers.llm_groq import GroqLLM
            from .providers.stt_groq import GroqSTT
            from .providers.tts_edge import EdgeTTS

            app.state.providers = (GroqLLM(settings), GroqSTT(settings), EdgeTTS(settings))
        yield
        for provider in app.state.providers:
            aclose = getattr(provider, "aclose", None)
            if aclose is not None:
                await aclose()

    app = FastAPI(title="Parley", lifespan=lifespan)
    app.state.active = 0

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "active_sessions": app.state.active,
            "mock": use_mock,
        }

    @app.get("/api/interview")
    async def interview() -> dict:
        return {
            "title": script.title,
            "company": script.company,
            "role": script.role,
            "interviewer": script.interviewer_name,
            "time_budget_seconds": script.time_budget_seconds,
            "questions": len(script.questions),
        }

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        if app.state.active >= MAX_SESSIONS:
            await ws.send_json({"type": "error", "message": "server busy"})
            await ws.close(code=1013)
            return
        app.state.active += 1
        llm, stt, tts = app.state.providers
        session = InterviewSession(
            script,
            llm,
            stt,
            tts,
            ws.send_json,
            ws.send_bytes,
            report_dir=REPORT_DIR,
            **session_options,
        )
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                data = message.get("bytes")
                if data is not None:
                    await session.on_audio(data)
                    continue
                text = message.get("text")
                if not text:
                    continue
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(payload, dict):
                    continue
                kind = payload.get("type")
                if kind == "start":
                    review = payload.get("review")
                    await session.start(
                        playback_ack=bool(payload.get("playback_ack")),
                        review=review if isinstance(review, bool) else None,
                    )
                elif kind == "playback_idle":
                    count = payload.get("count")
                    if isinstance(count, int) and not isinstance(count, bool):
                        await session.on_playback_idle(count)
                elif kind == "confirm":
                    await session.on_confirm()
                elif kind == "retry":
                    await session.on_retry()
                elif kind == "choose":
                    await session.on_choose(payload.get("option"))
                elif kind == "interrupt":
                    await session.on_interrupt(_number(payload.get("progress")))
                elif kind == "interrupt_cancel":
                    await session.on_interrupt_cancel()
                elif kind == "stop":
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await session.close()
            app.state.active -= 1
            with contextlib.suppress(Exception):
                await ws.close()

    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    else:

        @app.get("/")
        async def root() -> dict:
            return {"service": "parley", "status": "web client not installed yet"}

    return app


app = create_app()


def run() -> None:
    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    settings = load_settings()
    uvicorn.run(
        create_app(mock=args.mock or None),
        host=args.host or settings.host,
        port=args.port or settings.port,
    )


if __name__ == "__main__":
    run()
