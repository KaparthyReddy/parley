from __future__ import annotations

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ...auth import sessions
from ...db.base import utcnow
from ...db.models import AuthSession
from ...services import audit, users
from ...services.errors import ServiceError
from ..deps import Ctx, check_csrf, client_ip, get_db, require
from ..messages import NOTICES
from ..render import render

router = APIRouter()


def _page(request: Request, s, ctx: Ctx, *, status_code: int = 200, **context):
    active = (
        s.scalar(
            select(func.count())
            .select_from(AuthSession)
            .where(
                AuthSession.user_id == ctx.user.id,
                AuthSession.expires_at > utcnow(),
            )
        )
        or 0
    )
    return render(
        request,
        "account.html",
        ctx=ctx,
        status_code=status_code,
        active_sessions=active,
        **context,
    )


@router.get("/account")
def account(request: Request, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s)
        return _page(request, s, ctx, notice=NOTICES.get(ok or ""))


@router.post("/account/password")
def change_password(
    request: Request,
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
    csrf: str = Form(""),
):
    with get_db(request).session() as s:
        ctx = require(request, s)
        check_csrf(ctx, csrf)
        if new_password != confirm_password:
            return _page(
                request,
                s,
                ctx,
                status_code=400,
                error="The new passwords do not match.",
            )
        try:
            users.change_password(
                s,
                ctx.user,
                current=current_password,
                new=new_password,
                keep_session_id=ctx.auth.id,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _page(request, s, ctx, status_code=400, error=exc.message)
        return RedirectResponse("/account?ok=password", status_code=303)


@router.post("/account/signout-others")
def signout_others(request: Request, csrf: str = Form("")):
    with get_db(request).session() as s:
        ctx = require(request, s)
        check_csrf(ctx, csrf)
        count = sessions.revoke_all(s, ctx.user.id, except_id=ctx.auth.id)
        audit.record(
            s,
            org_id=ctx.user.org_id,
            actor_id=ctx.user.id,
            action="sessions.revoked",
            target_type="user",
            target_id=ctx.user.id,
            detail={"count": count},
            ip=client_ip(request),
        )
        return RedirectResponse("/account?ok=others", status_code=303)
