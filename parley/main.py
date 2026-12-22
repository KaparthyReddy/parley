from __future__ import annotations

import argparse
import dataclasses
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .audio.turn_detector import TurnConfig
from .auth import sessions
from .config import ROOT, Settings, load_settings
from .db import Database
from .db.migrate import upgrade
from .dialogue.script import load_script
from .providers.mock import MockLLM, MockSTT, MockTTS
from .services import history
from .web.errors import install_handlers, install_security_headers
from .web.routes import (
    account,
    admin,
    admin_interviews,
    admin_sessions,
    auth,
    interviewee,
    pages,
    room,
)

logging.basicConfig(level=logging.INFO)

WEB_DIR = ROOT / "web"
STATIC_DIR = ROOT / "parley" / "web" / "static"
TRUTHY = {"1", "true", "yes"}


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


def create_app(
    mock: bool | None = None,
    *,
    database_url: str | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    settings = settings or load_settings()
    if database_url:
        settings = dataclasses.replace(settings, database_url=database_url)
    use_mock = (
        mock if mock is not None else os.getenv("PARLEY_MOCK", "").lower() in TRUTHY
    )
    script = load_script(settings.interview_path)

    silence_ms = int(_env_float("PARLEY_SILENCE_MS", 1200))
    session_options = dict(
        turn_config=TurnConfig(
            base_silence_ms=silence_ms, patient_silence_ms=silence_ms + 600
        ),
        listen_timeout=_env_float("PARLEY_LISTEN_TIMEOUT", 20.0),
        interject_timeout=_env_float("PARLEY_INTERJECT_TIMEOUT", 15.0),
        max_idle=_env_int("PARLEY_MAX_IDLE", 3),
        max_retries=_env_int("PARLEY_MAX_RETRIES", 3),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        upgrade(settings.database_url)
        db = Database(settings.database_url)
        with db.session() as s:
            sessions.purge_expired(s)
            history.sweep_missed(s)
        app.state.db = db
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
        db.dispose()

    app = FastAPI(
        title="Parley",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings
    app.state.script = script
    app.state.session_options = session_options
    app.state.active = 0
    app.state.live_attempts = set()

    install_security_headers(app, settings)
    install_handlers(app)

    @app.get("/health")
    async def health() -> dict:
        return {
            "status": "ok",
            "active_sessions": app.state.active,
            "mock": use_mock,
        }

    app.include_router(auth.router)
    app.include_router(account.router)
    app.include_router(admin.router)
    app.include_router(admin_sessions.router)
    app.include_router(admin_interviews.router)
    app.include_router(interviewee.router)
    app.include_router(pages.router)
    app.include_router(room.router)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    if WEB_DIR.exists():
        app.mount("/", StaticFiles(directory=WEB_DIR), name="room-assets")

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
