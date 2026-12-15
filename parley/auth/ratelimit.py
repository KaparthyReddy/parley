from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import LoginAttempt

WINDOW = timedelta(minutes=15)
MAX_FAILURES_PER_EMAIL = 5
MAX_FAILURES_PER_IP = 20
RETENTION = timedelta(days=1)


def _failures(s: Session, column, value, since: datetime) -> int:
    return (
        s.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                column == value,
                LoginAttempt.success.is_(False),
                LoginAttempt.created_at > since,
            )
        )
        or 0
    )


def is_limited(
    s: Session, email: str, ip: str | None, *, now: datetime | None = None
) -> bool:
    now = now or utcnow()
    since = now - WINDOW
    last_success = s.scalar(
        select(func.max(LoginAttempt.created_at)).where(
            LoginAttempt.email == email, LoginAttempt.success.is_(True)
        )
    )
    since_email = max(since, last_success) if last_success else since
    if _failures(s, LoginAttempt.email, email, since_email) >= MAX_FAILURES_PER_EMAIL:
        return True
    if ip and _failures(s, LoginAttempt.ip, ip, since) >= MAX_FAILURES_PER_IP:
        return True
    return False


def record(
    s: Session,
    email: str,
    ip: str | None,
    success: bool,
    *,
    now: datetime | None = None,
) -> None:
    now = now or utcnow()
    s.add(LoginAttempt(email=email[:320], ip=ip, success=success, created_at=now))
    s.execute(delete(LoginAttempt).where(LoginAttempt.created_at < now - RETENTION))
    s.flush()
