from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth import passwords, ratelimit, sessions
from ..db.base import utcnow
from ..db.models import ROLES, USER_STATUSES, Org, User
from . import audit
from .errors import Conflict, Forbidden, NotFound, ValidationError

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass
class AuthResult:
    ok: bool
    user: User | None = None
    reason: str | None = None


def normalize_email(email: str) -> str:
    value = (email or "").strip().lower()
    if len(value) > 320 or not EMAIL_RE.match(value):
        raise ValidationError("Enter a valid email address.")
    return value


def clean_name(name: str) -> str:
    value = " ".join((name or "").split())
    if not value or len(value) > 200:
        raise ValidationError("Enter a name (up to 200 characters).")
    return value


def check_password(password: str, email: str = "") -> None:
    try:
        passwords.validate_password(password or "", email=email)
    except passwords.WeakPassword as exc:
        raise ValidationError(str(exc)) from exc


def _slug(name: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return value[:80] or "org"


def ensure_org(s: Session, name: str = "Parley") -> Org:
    org = s.scalar(select(Org).order_by(Org.id).limit(1))
    if org is None:
        label = (name or "").strip() or "Parley"
        org = Org(name=label, slug=_slug(label))
        s.add(org)
        s.flush()
    return org


def get_user(s: Session, user_id: int) -> User | None:
    return s.get(User, user_id)


def get_by_email(s: Session, email: str) -> User | None:
    return s.scalar(select(User).where(User.email == (email or "").strip().lower()))


def create_user(
    s: Session,
    *,
    org_id: int,
    email: str,
    name: str,
    role: str,
    password: str,
    actor_id: int | None = None,
    ip: str | None = None,
) -> User:
    if role not in ROLES:
        raise ValidationError("Choose a valid role.")
    email = normalize_email(email)
    name = clean_name(name)
    check_password(password, email)
    if s.scalar(select(User.id).where(User.email == email)) is not None:
        raise Conflict("A user with this email already exists.")
    user = User(
        org_id=org_id,
        email=email,
        name=name,
        role=role,
        status="active",
        password_hash=passwords.hash_password(password),
        password_changed_at=utcnow(),
    )
    s.add(user)
    s.flush()
    audit.record(
        s,
        org_id=org_id,
        actor_id=actor_id,
        action="user.created",
        target_type="user",
        target_id=user.id,
        detail={"role": role},
        ip=ip,
    )
    return user


def authenticate(
    s: Session,
    email: str,
    password: str,
    *,
    ip: str | None = None,
    now: datetime | None = None,
) -> AuthResult:
    now = now or utcnow()
    key = (email or "").strip().lower()[:320]
    if ratelimit.is_limited(s, key, ip, now=now):
        audit.record(
            s,
            org_id=None,
            actor_id=None,
            action="login.limited",
            detail={"email": key},
            ip=ip,
            now=now,
        )
        return AuthResult(False, reason="limited")
    user = s.scalar(select(User).where(User.email == key))
    stored = user.password_hash if user else passwords.dummy_hash()
    verified = passwords.verify_password(password or "", stored)
    if user is None or not verified:
        ratelimit.record(s, key, ip, False, now=now)
        audit.record(
            s,
            org_id=user.org_id if user else None,
            actor_id=None,
            action="login.failed",
            detail={"email": key},
            ip=ip,
            now=now,
        )
        return AuthResult(False, reason="invalid")
    if user.status != "active":
        audit.record(
            s,
            org_id=user.org_id,
            actor_id=user.id,
            action="login.blocked",
            ip=ip,
            now=now,
        )
        return AuthResult(False, reason="disabled")
    if passwords.needs_rehash(user.password_hash):
        user.password_hash = passwords.hash_password(password)
    user.last_login_at = now
    ratelimit.record(s, key, ip, True, now=now)
    audit.record(
        s,
        org_id=user.org_id,
        actor_id=user.id,
        action="login.succeeded",
        ip=ip,
        now=now,
    )
    return AuthResult(True, user=user)


def change_password(
    s: Session,
    user: User,
    *,
    current: str,
    new: str,
    keep_session_id: int | None = None,
    ip: str | None = None,
) -> None:
    if not passwords.verify_password(current or "", user.password_hash):
        raise ValidationError("Your current password is incorrect.")
    if new == current:
        raise ValidationError("Choose a different password.")
    check_password(new, user.email)
    user.password_hash = passwords.hash_password(new)
    user.password_changed_at = utcnow()
    sessions.revoke_all(s, user.id, except_id=keep_session_id)
    s.flush()
    audit.record(
        s,
        org_id=user.org_id,
        actor_id=user.id,
        action="password.changed",
        target_type="user",
        target_id=user.id,
        ip=ip,
    )


def set_status(
    s: Session,
    *,
    actor: User,
    user_id: int,
    status: str,
    ip: str | None = None,
) -> User:
    if actor.role != "admin":
        raise Forbidden("Only administrators can do that.")
    if status not in USER_STATUSES:
        raise ValidationError("Choose a valid status.")
    target = s.get(User, user_id)
    if target is None or target.org_id != actor.org_id:
        raise NotFound("User not found.")
    if target.id == actor.id:
        raise Forbidden("You cannot change your own status.")
    if target.status == status:
        return target
    target.status = status
    if status == "disabled":
        sessions.revoke_all(s, target.id)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action=f"user.{status}",
        target_type="user",
        target_id=target.id,
        ip=ip,
    )
    return target


def list_users(
    s: Session,
    org_id: int,
    *,
    role: str | None = None,
    search: str | None = None,
) -> list[User]:
    stmt = select(User).where(User.org_id == org_id)
    if role:
        stmt = stmt.where(User.role == role)
    if search:
        pattern = f"%{search.strip()}%"
        stmt = stmt.where(User.email.ilike(pattern) | User.name.ilike(pattern))
    return list(s.scalars(stmt.order_by(User.name, User.id)))


def role_counts(s: Session, org_id: int) -> dict[str, int]:
    counts = {role: 0 for role in ROLES}
    rows = s.execute(
        select(User.role, func.count())
        .where(User.org_id == org_id)
        .group_by(User.role)
    )
    for role, total in rows:
        counts[role] = total
    return counts
