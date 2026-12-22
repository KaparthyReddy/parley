from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import Drive, Interview, Slot, User
from ..db.models_runs import Attempt
from . import attempts, slots

STALE_AFTER = timedelta(hours=6)


@dataclass
class UpcomingItem:
    slot: Slot
    interview: Interview
    drive: Drive
    minutes: int
    info: attempts.JoinInfo
    attempt: Attempt | None


@dataclass
class HistoryRow:
    slot: Slot
    interview: Interview
    drive: Drive
    attempts: list[Attempt]
    status: str
    result: str
    tone: str


def sweep_missed(s: Session, now: datetime | None = None) -> int:
    now = now or utcnow()
    cutoff = now - STALE_AFTER
    for attempt in list(s.scalars(select(Attempt).where(Attempt.ended_at.is_(None)))):
        if (attempt.started_at or attempt.created_at) < cutoff:
            attempts.finish(s, attempt.id, "disconnected", now=now)
    s.flush()
    open_slots = select(Attempt.slot_id).where(Attempt.ended_at.is_(None))
    overdue = list(
        s.scalars(
            select(Slot).where(
                Slot.status == "scheduled",
                Slot.window_end < now,
                Slot.id.not_in(open_slots),
            )
        )
    )
    for slot in overdue:
        slot.status = "missed"
        slot.updated_at = now
    s.flush()
    return len(overdue)


def upcoming_items(
    s: Session, user: User, now: datetime | None = None
) -> list[UpcomingItem]:
    now = now or utcnow()
    return [
        UpcomingItem(
            row.slot,
            row.interview,
            row.drive,
            row.minutes,
            attempts.join_info(row.slot, now),
            attempts.open_attempt(s, row.slot.id),
        )
        for row in slots.candidate_upcoming(s, user, now=now)
    ]


def status_labels(slot: Slot) -> tuple[str, str, str]:
    if slot.status == "completed":
        return "Completed", "Awaiting result", "ok"
    if slot.status == "missed":
        return "Missed", "-", "off"
    if slot.status == "cancelled":
        return "Cancelled", "-", "off"
    return "Upcoming", "-", ""


def history_rows(
    s: Session, user: User, now: datetime | None = None
) -> list[HistoryRow]:
    triples = list(
        s.execute(
            select(Slot, Interview, Drive)
            .select_from(Slot)
            .join(Interview, Slot.interview_id == Interview.id)
            .join(Drive, Interview.drive_id == Drive.id)
            .where(Slot.candidate_id == user.id, Slot.org_id == user.org_id)
            .order_by(Slot.window_start.desc(), Slot.id.desc())
        )
    )
    ids = [slot.id for slot, _interview, _drive in triples]
    by_slot: dict[int, list[Attempt]] = {slot_id: [] for slot_id in ids}
    if ids:
        for attempt in s.scalars(
            select(Attempt).where(Attempt.slot_id.in_(ids)).order_by(Attempt.id)
        ):
            by_slot[attempt.slot_id].append(attempt)
    rows = []
    for slot, interview, drive in triples:
        status, result, tone = status_labels(slot)
        rows.append(
            HistoryRow(slot, interview, drive, by_slot[slot.id], status, result, tone)
        )
    return rows
