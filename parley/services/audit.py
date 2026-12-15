from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import AuditLog


def record(
    s: Session,
    *,
    org_id: int | None,
    actor_id: int | None,
    action: str,
    target_type: str | None = None,
    target_id: int | str | None = None,
    detail: dict | None = None,
    ip: str | None = None,
    now: datetime | None = None,
) -> AuditLog:
    entry = AuditLog(
        org_id=org_id,
        actor_id=actor_id,
        action=action[:80],
        target_type=target_type,
        target_id=None if target_id is None else str(target_id)[:64],
        detail=json.dumps(detail, sort_keys=True, default=str) if detail else None,
        ip=ip,
        created_at=now or utcnow(),
    )
    s.add(entry)
    s.flush()
    return entry


def recent(
    s: Session,
    org_id: int,
    *,
    limit: int = 50,
    offset: int = 0,
    action_prefix: str | None = None,
) -> list[AuditLog]:
    stmt = select(AuditLog).where(
        or_(AuditLog.org_id == org_id, AuditLog.org_id.is_(None))
    )
    if action_prefix:
        stmt = stmt.where(AuditLog.action.like(f"{action_prefix}%"))
    stmt = stmt.order_by(AuditLog.id.desc()).limit(limit).offset(offset)
    return list(s.scalars(stmt))
