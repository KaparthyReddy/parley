from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, tzinfo

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import Drive, Interview, Slot, SlotEvaluator, User
from . import audit, drives, interviews
from .errors import Conflict, Forbidden, NotFound, ValidationError
from .inputs import local_datetime


@dataclass
class ScheduleResult:
    created: list[Slot] = field(default_factory=list)
    reused: list[Slot] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class SlotRow:
    slot: Slot
    candidate: User
    evaluators: list[User]


@dataclass
class UpcomingRow:
    slot: Slot
    interview: Interview
    drive: Drive
    minutes: int


@dataclass
class AssignmentRow:
    slot: Slot
    interview: Interview
    drive: Drive
    candidate: User


def _require_admin(actor: User) -> None:
    if actor.role != "admin":
        raise Forbidden("Only administrators can schedule interviews.")


def assignable_candidates(s: Session, org_id: int) -> list[User]:
    return list(
        s.scalars(
            select(User)
            .where(
                User.org_id == org_id,
                User.role == "interviewee",
                User.status == "active",
            )
            .order_by(User.name, User.id)
        )
    )


def assignable_evaluators(s: Session, org_id: int) -> list[User]:
    return list(
        s.scalars(
            select(User)
            .where(
                User.org_id == org_id,
                User.role == "evaluator",
                User.status == "active",
            )
            .order_by(User.name, User.id)
        )
    )


def _pick_users(
    s: Session, org_id: int, ids, role: str, label: str
) -> list[User]:
    unique = list(dict.fromkeys(ids))
    if not unique:
        return []
    found = list(
        s.scalars(
            select(User).where(
                User.org_id == org_id,
                User.role == role,
                User.status == "active",
                User.id.in_(unique),
            )
        )
    )
    if len(found) != len(unique):
        raise ValidationError(f"Some selected {label} are not available.")
    order = {user_id: index for index, user_id in enumerate(unique)}
    return sorted(found, key=lambda user: order[user.id])


def _slot_for(
    s: Session, org_id: int, interview_id: int, slot_id: int
) -> Slot:
    slot = s.get(Slot, slot_id)
    if slot is None or slot.org_id != org_id or slot.interview_id != interview_id:
        raise NotFound("Slot not found.")
    return slot


def create_slots(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    candidate_ids,
    window_start,
    window_end,
    evaluator_ids=(),
    tz: tzinfo,
    ip: str | None = None,
) -> ScheduleResult:
    _require_admin(actor)
    interview = interviews.get_interview(s, actor.org_id, interview_id)
    if interview.status != "published":
        raise Conflict("Publish the interview before scheduling candidates.")
    drive = drives.get_drive(s, actor.org_id, interview.drive_id)
    start = local_datetime(window_start, "Window start", tz)
    end = local_datetime(window_end, "Window end", tz)
    interviews.check_window(interview, drive, start, end, tz)
    candidates = _pick_users(s, actor.org_id, candidate_ids, "interviewee", "candidates")
    if not candidates:
        raise ValidationError("Choose at least one candidate.")
    evaluators = _pick_users(s, actor.org_id, evaluator_ids, "evaluator", "evaluators")

    result = ScheduleResult()
    now = utcnow()
    for candidate in candidates:
        existing = s.scalar(
            select(Slot).where(
                Slot.interview_id == interview.id, Slot.candidate_id == candidate.id
            )
        )
        if existing is not None and existing.status != "cancelled":
            result.skipped.append((candidate.name, "already scheduled"))
            continue
        if existing is not None:
            existing.status = "scheduled"
            existing.window_start = start
            existing.window_end = end
            existing.updated_at = now
            s.execute(delete(SlotEvaluator).where(SlotEvaluator.slot_id == existing.id))
            slot = existing
            result.reused.append(slot)
        else:
            slot = Slot(
                org_id=actor.org_id,
                interview_id=interview.id,
                candidate_id=candidate.id,
                window_start=start,
                window_end=end,
                status="scheduled",
                created_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            s.add(slot)
            s.flush()
            result.created.append(slot)
        for evaluator in evaluators:
            s.add(SlotEvaluator(slot_id=slot.id, evaluator_id=evaluator.id))
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="slots.scheduled",
        target_type="interview",
        target_id=interview.id,
        detail={
            "created": len(result.created),
            "reused": len(result.reused),
            "skipped": len(result.skipped),
        },
        ip=ip,
    )
    return result


