from __future__ import annotations

import os
import re

import numpy as np

from .vad import FRAME_BYTES

DEFAULT_MIN_RMS = float(os.getenv("PARLEY_MIN_RMS", "250"))
SHORT_TURN_MS = 3500
HALLUCINATION_TURN_MS = 4000
MAX_TAIL_WORDS = 8

HALLUCINATED_PHRASES = {
    "thank you",
    "thanks",
    "thank you very much",
    "thank you so much",
    "you",
    "the end",
}
FILLERS = {
    "uh",
    "um",
    "umm",
    "uhh",
    "hmm",
    "hm",
    "mm",
    "mmm",
    "mhm",
    "huh",
    "ah",
    "oh",
    "er",
    "erm",
}
_NOISE_PATTERN = re.compile(
    r"amara\.org|subtitles? by|subscribe|thanks? for watching|thank you for watching",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z0-9']+")


def loud_rms(pcm: bytes) -> float:
    usable = len(pcm) // 2 * 2
    if usable == 0:
        return 0.0
    samples = np.frombuffer(pcm[:usable], dtype=np.int16).astype(np.float32)
    frame = FRAME_BYTES // 2
    count = samples.size // frame
    if count == 0:
        return float(np.sqrt(np.mean(samples * samples)))
    frames = samples[: count * frame].reshape(count, frame)
    levels = np.sqrt(np.mean(frames * frames, axis=1))
    top = np.sort(levels)[count // 2 :]
    return float(np.median(top))


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def judge_utterance(
    text: str,
    speech_ms: int,
    rms: float,
    *,
    min_rms: float = DEFAULT_MIN_RMS,
) -> tuple[str, str | None]:
    cleaned = " ".join(text.split())
    if rms < min_rms:
        return "", "too quiet"
    words = _words(cleaned)
    if not words:
        return "", "empty"
    if _NOISE_PATTERN.search(cleaned):
        return "", "known hallucination"
    if (
        len(words) > 2
        and words[-2:] == ["thank", "you"]
        and len(words) <= MAX_TAIL_WORDS
        and speech_ms < SHORT_TURN_MS
    ):
        words = words[:-2]
        cleaned = " ".join(words)
    if all(word in FILLERS for word in words):
        return "", "filler only"
    if " ".join(words) in HALLUCINATED_PHRASES and speech_ms < HALLUCINATION_TURN_MS:
        return "", "known hallucination"
    if len(words) >= 4 and len(set(words)) / len(words) < 0.4:
        return "", "repetitive"
    return cleaned, None
