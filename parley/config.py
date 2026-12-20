from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timezone as dt_timezone
from datetime import tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
TRUTHY = {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    groq_api_key: str = ""
    stt_model: str = "whisper-large-v3-turbo"
    stt_language: str = "en"
    llm_model: str = "openai/gpt-oss-120b"
    llm_fast_model: str = "openai/gpt-oss-20b"
    tts_voice: str = "en-IN-NeerjaNeural"
    interview_file: str = "interviews/sample_backend_engineer.yaml"
    host: str = "127.0.0.1"
    port: int = 8000
    database_url: str = f"sqlite:///{ROOT / 'data' / 'parley.db'}"
    app_env: str = "development"
    base_url: str = "http://127.0.0.1:8000"
    session_days: int = 7
    invite_days: int = 7
    cookie_secure: bool = False
    timezone: str = "UTC"

    @property
    def interview_path(self) -> Path:
        path = Path(self.interview_file)
        return path if path.is_absolute() else ROOT / path

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def tz(self) -> tzinfo:
        try:
            return ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            return dt_timezone.utc

    def require_groq_key(self) -> str:
        if not self.groq_api_key:
            raise RuntimeError(
                "GROQ_API_KEY is missing. Set it in .env or run with --mock."
            )
        return self.groq_api_key


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def load_settings() -> Settings:
    load_dotenv()
    defaults = Settings()
    return Settings(
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        stt_model=os.getenv("STT_MODEL", defaults.stt_model),
        stt_language=os.getenv("STT_LANGUAGE", defaults.stt_language),
        llm_model=os.getenv("LLM_MODEL", defaults.llm_model),
        llm_fast_model=os.getenv("LLM_FAST_MODEL", defaults.llm_fast_model),
        tts_voice=os.getenv("TTS_VOICE", defaults.tts_voice),
        interview_file=os.getenv("INTERVIEW_FILE", defaults.interview_file),
        host=os.getenv("HOST", defaults.host),
        port=_int("PORT", defaults.port),
        database_url=os.getenv("DATABASE_URL", defaults.database_url),
        app_env=os.getenv("PARLEY_ENV", defaults.app_env),
        base_url=os.getenv("PARLEY_BASE_URL", defaults.base_url),
        session_days=_int("PARLEY_SESSION_DAYS", defaults.session_days),
        invite_days=_int("PARLEY_INVITE_DAYS", defaults.invite_days),
        cookie_secure=os.getenv("PARLEY_COOKIE_SECURE", "").lower() in TRUTHY,
        timezone=os.getenv("PARLEY_TIMEZONE", defaults.timezone).strip() or "UTC",
    )
