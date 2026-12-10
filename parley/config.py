from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    groq_api_key: str = ""
    stt_model: str = "whisper-large-v3-turbo"
    stt_language: str = "en"
    llm_model: str = "llama-3.3-70b-versatile"
    llm_fast_model: str = "llama-3.1-8b-instant"
    tts_voice: str = "en-IN-NeerjaNeural"
    interview_file: str = "interviews/sample_backend_engineer.yaml"
    host: str = "127.0.0.1"
    port: int = 8000

    @property
    def interview_path(self) -> Path:
        path = Path(self.interview_file)
        return path if path.is_absolute() else ROOT / path

    def require_groq_key(self) -> str:
        if not self.groq_api_key:
            raise RuntimeError(
                "GROQ_API_KEY is missing. Set it in .env or run with --mock."
            )
        return self.groq_api_key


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
        port=int(os.getenv("PORT", str(defaults.port))),
    )