def cancel_slot(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    slot_id: int,
    ip: str | None = None,
) -> Slot:
    _require_admin(actor)
    slot = _slot_for(s, actor.org_id, interview_id, slot_id)
    if slot.status == "cancelled":
        raise Conflict("This slot is already cancelled.")
    if slot.status != "scheduled":
        raise Conflict("This slot can no longer be cancelled.")
    slot.status = "cancelled"
    slot.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="slot.cancelled",
        target_type="slot",
        target_id=slot.id,
        ip=ip,
    )
    return slot


def update_window(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    slot_id: int,
    window_start,
    window_end,
    tz: tzinfo,
    ip: str | None = None,
) -> Slot:
    _require_admin(actor)
    slot = _slot_for(s, actor.org_id, interview_id, slot_id)
    if slot.status != "scheduled":
        raise Conflict("Only scheduled slots can be changed.")
    interview = interviews.get_interview(s, actor.org_id, interview_id)
    drive = drives.get_drive(s, actor.org_id, interview.drive_id)
    start = local_datetime(window_start, "Window start", tz)
    end = local_datetime(window_end, "Window end", tz)
    interviews.check_window(interview, drive, start, end, tz)
    slot.window_start = start
    slot.window_end = end
    slot.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="slot.rescheduled",
        target_type="slot",
        target_id=slot.id,
        ip=ip,
    )
    return slot


def set_evaluators(
    s: Session,
    *,
    actor: User,
    interview_id: int,
    slot_id: int,
    evaluator_ids,
    ip: str | None = None,
) -> list[User]:
    _require_admin(actor)
    slot = _slot_for(s, actor.org_id, interview_id, slot_id)
    if slot.status == "cancelled":
        raise Conflict("Cancelled slots cannot be changed.")
    evaluators = _pick_users(s, actor.org_id, evaluator_ids, "evaluator", "evaluators")
    s.execute(delete(SlotEvaluator).where(SlotEvaluator.slot_id == slot.id))
    for evaluator in evaluators:
        s.add(SlotEvaluator(slot_id=slot.id, evaluator_id=evaluator.id))
    slot.updated_at = utcnow()
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="slot.evaluators",
        target_type="slot",
        target_id=slot.id,
        detail={"evaluators": [evaluator.id for evaluator in evaluators]},
        ip=ip,
    )
    return evaluators


def list_slots(s: Session, org_id: int, interview_id: int) -> list[SlotRow]:
    pairs = list(
        s.execute(
            select(Slot, User)
            .join(User, User.id == Slot.candidate_id)
            .where(Slot.org_id == org_id, Slot.interview_id == interview_id)
            .order_by(Slot.window_start, User.name, Slot.id)
        )
    )
    slot_ids = [slot.id for slot, _candidate in pairs]
    by_slot: dict[int, list[User]] = {slot_id: [] for slot_id in slot_ids}
    if slot_ids:
        links = s.execute(
            select(SlotEvaluator.slot_id, User)
            .join(User, User.id == SlotEvaluator.evaluator_id)
            .where(SlotEvaluator.slot_id.in_(slot_ids))
            .order_by(User.name, User.id)
        )
        for slot_id, evaluator in links:
            by_slot[slot_id].append(evaluator)
    return [
        SlotRow(slot, candidate, by_slot[slot.id]) for slot, candidate in pairs
    ]


def candidate_upcoming(
    s: Session, user: User, *, now: datetime | None = None
) -> list[UpcomingRow]:
    now = now or utcnow()
    stmt = (
        select(Slot, Interview, Drive)
        .select_from(Slot)
        .join(Interview, Slot.interview_id == Interview.id)
        .join(Drive, Interview.drive_id == Drive.id)
        .where(
            Slot.candidate_id == user.id,
            Slot.status == "scheduled",
            Interview.status == "published",
            Slot.window_end > now,
        )
        .order_by(Slot.window_start, Slot.id)
    )
    return [
        UpcomingRow(slot, interview, drive, interviews.effective_duration(interview, drive))
        for slot, interview, drive in s.execute(stmt)
    ]


def evaluator_assignments(s: Session, user: User) -> list[AssignmentRow]:
    stmt = (
        select(Slot, Interview, Drive, User)
        .select_from(Slot)
        .join(SlotEvaluator, SlotEvaluator.slot_id == Slot.id)
        .join(Interview, Slot.interview_id == Interview.id)
        .join(Drive, Interview.drive_id == Drive.id)
        .join(User, User.id == Slot.candidate_id)
        .where(SlotEvaluator.evaluator_id == user.id, Slot.status != "cancelled")
        .order_by(Slot.window_start, Slot.id)
    )
    return [
        AssignmentRow(slot, interview, drive, candidate)
        for slot, interview, drive, candidate in s.execute(stmt)
    ]
