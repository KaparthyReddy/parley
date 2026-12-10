from __future__ import annotations

from typing import AsyncIterator

import edge_tts

from ..config import Settings


class EdgeTTS:
    def __init__(self, settings: Settings, rate: str = "+0%") -> None:
        self._voice = settings.tts_voice
        self._rate = rate

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        communicate = edge_tts.Communicate(text, self._voice, rate=self._rate)
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                yield chunk["data"]
