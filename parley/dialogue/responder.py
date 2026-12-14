from __future__ import annotations

import asyncio
import random
import re
from typing import AsyncIterator, Sequence

from ..providers.base import LLM
from .planner import Action, ActionType
from .script import InterviewScript
from .transcript import Turn, render

_SPLIT = re.compile(r"(?<=[.!?])\s+")

ACKS = ["Thanks for sharing that.", "Got it.", "Okay, thank you.", "Understood."]
SKIP_LINES = ["No problem, let's move on.", "That's fine, we'll move on."]
UNHEARD_LINE = (
    "I'm having trouble hearing you, so let's move on. "
    "I'll come back to that question at the end."
)
SILENT_LINE = (
    "I'm not hearing a response, so let's move on. "
    "I'll come back to that question at the end."
)
REVISIT_FIRST = "Before we wrap up, there's a question I didn't get an answer to earlier."
REVISIT_NEXT = "There's one more I'd like to go back to."
TIME_UP_LINE = "We've reached the end of our time for today."
HOLD_LINES = ["Sure, take your time.", "Of course, no rush."]
PARK_LINES = [
    "That's a good question, and I don't have that detail. I'll pass it on to the recruiter.",
    "I don't have that information on hand, so I'll flag it for the recruiter.",
]
RESUME_LINES = ["Now, back to my question.", "Okay, coming back to where we were."]
REDIRECT_LINES = [
    "Ha, fair enough. Let's get back to the interview.",
    "Interesting. Let me bring us back to my question.",
]
DIDNT_CATCH_LINES = [
    "Sorry, I didn't catch that. Could you say it again?",
    "Sorry, could you repeat that?",
]
DIDNT_CATCH_RETRY = (
    "Sorry, I'm still having trouble hearing you. "
    "Could you try once more, a bit closer to your microphone?"
)
REFUSE_LINES = [
    "I can't help with that, but I'm happy to keep going.",
    "That's outside what I can discuss here. Let's continue.",
]
END_EARLY_LINE = (
    "I'm going to end the interview here. The recruiter will review what we "
    "covered and follow up. Thank you for your time."
)
NO_INPUT_LINES = [
    "Sorry, I didn't catch anything. You can try again, or choose an option on your screen.",
    "I still can't hear you. Please check your microphone, or choose an option on your screen.",
]
TECH_HELP_LINE = (
    "No problem. Please check that your microphone is connected and allowed in your "
    "browser. Take your time, and I'll be listening."
)


def _clean(text: str) -> str:
    return " ".join(text.split())


async def _sentences(chunks: AsyncIterator[str]) -> AsyncIterator[str]:
    buffer = ""
    async for piece in chunks:
        buffer += piece
        while True:
            match = _SPLIT.search(buffer)
            if match is None:
                break
            sentence = buffer[: match.start()].strip()
            buffer = buffer[match.end() :]
            if sentence:
                yield sentence
    tail = buffer.strip()
    if tail:
        yield tail


