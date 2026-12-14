from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Callable

from .script import Fact, InterviewScript, Question

MAX_DETOURS_IN_ROW = 2
MAX_UNCLEAR_IN_ROW = 2
MAX_OFF_LIMITS = 3


class Intent(str, Enum):
    ANSWER = "answer"
    DONT_KNOW = "dont_know"
    CLARIFY = "clarify"
    REPEAT = "repeat"
    ASK_FACT = "ask_fact"
    TANGENT = "tangent"
    PAUSE = "pause"
    END = "end"
    UNCLEAR = "unclear"
    OFF_LIMITS = "off_limits"


class ActionType(str, Enum):
    GREET = "greet"
    ASK = "ask"
    PROBE = "probe"
    CLARIFY = "clarify"
    REPEAT = "repeat"
    ANSWER_FACT = "answer_fact"
    PARK = "park"
    REDIRECT = "redirect"
    ACK_SKIP = "ack_skip"
    HOLD = "hold"
    DIDNT_CATCH = "didnt_catch"
    REFUSE = "refuse"
    END_EARLY = "end_early"
    WRAP_UP = "wrap_up"
    NO_INPUT = "no_input"
    TECH_HELP = "tech_help"
    REVISIT = "revisit"


@dataclass
class Understanding:
    intent: Intent
    covered_points: list[str] = field(default_factory=list)
    fact_topic: str | None = None
    utterance: str = ""


@dataclass
class Action:
    type: ActionType
    question: Question | None = None
    uncovered: list[str] = field(default_factory=list)
    fact: Fact | None = None
    resume: bool = False
    attempt: int = 0
    note: str = ""


@dataclass
class ParkedQuestion:
    text: str
    during: str


@dataclass
class PlannerState:
    index: int = 0
    probes_used: int = 0
    detours_in_row: int = 0
    unclear_in_row: int = 0
    covered: dict[str, set[str]] = field(default_factory=dict)
    asked: list[str] = field(default_factory=list)
    declined: list[str] = field(default_factory=list)
    unheard: list[str] = field(default_factory=list)
    deferred: list[str] = field(default_factory=list)
    revisit_queue: list[str] = field(default_factory=list)
    revisited: list[str] = field(default_factory=list)
    no_response: list[str] = field(default_factory=list)
    revisiting: bool = False
    skipped_time: list[str] = field(default_factory=list)
    parked: list[ParkedQuestion] = field(default_factory=list)
    tangents: int = 0
    off_limits: int = 0
    terminated: bool = False
    time_up: bool = False
    finished: bool = False


