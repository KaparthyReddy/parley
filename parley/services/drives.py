from __future__ import annotations

from dataclasses import dataclass
from datetime import tzinfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db.models import DRIVE_KINDS, Drive, Interview, Slot, User
from . import audit
from .errors import Conflict, Forbidden, NotFound, ValidationError
from .inputs import date_field, int_field, text_field


@dataclass
class DriveRow:
    drive: Drive
    interviews: int


def _require_admin(actor: User) -> None:
    if actor.role != "admin":
        raise Forbidden("Only administrators can manage sessions.")


def get_drive(s: Session, org_id: int, drive_id: int) -> Drive:
    drive = s.get(Drive, drive_id)
    if drive is None or drive.org_id != org_id:
        raise NotFound("Session not found.")
    return drive


def drive_form(drive: Drive) -> dict:
    return {
        "name": drive.name,
        "kind": drive.kind,
        "starts_on": drive.starts_on.isoformat(),
        "ends_on": drive.ends_on.isoformat(),
        "default_duration": (
            "" if drive.default_duration_minutes is None else str(drive.default_duration_minutes)
        ),
        "notes": drive.notes or "",
    }


def _clean(name, kind, starts_on, ends_on, default_duration, notes) -> dict:
    cleaned_kind = (kind or "").strip()
    if cleaned_kind not in DRIVE_KINDS:
        raise ValidationError("Choose a valid session type.")
    start = date_field(starts_on, "Start date")
    end = date_field(ends_on, "End date")
    if end < start:
        raise ValidationError("The end date must be on or after the start date.")
    return {
        "name": text_field(name, "Name", 200),
        "kind": cleaned_kind,
        "starts_on": start,
        "ends_on": end,
        "default_duration_minutes": int_field(
            default_duration, "Default duration", 1, 240, blank_ok=True
        ),
        "notes": text_field(notes, "Notes", 2000, required=False, multiline=True) or None,
    }


def _name_taken(s: Session, org_id: int, name: str, exclude_id: int | None = None) -> bool:
    stmt = select(Drive.id).where(
        Drive.org_id == org_id, func.lower(Drive.name) == name.lower()
    )
    if exclude_id is not None:
        stmt = stmt.where(Drive.id != exclude_id)
    return s.scalar(stmt) is not None


def list_drives(s: Session, org_id: int) -> list[DriveRow]:
    drives = list(
        s.scalars(
            select(Drive)
            .where(Drive.org_id == org_id)
            .order_by(Drive.starts_on.desc(), Drive.id.desc())
        )
    )
    counts = dict(
        s.execute(
            select(Interview.drive_id, func.count())
            .where(Interview.org_id == org_id)
            .group_by(Interview.drive_id)
        ).all()
    )
    return [DriveRow(drive, counts.get(drive.id, 0)) for drive in drives]


def create_drive(
    s: Session,
    *,
    actor: User,
    name,
    kind,
    starts_on,
    ends_on,
    default_duration,
    notes,
    ip: str | None = None,
) -> Drive:
    _require_admin(actor)
    values = _clean(name, kind, starts_on, ends_on, default_duration, notes)
    if _name_taken(s, actor.org_id, values["name"]):
        raise Conflict("A session with this name already exists.")
    drive = Drive(org_id=actor.org_id, **values)
    s.add(drive)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="drive.created",
        target_type="drive",
        target_id=drive.id,
        detail={"name": drive.name},
        ip=ip,
    )
    return drive


def _check_range(s: Session, drive: Drive, start, end, tz: tzinfo) -> None:
    interviews = s.scalars(select(Interview).where(Interview.drive_id == drive.id))
    for interview in interviews:
        if interview.day is not None and not (start <= interview.day <= end):
            raise ValidationError(
                f'The interview "{interview.title}" is set for '
                f"{interview.day.isoformat()}, which is outside these dates."
            )
    rows = s.execute(
        select(Slot)
        .join(Interview, Slot.interview_id == Interview.id)
        .where(Interview.drive_id == drive.id, Slot.status != "cancelled")
    )
    for (slot,) in rows:
        first = slot.window_start.astimezone(tz).date()
        last = slot.window_end.astimezone(tz).date()
        if not (start <= first <= end and start <= last <= end):
            raise ValidationError(
                "A scheduled slot would fall outside these dates. "
                "Cancel or move it first."
            )


def update_drive(
    s: Session,
    *,
    actor: User,
    drive_id: int,
    name,
    kind,
    starts_on,
    ends_on,
    default_duration,
    notes,
    tz: tzinfo,
    ip: str | None = None,
) -> Drive:
    _require_admin(actor)
    drive = get_drive(s, actor.org_id, drive_id)
    values = _clean(name, kind, starts_on, ends_on, default_duration, notes)
    if _name_taken(s, actor.org_id, values["name"], exclude_id=drive.id):
        raise Conflict("A session with this name already exists.")
    _check_range(s, drive, values["starts_on"], values["ends_on"], tz)
    for key, value in values.items():
        setattr(drive, key, value)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="drive.updated",
        target_type="drive",
        target_id=drive.id,
        detail={"name": drive.name},
        ip=ip,
    )
    return drive


def delete_drive(
    s: Session, *, actor: User, drive_id: int, ip: str | None = None
) -> None:
    _require_admin(actor)
    drive = get_drive(s, actor.org_id, drive_id)
    has_interviews = s.scalar(
        select(Interview.id).where(Interview.drive_id == drive.id).limit(1)
    )
    if has_interviews is not None:
        raise Conflict("Delete its interviews first.")
    name = drive.name
    s.delete(drive)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="drive.deleted",
        target_type="drive",
        target_id=drive_id,
        detail={"name": name},
        ip=ip,
    )
