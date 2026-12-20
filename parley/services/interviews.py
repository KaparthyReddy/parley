from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta, tzinfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import (
    DIFFICULTIES,
    Drive,
    Interview,
    InterviewFact,
    InterviewQuestion,
    Slot,
    User,
)
from . import audit, drives
from .errors import Conflict, Forbidden, NotFound, ValidationError
from .inputs import (
    bool_field,
    date_field,
    float_field,
    int_field,
    rubric_field,
    text_field,
)

DEFAULT_PERSONA = (
    "Warm, concise and curious. Speaks in short, natural sentences. "
    "Never evaluates or comments on the quality of the candidate's answers. "
    "Never promises outcomes, salary or timelines beyond the fact sheet."
)
DEFAULT_INTRO = (
    "Hi, I'm {name}, an AI interviewer from {company}. This is a short conversation "
    "for the {role} role, around {minutes} minutes. Feel free to ask me questions "
    "along the way, and if I can't answer one I'll pass it to the recruiter. "
    "Let's get started."
)
DEFAULT_OUTRO = (
    "That's everything from my side. Thanks for your time. The recruiter will review "
    "this conversation and follow up with you. Have a great day!"
)
MAX_QUESTIONS = 50
MAX_FACTS = 50
FALLBACK_MINUTES = 15


@dataclass
class InterviewRow:
    interview: Interview
    drive: Drive
    questions: int
    slots: int


def _require_admin(actor: User) -> None:
    if actor.role != "admin":
        raise Forbidden("Only administrators can manage interviews.")


def _ensure_draft(interview: Interview) -> None:
    if interview.status != "draft":
        raise Conflict("Unpublish the interview to edit it.")


def get_interview(s: Session, org_id: int, interview_id: int) -> Interview:
    interview = s.get(Interview, interview_id)
    if interview is None or interview.org_id != org_id:
        raise NotFound("Interview not found.")
    return interview


def list_questions(s: Session, interview_id: int) -> list[InterviewQuestion]:
    return list(
        s.scalars(
            select(InterviewQuestion)
            .where(InterviewQuestion.interview_id == interview_id)
            .order_by(InterviewQuestion.position, InterviewQuestion.id)
        )
    )


def list_facts(s: Session, interview_id: int) -> list[InterviewFact]:
    return list(
        s.scalars(
            select(InterviewFact)
            .where(InterviewFact.interview_id == interview_id)
            .order_by(InterviewFact.id)
        )
    )


def rubric_of(question: InterviewQuestion) -> list[str]:
    try:
        data = json.loads(question.rubric_json or "[]")
    except ValueError:
        return []
    return [item for item in data if isinstance(item, str)]


def effective_duration(interview: Interview, drive: Drive) -> int:
    return (
        interview.duration_minutes
        or drive.default_duration_minutes
        or FALLBACK_MINUTES
    )