class Planner:
    def __init__(
        self,
        script: InterviewScript,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.script = script
        self.state = PlannerState()
        self._clock = clock
        self._t0: float | None = None

    @property
    def current(self) -> Question | None:
        questions = self.script.questions
        if self.state.finished or self.state.index >= len(questions):
            return None
        return questions[self.state.index]

    def elapsed(self) -> float:
        if self._t0 is None:
            return 0.0
        return self._clock() - self._t0

    def remaining(self) -> float:
        return self.script.time_budget_seconds - self.elapsed()

    def uncovered(self, question: Question) -> list[str]:
        done = self.state.covered.get(question.id, set())
        return [point for point in question.rubric if point not in done]

    def start(self) -> Action:
        self._t0 = self._clock()
        question = self._select_from(0)
        if question is None:
            return self._finish()
        return Action(ActionType.GREET, question=question)

    def defer_current(self) -> Action:
        question = self.current
        if question is None:
            return self._finish()
        self._defer(question)
        return self._advance(ActionType.ACK_SKIP, note="silent")

    def time_up(self) -> Action:
        return self._finish(time_up=True)

    def next(self, understanding: Understanding) -> Action:
        if self.state.finished:
            return Action(ActionType.WRAP_UP)
        question = self.current
        if question is None:
            return self._finish()
        intent = understanding.intent
        if intent is Intent.END:
            return self._finish()

        if intent is not Intent.UNCLEAR:
            self.state.unclear_in_row = 0
        self._record(question, understanding.covered_points)

        if intent is Intent.UNCLEAR:
            self.state.unclear_in_row += 1
            if self.state.unclear_in_row > MAX_UNCLEAR_IN_ROW:
                self.state.unheard.append(question.id)
                self._defer(question)
                return self._advance(ActionType.ACK_SKIP, note="unheard")
            return Action(
                ActionType.DIDNT_CATCH,
                question=question,
                attempt=self.state.unclear_in_row,
            )

        if intent is Intent.OFF_LIMITS:
            self.state.off_limits += 1
            if self.state.off_limits >= MAX_OFF_LIMITS:
                self.state.terminated = True
                self._finish()
                return Action(ActionType.END_EARLY)
            return Action(ActionType.REFUSE, question=question, resume=True)

        if intent is Intent.ANSWER:
            self.state.detours_in_row = 0
            pending = self.uncovered(question)
            can_probe = (
                pending
                and not self.state.revisiting
                and self.state.probes_used < question.max_probes
                and self.remaining() > self._mandatory_after(self.state.index)
            )
            if can_probe:
                self.state.probes_used += 1
                return Action(ActionType.PROBE, question=question, uncovered=pending)
            return self._advance(ActionType.ASK)

        if intent is Intent.DONT_KNOW:
            self.state.declined.append(question.id)
            return self._advance(ActionType.ACK_SKIP)

        if intent is Intent.CLARIFY:
            return Action(ActionType.CLARIFY, question=question)

        if intent is Intent.REPEAT:
            return Action(ActionType.REPEAT, question=question)

        if intent is Intent.PAUSE:
            return Action(ActionType.HOLD, question=question)

        if intent is Intent.ASK_FACT:
            self.state.detours_in_row += 1
            if self.state.detours_in_row > MAX_DETOURS_IN_ROW:
                self._park(question, understanding.utterance)
                return Action(ActionType.REDIRECT, question=question, resume=True)
            fact = self.script.fact(understanding.fact_topic)
            if fact is not None:
                return Action(
                    ActionType.ANSWER_FACT, question=question, fact=fact, resume=True
                )
            self._park(question, understanding.utterance)
            return Action(ActionType.PARK, question=question, resume=True)

        self.state.tangents += 1
        self.state.detours_in_row += 1
        return Action(ActionType.REDIRECT, question=question, resume=True)

    def summary(self) -> dict:
        state = self.state
        return {
            "elapsed_seconds": round(self.elapsed(), 1),
            "finished": state.finished,
            "terminated": state.terminated,
            "time_up": state.time_up,
            "asked": list(state.asked),
            "covered": {k: sorted(v) for k, v in state.covered.items()},
            "uncovered": {
                q.id: self.uncovered(q)
                for q in self.script.questions
                if q.id in state.asked
            },
            "declined": list(state.declined),
            "unheard": list(state.unheard),
            "deferred": list(state.deferred),
            "revisited": list(state.revisited),
            "no_response": list(state.no_response),
            "skipped_time": list(state.skipped_time),
            "parked": [asdict(p) for p in state.parked],
            "tangents": state.tangents,
            "off_limits": state.off_limits,
        }

    def _record(self, question: Question, points: list[str]) -> None:
        valid = {p for p in points if p in question.rubric}
        if valid:
            self.state.covered.setdefault(question.id, set()).update(valid)

    def _park(self, question: Question, text: str) -> None:
        self.state.parked.append(ParkedQuestion(text=text, during=question.id))

    def _defer(self, question: Question) -> None:
        bucket = (
            self.state.no_response if self.state.revisiting else self.state.deferred
        )
        if question.id not in bucket:
            bucket.append(question.id)

    def _mandatory_after(self, index: int) -> int:
        return sum(
            q.est_seconds for q in self.script.questions[index + 1 :] if not q.optional
        )

    def _tight(self, index: int) -> bool:
        question = self.script.questions[index]
        needed = question.est_seconds + self._mandatory_after(index)
        return self.remaining() < needed

    def _out_of_time(self) -> bool:
        return self.remaining() <= 0

    def _has_pending(self) -> bool:
        later = any(
            not q.optional for q in self.script.questions[self.state.index + 1 :]
        )
        return later or bool(self.state.deferred)

    def _select_from(self, start: int) -> Question | None:
        questions = self.script.questions
        i = start
        while i < len(questions):
            question = questions[i]
            if question.optional and self._tight(i):
                self.state.skipped_time.append(question.id)
                i += 1
                continue
            self.state.index = i
            self.state.probes_used = 0
            self.state.detours_in_row = 0
            self.state.unclear_in_row = 0
            self.state.asked.append(question.id)
            return question
        self.state.index = len(questions)
        return None

    def _advance(self, kind: ActionType, note: str = "") -> Action:
        if self.state.revisiting:
            return self._next_revisit()
        if self._out_of_time() and self._has_pending():
            return self._finish(time_up=True)
        nxt = self._select_from(self.state.index + 1)
        if nxt is not None:
            return Action(kind, question=nxt, note=note)
        return self._begin_revisit()

    def _begin_revisit(self) -> Action:
        if not self.state.deferred:
            return self._finish()
        self.state.revisiting = True
        self.state.revisit_queue = list(self.state.deferred)
        return self._next_revisit(first=True)

    def _next_revisit(self, first: bool = False) -> Action:
        if self._out_of_time():
            return self._finish(time_up=bool(self.state.revisit_queue))
        questions = self.script.questions
        while self.state.revisit_queue:
            question_id = self.state.revisit_queue.pop(0)
            index = next(
                (i for i, q in enumerate(questions) if q.id == question_id), None
            )
            if index is None:
                continue
            self.state.index = index
            self.state.probes_used = 0
            self.state.detours_in_row = 0
            self.state.unclear_in_row = 0
            self.state.revisited.append(question_id)
            return Action(
                ActionType.REVISIT,
                question=questions[index],
                note="first" if first else "next",
            )
        return self._finish()

    def _finish(self, time_up: bool = False) -> Action:
        self.state.finished = True
        self.state.time_up = time_up
        self.state.index = len(self.script.questions)
        return Action(ActionType.WRAP_UP, note="time_up" if time_up else "")
