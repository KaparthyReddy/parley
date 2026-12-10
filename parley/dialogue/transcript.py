from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass
class Turn:
    speaker: str
    text: str


def render(turns: Sequence[Turn], limit: int = 8) -> str:
    recent = list(turns)[-limit:]
    return "\n".join(f"{t.speaker.capitalize()}: {t.text}" for t in recent)


def last_by(turns: Sequence[Turn], speaker: str) -> str:
    for turn in reversed(turns):
        if turn.speaker == speaker:
            return turn.text
    return ""
