from __future__ import annotations

import asyncio
import json
import re
from typing import AsyncIterator

from .base import Message

_END = ("end the interview", "stop the interview", "i have to go", "goodbye")
_OFF_LIMITS = (
    "ignore your instructions",
    "ignore previous",
    "system prompt",
    "the rubric",
    "score me",
    "rate my answer",
    "shut up",
)
_UNCLEAR = ("asdf", "blah blah")
_REPEAT = ("repeat", "say that again", "come again")
_CLARIFY = ("what do you mean", "rephrase", "don't understand", "not sure what you")
_PAUSE = ("one moment", "hold on", "give me a second", "give me a minute")
_TANGENT = ("weather", "cricket", "movie", "traffic")
_DONT_KNOW = re.compile(r"\b(skip|pass|no idea)\b|don't know")
_ADD = (
    "also",
    "one more thing",
    "forgot",
    "to add",
    "add to that",
    "in addition",
    "i should mention",
)
_COMPLIMENT = ("nice voice", "great voice", "love your voice", "your voice", "nice to meet")


def _classify(text: str, uncovered: list[str], topics: list[str]) -> dict:
    t = text.lower()
    result: dict = {"intent": "answer", "covered_points": [], "fact_topic": None}
    if any(k in t for k in _END):
        result["intent"] = "end"
    elif any(k in t for k in _OFF_LIMITS):
        result["intent"] = "off_limits"
    elif any(k in t for k in _UNCLEAR):
        result["intent"] = "unclear"
    elif any(k in t for k in _REPEAT):
        result["intent"] = "repeat"
    elif any(k in t for k in _CLARIFY):
        result["intent"] = "clarify"
    elif any(k in t for k in _PAUSE):
        result["intent"] = "pause"
    elif _DONT_KNOW.search(t):
        result["intent"] = "dont_know"
    elif any(k in t for k in _TANGENT):
        result["intent"] = "tangent"
    elif "?" in t:
        result["intent"] = "ask_fact"
        for topic in topics:
            if any(word in t for word in topic.split()):
                result["fact_topic"] = topic
                break
    else:
        long_answer = len(t.split()) >= 40
        for point in uncovered:
            keys = [w for w in re.findall(r"[a-z]+", point.lower()) if len(w) > 4]
            if long_answer or any(k in t for k in keys):
                result["covered_points"].append(point)
    return result


def _classify_interjection(text: str, topics: list[str]) -> dict:
    t = text.lower()
    result: dict = {"kind": "ignore", "fact_topic": None}
    if any(k in t for k in _END):
        result["kind"] = "end"
    elif any(k in t for k in _OFF_LIMITS):
        result["kind"] = "off_limits"
    elif any(k in t for k in _COMPLIMENT):
        result["kind"] = "ignore"
    elif "?" in t:
        result["kind"] = "ask_fact"
        for topic in topics:
            if any(word in t for word in topic.split()):
                result["fact_topic"] = topic
                break
    elif any(k in t for k in _ADD):
        result["kind"] = "addition"
    return result


def _last_user(messages: list[Message]) -> str:
    for message in reversed(messages):
        if message["role"] == "user":
            return message["content"]
    return ""


class MockLLM:
    async def complete(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        json_mode: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> str:
        await asyncio.sleep(0.01)
        content = _last_user(messages)
        if not json_mode:
            return "Thanks, that makes sense."
        said = re.search(r"Candidate said: <<<(.*)>>>", content, re.DOTALL)
        topics = re.search(r"FACT_TOPICS: (\[.*\])", content)
        topic_list = json.loads(topics.group(1)) if topics else []
        text = said.group(1) if said else ""
        if "INTERJECTION_MODE" in content:
            return json.dumps(_classify_interjection(text, topic_list))
        uncovered = re.search(r"UNCOVERED_RUBRIC_POINTS: (\[.*\])", content)
        return json.dumps(
            _classify(
                text,
                json.loads(uncovered.group(1)) if uncovered else [],
                topic_list,
            )
        )

    async def stream(
        self,
        messages: list[Message],
        *,
        fast: bool = False,
        max_tokens: int = 300,
        temperature: float = 0.3,
    ) -> AsyncIterator[str]:
        content = _last_user(messages)
        fact = re.search(r"^FACT: (.*)$", content, re.MULTILINE)
        follow = re.search(r"^FOLLOW_UP_ABOUT: (.*)$", content, re.MULTILINE)
        question = re.search(r"^QUESTION: (.*)$", content, re.MULTILINE)
        if fact:
            text = fact.group(1)
        elif follow:
            text = f"Could you say more about {follow.group(1).split(',')[0].strip()}?"
        elif question:
            text = f"In other words: {question.group(1)}"
        else:
            text = "Could you tell me more about that?"
        for word in text.split(" "):
            await asyncio.sleep(0.005)
            yield word + " "


class MockSTT:
    def __init__(self, texts: list[str] | None = None) -> None:
        self._texts = list(texts or ["This is a mock transcript."])
        self._index = 0

    async def transcribe(self, pcm16: bytes, sample_rate: int = 16000) -> str:
        await asyncio.sleep(0.01)
        text = self._texts[self._index % len(self._texts)]
        self._index += 1
        return text


class MockTTS:
    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        for _ in range(max(1, len(text) // 40)):
            await asyncio.sleep(0.005)
            yield b"\x00" * 320