def default_question_count(minutes: int, questions) -> int:
    if not questions:
        return 0
    average = sum(q.est_seconds for q in questions) / len(questions)
    budget = minutes * 60 * 0.85
    return max(1, min(len(questions), int(budget // average)))


def target_count(interview: Interview, drive: Drive, questions) -> int:
    if not questions:
        return 0
    if interview.question_count:
        return min(interview.question_count, len(questions))
    return default_question_count(effective_duration(interview, drive), questions)


def estimate(interview: Interview, drive: Drive, questions) -> dict:
    minutes = effective_duration(interview, drive)
    target = target_count(interview, drive, questions)
    seconds = sum(q.est_seconds for q in questions[:target] if not q.optional)
    return {
        "minutes": minutes,
        "pool": len(questions),
        "default": default_question_count(minutes, questions),
        "target": target,
        "seconds": seconds,
        "fits": seconds <= minutes * 60,
        "capped": bool(
            interview.question_count and interview.question_count > len(questions)
        ),
    }


def default_form() -> dict:
    return {
        "round_no": "1",
        "scope": "session",
        "retries_max": "3",
        "think_policy": "difficulty",
        "interviewer_name": "Alex",
        "persona": DEFAULT_PERSONA,
        "intro": DEFAULT_INTRO,
        "outro": DEFAULT_OUTRO,
    }


def settings_form(interview: Interview) -> dict:
    return {
        "title": interview.title,
        "role_title": interview.role_title,
        "round_no": str(interview.round_no),
        "scope": interview.scope,
        "day": interview.day.isoformat() if interview.day else "",
        "duration": "" if interview.duration_minutes is None else str(interview.duration_minutes),
        "question_count": "" if interview.question_count is None else str(interview.question_count),
        "retries_max": str(interview.retries_max),
        "think_policy": interview.think_policy,
        "think_fixed": "" if interview.think_seconds_fixed is None else str(interview.think_seconds_fixed),
        "interviewer_name": interview.interviewer_name,
        "persona": interview.persona,
        "intro": interview.intro,
        "outro": interview.outro,
    }


def check_window(interview: Interview, drive: Drive, start, end, tz: tzinfo) -> None:
    if end <= start:
        raise ValidationError("The window must end after it starts.")
    minutes = effective_duration(interview, drive)
    if end - start < timedelta(minutes=minutes):
        raise ValidationError(
            f"The window must be at least as long as the interview ({minutes} minutes)."
        )
    first = start.astimezone(tz).date()
    last = end.astimezone(tz).date()
    if interview.scope == "day":
        if interview.day is None or first != interview.day or last != interview.day:
            day = interview.day.isoformat() if interview.day else "a single day"
            raise ValidationError(
                f"This interview is set for {day}. Choose a window on that day."
            )
    elif first < drive.starts_on or last > drive.ends_on:
        raise ValidationError(
            "The window must fall within the session dates "
            f"({drive.starts_on.isoformat()} to {drive.ends_on.isoformat()})."
        )


def _clean_settings(form: dict, drive: Drive) -> dict:
    scope = (form.get("scope") or "session").strip()
    if scope not in ("session", "day"):
        raise ValidationError(
            "Choose whether the time limit applies to the whole session or one day."
        )
    day = None
    if scope == "day":
        day = date_field(form.get("day"), "Day")
        if not drive.starts_on <= day <= drive.ends_on:
            raise ValidationError(
                "The day must fall within the session dates "
                f"({drive.starts_on.isoformat()} to {drive.ends_on.isoformat()})."
            )
    policy = (form.get("think_policy") or "difficulty").strip()
    if policy not in ("difficulty", "fixed"):
        raise ValidationError("Choose how think time is set.")
    fixed = None
    if policy == "fixed":
        fixed = int_field(form.get("think_fixed"), "Think time", 5, 600)
    return {
        "title": text_field(form.get("title"), "Title", 200),
        "role_title": text_field(form.get("role_title"), "Role", 200),
        "round_no": int_field(form.get("round_no"), "Round", 1, 20, default=1),
        "scope": scope,
        "day": day,
        "duration_minutes": int_field(
            form.get("duration"), "Duration", 1, 240, blank_ok=True
        ),
        "question_count": int_field(
            form.get("question_count"),
            "Number of questions",
            1,
            MAX_QUESTIONS,
            blank_ok=True,
        ),
        "retries_max": int_field(form.get("retries_max"), "Retry limit", 0, 10, default=3),
        "think_policy": policy,
        "think_seconds_fixed": fixed,
        "interviewer_name": text_field(
            form.get("interviewer_name"), "Interviewer name", 40, required=False
        )
        or "Alex",
        "persona": text_field(
            form.get("persona"), "Persona", 1000, required=False, multiline=True
        )
        or DEFAULT_PERSONA,
        "intro": text_field(
            form.get("intro"), "Opening", 2000, required=False, multiline=True
        )
        or DEFAULT_INTRO,
        "outro": text_field(
            form.get("outro"), "Closing", 2000, required=False, multiline=True
        )
        or DEFAULT_OUTRO,
    }


def list_interviews(
    s: Session, org_id: int, *, drive_id: int | None = None
) -> list[InterviewRow]:
    stmt = (
        select(Interview, Drive)
        .join(Drive, Interview.drive_id == Drive.id)
        .where(Interview.org_id == org_id)
    )
    if drive_id is not None:
        stmt = stmt.where(Interview.drive_id == drive_id)
    stmt = stmt.order_by(Drive.starts_on.desc(), Interview.round_no, Interview.id)
    pairs = list(s.execute(stmt))
    ids = [interview.id for interview, _drive in pairs]
    question_counts: dict[int, int] = {}
    slot_counts: dict[int, int] = {}
    if ids:
        question_counts = dict(
            s.execute(
                select(InterviewQuestion.interview_id, func.count())
                .where(InterviewQuestion.interview_id.in_(ids))
                .group_by(InterviewQuestion.interview_id)
            ).all()
        )
        slot_counts = dict(
            s.execute(
                select(Slot.interview_id, func.count())
                .where(Slot.interview_id.in_(ids), Slot.status != "cancelled")
                .group_by(Slot.interview_id)
            ).all()
        )
    return [
        InterviewRow(
            interview, drive, question_counts.get(interview.id, 0), slot_counts.get(interview.id, 0)
        )
        for interview, drive in pairs
    ]


def create_interview(
    s: Session, *, actor: User, form: dict, ip: str | None = None
) -> Interview:
    _require_admin(actor)
    drive_id = int_field(form.get("drive_id"), "Session", 1, 10**9)
    drive = drives.get_drive(s, actor.org_id, drive_id)
    values = _clean_settings(form, drive)
    now = utcnow()
    interview = Interview(
        org_id=actor.org_id,
        drive_id=drive.id,
        mode="manual",
        status="draft",
        created_at=now,
        updated_at=now,
        **values,
    )
    s.add(interview)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="interview.created",
        target_type="interview",
        target_id=interview.id,
        detail={"title": interview.title},
        ip=ip,
    )
    return interview


def update_interview(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    form: dict,
    tz: tzinfo,
    ip: str | None = None,
) -> Interview:
    _require_admin(actor)
    interview = get_interview(s, actor.org_id, interview_id)
    _ensure_draft(interview)
    drive = drives.get_drive(s, actor.org_id, interview.drive_id)
    values = _clean_settings(form, drive)
    for key, value in values.items():
        setattr(interview, key, value)
    active = s.scalars(
        select(Slot).where(Slot.interview_id == interview.id, Slot.status != "cancelled")
    )
    for slot in active:
        check_window(interview, drive, slot.window_start, slot.window_end, tz)
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="interview.updated",
        target_type="interview",
        target_id=interview.id,
        ip=ip,
    )
    return interview


def publish(
    s: Session, *, actor: User, interview_id: int, ip: str | None = None
) -> Interview:
    _require_admin(actor)
    interview = get_interview(s, actor.org_id, interview_id)
    if interview.status == "published":
        return interview
    if not list_questions(s, interview.id):
        raise Conflict("Add at least one question before publishing.")
    now = utcnow()
    interview.status = "published"
    interview.published_at = now
    interview.updated_at = now
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="interview.published",
        target_type="interview",
        target_id=interview.id,
        ip=ip,
    )
    return interview


