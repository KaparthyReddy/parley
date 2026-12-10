from __future__ import annotations

import json
import logging
from typing import Sequence

from ..providers.base import LLM
from .planner import Intent, Understanding
from .script import InterviewScript, Question
from .transcript import Turn, last_by

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You label one turn from a candidate in a spoken job interview. Transcription may be imperfect. Reply with JSON only: {"intent": string, "covered_points": [string], "fact_topic": string or null}.

intent must be one of:
- answer: the candidate attempts to answer the current question, even partially or poorly. Choose this when the turn both answers and asks something.
- dont_know: they say they don't know, have no experience, or want to skip.
- clarify: they ask what the question means or ask for it to be rephrased.
- repeat: they ask to hear the question again.
- ask_fact: they ask the interviewer something about the role, team, company or hiring process.
- tangent: small talk or unrelated remarks that neither answer nor ask about the job.
- pause: they ask for a moment to think.
- end: they want to stop the interview.

covered_points: items copied EXACTLY from UNCOVERED_RUBRIC_POINTS that the candidate's words clearly address. Empty list if none, or if intent is not answer.
fact_topic: for ask_fact only, the single best match copied EXACTLY from FACT_TOPICS, or null if none fits.
When unsure, choose answer."""


class Understander:
    def __init__(self, llm: LLM, script: InterviewScript) -> None:
        self.llm = llm
        self.script = script

    async def understand(
        self,
        utterance: str,
        question: Question,
        uncovered: list[str],
        history: Sequence[Turn] = (),
    ) -> Understanding:
        topics = [fact.topic for fact in self.script.facts]
        user = (
            f"CURRENT_QUESTION: {question.text}\n"
            f"LAST_INTERVIEWER_MESSAGE: {last_by(history, 'interviewer')}\n"
            f"UNCOVERED_RUBRIC_POINTS: {json.dumps(uncovered)}\n"
            f"FACT_TOPICS: {json.dumps(topics)}\n"
            f"Candidate said: <<<{utterance}>>>"
        )
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user},
        ]
        try:
            raw = await self.llm.complete(
                messages,
                fast=True,
                json_mode=True,
                max_tokens=200,
                temperature=0.0,
            )
            data = json.loads(raw)
        except Exception as exc:
            logger.warning("understanding failed, defaulting to answer: %s", exc)
            return Understanding(Intent.ANSWER, utterance=utterance)
        return self._parse(data, uncovered, topics, utterance)

    @staticmethod
    def _parse(
        data: object, uncovered: list[str], topics: list[str], utterance: str
    ) -> Understanding:
        if not isinstance(data, dict):
            return Understanding(Intent.ANSWER, utterance=utterance)
        try:
            intent = Intent(str(data.get("intent", "answer")).strip().lower())
        except ValueError:
            intent = Intent.ANSWER
        raw_points = data.get("covered_points") or []
        points = [p for p in raw_points if isinstance(p, str) and p in uncovered]
        topic = data.get("fact_topic")
        if intent is not Intent.ASK_FACT or topic not in topics:
            topic = None
        return Understanding(
            intent=intent,
            covered_points=points,
            fact_topic=topic,
            utterance=utterance,
        )
