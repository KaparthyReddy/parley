from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

DIFFICULTY_SECONDS = {"intro": 20, "easy": 30, "medium": 45, "hard": 90}


class Question(BaseModel):
    id: str
    text: str
    rubric: list[str] = Field(default_factory=list)
    max_probes: int = Field(default=1, ge=0, le=3)
    optional: bool = False
    est_seconds: int = Field(default=90, gt=0)
    difficulty: Literal["intro", "easy", "medium", "hard"] | None = None
    listen_seconds: int | None = Field(default=None, gt=0, le=600)

    @property
    def think_seconds(self) -> int | None:
        if self.listen_seconds:
            return self.listen_seconds
        if self.difficulty:
            return DIFFICULTY_SECONDS[self.difficulty]
        return None


class Fact(BaseModel):
    topic: str
    answer: str


class InterviewScript(BaseModel):
    title: str
    company: str
    role: str
    interviewer_name: str = "Alex"
    persona: str = (
        "Warm, concise and curious. Speaks in short, natural sentences. "
        "Never evaluates the candidate's answers."
    )
    intro: str
    outro: str
    time_budget_seconds: int = Field(default=900, gt=0)
    facts: list[Fact] = Field(default_factory=list)
    questions: list[Question]

    @model_validator(mode="after")
    def _validate_script(self) -> "InterviewScript":
        if not self.questions:
            raise ValueError("script needs at least one question")
        ids = [q.id for q in self.questions]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate question ids")
        topics = [f.topic for f in self.facts]
        if len(set(topics)) != len(topics):
            raise ValueError("duplicate fact topics")
        return self

    def fact(self, topic: str | None) -> Fact | None:
        if not topic:
            return None
        return next((f for f in self.facts if f.topic == topic), None)

    def question_by_id(self, question_id: str) -> Question | None:
        return next((q for q in self.questions if q.id == question_id), None)


def load_script(path: str | Path) -> InterviewScript:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return InterviewScript.model_validate(data)
