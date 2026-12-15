from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth.tokens import hash_token, new_token
from ..db.base import utcnow
from ..db.models import ROLES, Invite, User
from . import audit, users
from .errors import Conflict, Forbidden, NotFound, ValidationError

NOT_VALID = "This invitation link is invalid or has expired."


def _require_admin(actor: User, org_id: int) -> None:
    if actor.role != "admin" or actor.org_id != org_id:
        raise Forbidden("Only administrators can manage invitations.")


def _is_pending(invite: Invite, now: datetime) -> bool:
    return (
        invite.accepted_at is None
        and invite.revoked_at is None
        and invite.expires_at > now
    )


def invite_url(base_url: str, raw_token: str) -> str:
    return f"{base_url.rstrip('/')}/invite/{raw_token}"


def create_invite(
    s: Session,
    *,
    org_id: int,
    actor: User,
    email: str,
    name: str,
    role: str,
    days: int = 7,
    ip: str | None = None,
    now: datetime | None = None,
) -> tuple[Invite, str]:
    _require_admin(actor, org_id)
    if role not in ROLES:
        raise ValidationError("Choose a valid role.")
    email = users.normalize_email(email)
    name = users.clean_name(name)
    if users.get_by_email(s, email) is not None:
        raise Conflict("A user with this email already exists.")
    now = now or utcnow()
    older = s.scalars(
        select(Invite).where(
            Invite.org_id == org_id,
            Invite.email == email,
            Invite.accepted_at.is_(None),
            Invite.revoked_at.is_(None),
        )
    )
    for previous in older:
        previous.revoked_at = now
    raw = new_token()
    invite = Invite(
        org_id=org_id,
        email=email,
        name=name,
        role=role,
        token_hash=hash_token(raw),
        created_by=actor.id,
        created_at=now,
        expires_at=now + timedelta(days=days),
    )
    s.add(invite)
    s.flush()
    audit.record(
        s,
        org_id=org_id,
        actor_id=actor.id,
        action="invite.created",
        target_type="invite",
        target_id=invite.id,
        detail={"email": email, "role": role},
        ip=ip,
        now=now,
    )
    return invite, raw


def find_valid(
    s: Session, raw: str | None, *, now: datetime | None = None
) -> Invite | None:
    if not raw:
        return None
    now = now or utcnow()
    invite = s.scalar(select(Invite).where(Invite.token_hash == hash_token(raw)))
    if invite is None or not _is_pending(invite, now):
        return None
    return invite


def accept(
    s: Session,
    raw: str,
    *,
    password: str,
    name: str | None = None,
    ip: str | None = None,
    now: datetime | None = None,
) -> User:
    now = now or utcnow()
    invite = find_valid(s, raw, now=now)
    if invite is None:
        raise NotFound(NOT_VALID)
    user = users.create_user(
        s,
        org_id=invite.org_id,
        email=invite.email,
        name=name or invite.name,
        role=invite.role,
        password=password,
        ip=ip,
    )
    invite.accepted_at = now
    s.flush()
    audit.record(
        s,
        org_id=invite.org_id,
        actor_id=user.id,
        action="invite.accepted",
        target_type="invite",
        target_id=invite.id,
        ip=ip,
        now=now,
    )
    return user


def _get_pending(
    s: Session, *, org_id: int, invite_id: int, now: datetime
) -> Invite:
    invite = s.get(Invite, invite_id)
    if invite is None or invite.org_id != org_id:
        raise NotFound("Invitation not found.")
    if invite.accepted_at is not None or invite.revoked_at is not None:
        raise NotFound("Invitation not found.")
    return invite


def revoke(
    s: Session,
    *,
    actor: User,
    invite_id: int,
    ip: str | None = None,
    now: datetime | None = None,
) -> Invite:
    _require_admin(actor, actor.org_id)
    now = now or utcnow()
    invite = _get_pending(s, org_id=actor.org_id, invite_id=invite_id, now=now)
    invite.revoked_at = now
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="invite.revoked",
        target_type="invite",
        target_id=invite.id,
        ip=ip,
        now=now,
    )
    return invite


def regenerate(
    s: Session,
    *,
    actor: User,
    invite_id: int,
    days: int = 7,
    ip: str | None = None,
    now: datetime | None = None,
) -> tuple[Invite, str]:
    _require_admin(actor, actor.org_id)
    now = now or utcnow()
    invite = _get_pending(s, org_id=actor.org_id, invite_id=invite_id, now=now)
    raw = new_token()
    invite.token_hash = hash_token(raw)
    invite.expires_at = now + timedelta(days=days)
    s.flush()
    audit.record(
        s,
        org_id=actor.org_id,
        actor_id=actor.id,
        action="invite.regenerated",
        target_type="invite",
        target_id=invite.id,
        ip=ip,
        now=now,
    )
    return invite, raw


def list_invites(
    s: Session,
    org_id: int,
    *,
    pending_only: bool = True,
    now: datetime | None = None,
) -> list[Invite]:
    now = now or utcnow()
    stmt = select(Invite).where(Invite.org_id == org_id)
    if pending_only:
        stmt = stmt.where(
            Invite.accepted_at.is_(None),
            Invite.revoked_at.is_(None),
            Invite.expires_at > now,
        )
    return list(s.scalars(stmt.order_by(Invite.id.desc())))
