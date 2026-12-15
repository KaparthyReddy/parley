from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import AuthSession, User
from .csrf import new_csrf_token
from .tokens import hash_token, new_token

SESSION_DAYS = 7
MAX_SESSION_DAYS = 30
TOUCH_EVERY = timedelta(minutes=5)


def create_session(
    s: Session,
    user: User,
    *,
    days: int = SESSION_DAYS,
    ip: str | None = None,
    user_agent: str | None = None,
    now: datetime | None = None,
) -> tuple[AuthSession, str]:
    now = now or utcnow()
    raw = new_token()
    row = AuthSession(
        user_id=user.id,
        token_hash=hash_token(raw),
        csrf_token=new_csrf_token(),
        created_at=now,
        last_seen_at=now,
        expires_at=now + timedelta(days=days),
        ip=ip,
        user_agent=(user_agent or "")[:255] or None,
    )
    s.add(row)
    s.flush()
    return row, raw


def resolve(
    s: Session,
    raw: str | None,
    *,
    days: int = SESSION_DAYS,
    now: datetime | None = None,
) -> tuple[AuthSession, User] | None:
    if not raw:
        return None
    now = now or utcnow()
    row = s.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(raw)))
    if row is None:
        return None
    too_old = now - row.created_at > timedelta(days=MAX_SESSION_DAYS)
    if row.expires_at <= now or too_old:
        s.delete(row)
        s.flush()
        return None
    user = s.get(User, row.user_id)
    if user is None or user.status != "active":
        return None
    if now - row.last_seen_at >= TOUCH_EVERY:
        row.last_seen_at = now
        row.expires_at = min(
            now + timedelta(days=days),
            row.created_at + timedelta(days=MAX_SESSION_DAYS),
        )
    return row, user


def revoke(s: Session, raw: str | None) -> bool:
    if not raw:
        return False
    result = s.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(raw)))
    return bool(result.rowcount)


def revoke_all(s: Session, user_id: int, *, except_id: int | None = None) -> int:
    stmt = delete(AuthSession).where(AuthSession.user_id == user_id)
    if except_id is not None:
        stmt = stmt.where(AuthSession.id != except_id)
    return s.execute(stmt).rowcount or 0


def purge_expired(s: Session, *, now: datetime | None = None) -> int:
    now = now or utcnow()
    return s.execute(delete(AuthSession).where(AuthSession.expires_at <= now)).rowcount or 0
