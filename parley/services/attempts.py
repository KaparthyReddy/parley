from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import Drive, Interview, Slot, User
from ..db.models_runs import Attempt
from . import audit, consents
from .errors import Conflict, NotFound, ValidationError

JOIN_EARLY = timedelta(minutes=15)
MAX_ATTEMPTS = 3
NO_ATTEMPTS = "You have no attempts left for this interview."
STATUS_MESSAGES = {
    "completed": "You have already completed this interview.",
    "cancelled": "This interview was cancelled.",
    "missed": "The window for this interview has passed.",
}


@dataclass
class JoinInfo:
    state: str
    can_check: bool
    can_start: bool


@dataclass
class SlotView:
    slot: Slot
    interview: Interview
    drive: Drive
    attempts: list[Attempt]

    @property
    def open_attempt(self) -> Attempt | None:
        for attempt in reversed(self.attempts):
            if attempt.ended_at is None:
                return attempt
        return None

    @property
    def remaining(self) -> int:
        return max(0, MAX_ATTEMPTS - len(self.attempts))


def join_info(slot: Slot, now: datetime) -> JoinInfo:
    if now > slot.window_end:
        return JoinInfo("closed", False, False)
    if now >= slot.window_start:
        return JoinInfo("open", True, True)
    if now >= slot.window_start - JOIN_EARLY:
        return JoinInfo("check", True, False)
    return JoinInfo("early", False, False)


def list_attempts(s: Session, slot_id: int) -> list[Attempt]:
    return list(
        s.scalars(
            select(Attempt).where(Attempt.slot_id == slot_id).order_by(Attempt.id)
        )
    )


def open_attempt(s: Session, slot_id: int) -> Attempt | None:
    return s.scalar(
        select(Attempt)
        .where(Attempt.slot_id == slot_id, Attempt.ended_at.is_(None))
        .order_by(Attempt.id.desc())
        .limit(1)
    )


def load(s: Session, user: User, slot_id: int) -> SlotView:
    slot = s.get(Slot, slot_id)
    if slot is None or slot.candidate_id != user.id or slot.org_id != user.org_id:
        raise NotFound("Interview not found.")
    interview = s.get(Interview, slot.interview_id)
    drive = s.get(Drive, interview.drive_id)
    return SlotView(slot, interview, drive, list_attempts(s, slot.id))


def blocked_reason(view: SlotView, now: datetime) -> str | None:
    slot, interview = view.slot, view.interview
    if interview.status != "published":
        return "This interview is not available right now."
    if slot.status == "completed":
        if view.attempts and all(a.end_reason == "disconnected" for a in view.attempts):
            return NO_ATTEMPTS
        return STATUS_MESSAGES["completed"]
    if slot.status in STATUS_MESSAGES:
        return STATUS_MESSAGES[slot.status]
    current = view.open_attempt
    if current is None and view.remaining == 0:
        return NO_ATTEMPTS
    if now > slot.window_end and (current is None or current.started_at is None):
        return "The window for this interview has closed."
    return None


def finish(
    s: Session, attempt_id: int, reason: str, *, now: datetime | None = None
) -> Attempt | None:
    now = now or utcnow()
    attempt = s.get(Attempt, attempt_id)
    if attempt is None or attempt.ended_at is not None:
        return attempt
    attempt.ended_at = now
    attempt.end_reason = reason
    slot = s.get(Slot, attempt.slot_id)
    total = (
        s.scalar(
            select(func.count())
            .select_from(Attempt)
            .where(Attempt.slot_id == attempt.slot_id)
        )
        or 0
    )
    if (
        slot is not None
        and slot.status == "scheduled"
        and (reason != "disconnected" or total >= MAX_ATTEMPTS)
    ):
        slot.status = "completed"
        slot.updated_at = now
    s.flush()
    audit.record(
        s,
        org_id=attempt.org_id,
        actor_id=attempt.candidate_id,
        action="attempt.ended",
        target_type="attempt",
        target_id=attempt.id,
        detail={"reason": reason},
        now=now,
    )
    return attempt


def begin(
    s: Session, attempt_id: int, *, now: datetime | None = None
) -> Attempt | None:
    attempt = s.get(Attempt, attempt_id)
    if attempt is None or attempt.ended_at is not None or attempt.started_at is not None:
        return attempt
    attempt.started_at = now or utcnow()
    s.flush()
    audit.record(
        s,
        org_id=attempt.org_id,
        actor_id=attempt.candidate_id,
        action="attempt.started",
        target_type="attempt",
        target_id=attempt.id,
        now=attempt.started_at,
    )
    return attempt


def start_attempt(
    s: Session,
    *,
    user: User,
    slot_id: int,
    consent: bool,
    ip: str | None = None,
    now: datetime | None = None,
    live=frozenset(),
) -> Attempt:
    now = now or utcnow()
    view = load(s, user, slot_id)
    current = view.open_attempt
    if current is not None and current.started_at is not None:
        if current.id in live:
            raise Conflict("This interview is already open in another window.")
        finish(s, current.id, "disconnected", now=now)
        view = load(s, user, slot_id)
        current = view.open_attempt
    reason = blocked_reason(view, now)
    if reason:
        raise Conflict(reason)
    if not join_info(view.slot, now).can_start:
        raise Conflict("The interview window is not open yet.")
    if not consents.has_consent(s, user.id):
        if not consent:
            raise ValidationError("Please read and accept the notice to continue.")
        consents.record(s, user, ip=ip, now=now)
    if current is not None:
        return current
    attempt = Attempt(
        org_id=view.slot.org_id,
        slot_id=view.slot.id,
        candidate_id=user.id,
        created_at=now,
    )
    s.add(attempt)
    s.flush()
    audit.record(
        s,
        org_id=attempt.org_id,
        actor_id=user.id,
        action="attempt.created",
        target_type="attempt",
        target_id=attempt.id,
        detail={"slot": view.slot.id},
        ip=ip,
        now=now,
    )
    return attempt


def validate(
    s: Session,
    *,
    user_id: int,
    attempt_id: int,
    now: datetime | None = None,
    live=frozenset(),
) -> tuple[Attempt, Slot, Interview, Drive]:
    now = now or utcnow()
    attempt = s.get(Attempt, attempt_id)
    if (
        attempt is None
        or attempt.candidate_id != user_id
        or attempt.ended_at is not None
    ):
        raise NotFound("Interview not found.")
    slot = s.get(Slot, attempt.slot_id)
    interview = s.get(Interview, slot.interview_id)
    drive = s.get(Drive, interview.drive_id)
    if interview.status != "published":
        raise Conflict("This interview is not available right now.")
    if slot.status != "scheduled":
        raise Conflict(STATUS_MESSAGES.get(slot.status, "This interview is not available."))
    if attempt.started_at is None and not join_info(slot, now).can_start:
        raise Conflict("The interview window is not open.")
    if attempt.id in live:
        raise Conflict("This interview is already open in another window.")
    return attempt, slot, interview, drive


def end_reason(
    *, terminated: bool, finished: bool, time_up: bool, stop_requested: bool
) -> str:
    if terminated:
        return "terminated"
    if finished:
        return "time_up" if time_up else "completed"
    if stop_requested:
        return "ended_by_candidate"
    return "disconnected"