def unpublish(
    s: Session, *, actor: User, interview_id: int, ip: str | None = None
) -> Interview:
    _require_admin(actor)
    interview = get_interview(s, actor.org_id, interview_id)
    if interview.status == "draft":
        return interview
    interview.status = "draft"
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="interview.unpublished",
        target_type="interview",
        target_id=interview.id,
        ip=ip,
    )
    return interview


def delete_interview(
    s: Session, *, actor: User, interview_id: int, ip: str | None = None
) -> None:
    _require_admin(actor)
    interview = get_interview(s, actor.org_id, interview_id)
    if interview.status == "published":
        raise Conflict("Unpublish the interview before deleting it.")
    active = s.scalar(
        select(Slot.id)
        .where(Slot.interview_id == interview.id, Slot.status != "cancelled")
        .limit(1)
    )
    if active is not None:
        raise Conflict("Cancel its scheduled slots before deleting the interview.")
    title = interview.title
    s.delete(interview)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="interview.deleted",
        target_type="interview",
        target_id=interview_id,
        detail={"title": title},
        ip=ip,
    )


def _question_values(form: dict) -> dict:
    difficulty = (form.get("difficulty") or "medium").strip()
    if difficulty not in DIFFICULTIES:
        raise ValidationError("Choose a valid difficulty.")
    return {
        "text": text_field(form.get("text"), "Question", 1000),
        "expected_answer": text_field(
            form.get("expected_answer"), "Expected answer", 4000, required=False, multiline=True
        )
        or None,
        "rubric_json": json.dumps(rubric_field(form.get("rubric"))),
        "difficulty": difficulty,
        "think_seconds": int_field(
            form.get("think_seconds"), "Think time", 5, 600, blank_ok=True
        ),
        "est_seconds": int_field(
            form.get("est_seconds"), "Estimated answer time", 10, 900, default=90
        ),
        "weight": float_field(form.get("weight"), "Weight", 0.1, 10, default=1.0),
        "optional": bool_field(form.get("optional")),
        "max_probes": int_field(form.get("max_probes"), "Follow-ups", 0, 3, default=1),
    }


