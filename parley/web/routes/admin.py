from __future__ import annotations

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ...db.models import ROLES, User
from ...services import audit, invites, users
from ...services.errors import ServiceError
from ..deps import check_csrf, client_ip, get_db, get_settings, require
from ..messages import NOTICES
from ..render import render

router = APIRouter(prefix="/admin")

PAGE_SIZE = 50
AUDIT_FILTERS = ("login", "logout", "user", "invite", "password")


def _int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _with_actors(s, entries) -> list[dict]:
    ids = {entry.actor_id for entry in entries if entry.actor_id}
    names: dict[int, str] = {}
    if ids:
        for person in s.scalars(select(User).where(User.id.in_(ids))):
            names[person.id] = person.name
    return [{"entry": entry, "actor": names.get(entry.actor_id)} for entry in entries]


def _people_page(
    request: Request,
    s,
    ctx,
    *,
    q: str = "",
    role: str = "",
    status_code: int = 200,
    notice: str | None = None,
    error: str | None = None,
    new_link: str | None = None,
):
    org_id = ctx.user.org_id
    role = role if role in ROLES else ""
    return render(
        request,
        "admin/people.html",
        ctx=ctx,
        status_code=status_code,
        people=users.list_users(s, org_id, role=role or None, search=q or None),
        pending=invites.list_invites(s, org_id),
        counts=users.role_counts(s, org_id),
        roles=ROLES,
        q=q,
        role_filter=role,
        notice=notice,
        error=error,
        new_link=new_link,
        default_days=get_settings(request).invite_days,
    )


@router.get("")
def dashboard(request: Request):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        org_id = ctx.user.org_id
        return render(
            request,
            "admin/dashboard.html",
            ctx=ctx,
            counts=users.role_counts(s, org_id),
            pending=len(invites.list_invites(s, org_id)),
            recent=_with_actors(s, audit.recent(s, org_id, limit=8)),
        )


@router.get("/people")
def people(
    request: Request,
    q: str = Query(""),
    role: str = Query(""),
    ok: str | None = Query(None),
):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        return _people_page(
            request, s, ctx, q=q.strip(), role=role, notice=NOTICES.get(ok or "")
        )


@router.post("/people/invite")
def invite_create(
    request: Request,
    email: str = Form(""),
    name: str = Form(""),
    role: str = Form("interviewee"),
    days: str = Form(""),
    csrf: str = Form(""),
):
    settings = get_settings(request)
    valid_days = _int(days, settings.invite_days)
    if not 1 <= valid_days <= 30:
        valid_days = settings.invite_days
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            invite, raw = invites.create_invite(
                s,
                org_id=ctx.user.org_id,
                actor=ctx.user,
                email=email,
                name=name,
                role=role,
                days=valid_days,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _people_page(request, s, ctx, status_code=400, error=exc.message)
        return _people_page(
            request,
            s,
            ctx,
            notice=f"Invitation created for {invite.email}.",
            new_link=invites.invite_url(settings.base_url, raw),
        )


@router.post("/people/{user_id}/status")
def user_status(
    request: Request,
    user_id: int,
    status: str = Form(""),
    csrf: str = Form(""),
):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            users.set_status(
                s,
                actor=ctx.user,
                user_id=user_id,
                status=status,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _people_page(request, s, ctx, status_code=400, error=exc.message)
        outcome = "disabled" if status == "disabled" else "enabled"
        return RedirectResponse(f"/admin/people?ok={outcome}", status_code=303)


@router.post("/invites/{invite_id}/revoke")
def invite_revoke(request: Request, invite_id: int, csrf: str = Form("")):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            invites.revoke(
                s, actor=ctx.user, invite_id=invite_id, ip=client_ip(request)
            )
        except ServiceError as exc:
            s.rollback()
            return _people_page(request, s, ctx, status_code=400, error=exc.message)
        return RedirectResponse("/admin/people?ok=revoked", status_code=303)


@router.post("/invites/{invite_id}/regenerate")
def invite_regenerate(request: Request, invite_id: int, csrf: str = Form("")):
    settings = get_settings(request)
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            invite, raw = invites.regenerate(
                s,
                actor=ctx.user,
                invite_id=invite_id,
                days=settings.invite_days,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _people_page(request, s, ctx, status_code=400, error=exc.message)
        return _people_page(
            request,
            s,
            ctx,
            notice=f"New invitation link created for {invite.email}.",
            new_link=invites.invite_url(settings.base_url, raw),
        )


@router.get("/audit")
def audit_log(
    request: Request,
    page: str = Query("1"),
    prefix: str = Query(""),
):
    page_no = max(1, _int(page, 1))
    prefix = prefix if prefix in AUDIT_FILTERS else ""
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        rows = audit.recent(
            s,
            ctx.user.org_id,
            limit=PAGE_SIZE + 1,
            offset=(page_no - 1) * PAGE_SIZE,
            action_prefix=prefix or None,
        )
        has_next = len(rows) > PAGE_SIZE
        return render(
            request,
            "admin/audit.html",
            ctx=ctx,
            rows=_with_actors(s, rows[:PAGE_SIZE]),
            page_no=page_no,
            has_next=has_next,
            prefix=prefix,
            filters=AUDIT_FILTERS,
        )