class Responder:
    def __init__(
        self,
        llm: LLM,
        script: InterviewScript,
        *,
        ack_timeout: float = 1.2,
        rng: random.Random | None = None,
    ) -> None:
        self.llm = llm
        self.script = script
        self.ack_timeout = ack_timeout
        self._rng = rng or random.Random()
        self._system = (
            f"You are {script.interviewer_name}, an AI interviewer at {script.company} "
            f"running a screening interview for the {script.role} role. {_clean(script.persona)} "
            "You are speaking aloud: plain spoken English, no markdown, no lists, no emojis. "
            "Never evaluate or praise the candidate's answers. "
            "Never invent facts about the company or the role."
        )

    def _pick(self, options: list[str]) -> str:
        return self._rng.choice(options)

    async def respond(
        self,
        action: Action,
        *,
        candidate_text: str = "",
        history: Sequence[Turn] = (),
    ) -> AsyncIterator[str]:
        kind = action.type
        question = action.question

        if kind is ActionType.WRAP_UP:
            if action.note == "time_up":
                yield TIME_UP_LINE
            yield _clean(self.script.outro)
            return
        if kind is ActionType.END_EARLY:
            yield END_EARLY_LINE
            return
        if kind is ActionType.NO_INPUT:
            yield NO_INPUT_LINES[0 if action.attempt <= 1 else 1]
            return
        if kind is ActionType.TECH_HELP:
            yield TECH_HELP_LINE
            return
        if kind is ActionType.HOLD:
            yield self._pick(HOLD_LINES)
            return
        if kind is ActionType.DIDNT_CATCH:
            yield DIDNT_CATCH_RETRY if action.attempt >= 2 else self._pick(DIDNT_CATCH_LINES)
            return
        if question is None:
            return

        if kind is ActionType.GREET:
            yield _clean(self.script.intro)
            yield question.text
        elif kind is ActionType.ASK:
            yield await self._ack(candidate_text)
            yield question.text
        elif kind is ActionType.ACK_SKIP:
            if action.note == "unheard":
                yield UNHEARD_LINE
            elif action.note == "silent":
                yield SILENT_LINE
            else:
                yield self._pick(SKIP_LINES)
            yield question.text
        elif kind is ActionType.REVISIT:
            yield REVISIT_NEXT if action.note == "next" else REVISIT_FIRST
            yield question.text
        elif kind is ActionType.REPEAT:
            yield "Sure."
            yield question.text
        elif kind is ActionType.REFUSE:
            yield self._pick(REFUSE_LINES)
            yield question.text
        elif kind is ActionType.CLARIFY:
            instruction = (
                "The candidate did not understand this question. Rephrase it in simpler "
                "words in at most two short sentences, keeping the meaning identical. "
                "Output only the rephrased question.\n"
                f"QUESTION: {question.text}"
            )
            async for sentence in self._speak(instruction, history, fast=False):
                yield sentence
        elif kind is ActionType.PROBE:
            points = ", ".join(action.uncovered)
            instruction = (
                "Ask exactly ONE short follow-up question (max 25 words) that draws out "
                f"the candidate's answer on: {points}. Refer to something specific they "
                "said. Do not repeat the original question. Do not praise. "
                "Output only the question.\n"
                f"ORIGINAL_QUESTION: {question.text}\n"
                f"FOLLOW_UP_ABOUT: {points}"
            )
            async for sentence in self._speak(instruction, history, fast=False):
                yield sentence
        elif kind is ActionType.ANSWER_FACT and action.fact is not None:
            instruction = (
                f"The candidate asked: <<<{candidate_text}>>>\n"
                "Answer in at most two short sentences using ONLY the fact below. "
                "Do not add anything that is not in the fact.\n"
                f"FACT: {action.fact.answer}"
            )
            async for sentence in self._speak(instruction, history, fast=True):
                yield sentence
            yield self._pick(RESUME_LINES)
            yield question.text
        elif kind in (ActionType.PARK, ActionType.ANSWER_FACT):
            yield self._pick(PARK_LINES)
            yield self._pick(RESUME_LINES)
            yield question.text
        elif kind is ActionType.REDIRECT:
            yield self._pick(REDIRECT_LINES)
            yield question.text

    async def _ack(self, candidate_text: str) -> str:
        if len(candidate_text.split()) < 4:
            return self._pick(ACKS)
        messages = [
            {"role": "system", "content": self._system},
            {
                "role": "user",
                "content": (
                    "The candidate just answered. Write ONE short acknowledgement "
                    "(max 12 words) that reflects something specific they said. "
                    "No praise, no judgement, no question.\n"
                    f"Candidate said: <<<{candidate_text}>>>"
                ),
            },
        ]
        try:
            text = await asyncio.wait_for(
                self.llm.complete(messages, fast=True, max_tokens=40, temperature=0.4),
                timeout=self.ack_timeout,
            )
        except Exception:
            return self._pick(ACKS)
        text = _clean(text).strip('"')
        if not text or len(text.split()) > 20 or "?" in text:
            return self._pick(ACKS)
        return text

    async def _speak(
        self, instruction: str, history: Sequence[Turn], *, fast: bool
    ) -> AsyncIterator[str]:
        messages = [
            {"role": "system", "content": self._system},
            {
                "role": "user",
                "content": f"{instruction}\n\nTRANSCRIPT:\n{render(history, 8)}",
            },
        ]
        stream = self.llm.stream(messages, fast=fast, max_tokens=120, temperature=0.3)
        async for sentence in _sentences(stream):
            yield sentence