def _draft_interview(s: Session, actor: User, interview_id: int) -> Interview:
    _require_admin(actor)
    interview = get_interview(s, actor.org_id, interview_id)
    _ensure_draft(interview)
    return interview


def _own_question(
    s: Session, interview: Interview, question_id: int
) -> InterviewQuestion:
    question = s.get(InterviewQuestion, question_id)
    if question is None or question.interview_id != interview.id:
        raise NotFound("Question not found.")
    return question


def add_question(
    s: Session, *, actor: User, interview_id: int, form: dict, ip: str | None = None
) -> InterviewQuestion:
    interview = _draft_interview(s, actor, interview_id)
    values = _question_values(form)
    existing = list_questions(s, interview.id)
    if len(existing) >= MAX_QUESTIONS:
        raise Conflict(f"An interview can have at most {MAX_QUESTIONS} questions.")
    position = (existing[-1].position if existing else 0) + 1
    question = InterviewQuestion(
        interview_id=interview.id, position=position, source="manual", **values
    )
    s.add(question)
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="question.added",
        target_type="interview",
        target_id=interview.id,
        detail={"question": question.id},
        ip=ip,
    )
    return question


def update_question(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    question_id: int,
    form: dict,
    ip: str | None = None,
) -> InterviewQuestion:
    interview = _draft_interview(s, actor, interview_id)
    question = _own_question(s, interview, question_id)
    for key, value in _question_values(form).items():
        setattr(question, key, value)
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="question.updated",
        target_type="interview",
        target_id=interview.id,
        detail={"question": question.id},
        ip=ip,
    )
    return question


def delete_question(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    question_id: int,
    ip: str | None = None,
) -> None:
    interview = _draft_interview(s, actor, interview_id)
    question = _own_question(s, interview, question_id)
    s.delete(question)
    s.flush()
    for index, remaining in enumerate(list_questions(s, interview.id), start=1):
        remaining.position = index
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="question.deleted",
        target_type="interview",
        target_id=interview.id,
        detail={"question": question_id},
        ip=ip,
    )


def move_question(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    question_id: int,
    direction: str,
    ip: str | None = None,
) -> None:
    interview = _draft_interview(s, actor, interview_id)
    if direction not in ("up", "down"):
        raise ValidationError("Choose a direction.")
    question = _own_question(s, interview, question_id)
    ordered = list_questions(s, interview.id)
    index = next(i for i, item in enumerate(ordered) if item.id == question.id)
    other_index = index - 1 if direction == "up" else index + 1
    if other_index < 0 or other_index >= len(ordered):
        return
    other = ordered[other_index]
    question.position, other.position = other.position, question.position
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="question.moved",
        target_type="interview",
        target_id=interview.id,
        detail={"question": question.id, "direction": direction},
        ip=ip,
    )


def add_fact(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    topic,
    answer,
    ip: str | None = None,
) -> InterviewFact:
    interview = _draft_interview(s, actor, interview_id)
    topic_text = text_field(topic, "Topic", 120)
    answer_text = text_field(answer, "Answer", 1000, multiline=True)
    existing = list_facts(s, interview.id)
    if len(existing) >= MAX_FACTS:
        raise Conflict(f"An interview can have at most {MAX_FACTS} facts.")
    if any(fact.topic.lower() == topic_text.lower() for fact in existing):
        raise Conflict("This topic already has an answer.")
    fact = InterviewFact(interview_id=interview.id, topic=topic_text, answer=answer_text)
    s.add(fact)
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="fact.added",
        target_type="interview",
        target_id=interview.id,
        detail={"topic": topic_text},
        ip=ip,
    )
    return fact


def delete_fact(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    fact_id: int,
    ip: str | None = None,
) -> None:
    interview = _draft_interview(s, actor, interview_id)
    fact = s.get(InterviewFact, fact_id)
    if fact is None or fact.interview_id != interview.id:
        raise NotFound("Fact not found.")
    topic = fact.topic
    s.delete(fact)
    interview.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="fact.deleted",
        target_type="interview",
        target_id=interview.id,
        detail={"topic": topic},
        ip=ip,
    )
