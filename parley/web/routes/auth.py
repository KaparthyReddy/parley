from __future__ import annotations

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import RedirectResponse

from ...auth import sessions
from ...services import audit, invites, users
from ...services.errors import NotFound, ServiceError
from ..deps import (
    HOME,
    PRE_CSRF_COOKIE,
    SESSION_COOKIE,
    check_csrf,
    check_pre_csrf,
    clear_session_cookie,
    client_ip,
    ensure_pre_csrf,
    get_db,
    get_settings,
    load_ctx,
    require,
    safe_next,
    set_pre_csrf_cookie,
    set_session_cookie,
)
from ..messages import NOTICES
from ..render import render

router = APIRouter()

LOGIN_ERRORS = {
    "invalid": ("Invalid email or password.", 401),
    "limited": ("Too many attempts. Please wait a few minutes and try again.", 429),
    "disabled": ("This account has been disabled. Contact your administrator.", 403),
}


@router.get("/")
def index(request: Request):
    with get_db(request).session() as s:
        ctx = load_ctx(request, s)
        target = HOME[ctx.user.role] if ctx else "/login"
    return RedirectResponse(target, status_code=303)


@router.get("/login")
def login_form(
    request: Request,
    next_url: str | None = Query(None, alias="next"),
    ok: str | None = Query(None),
):
    with get_db(request).session() as s:
        ctx = load_ctx(request, s)
        if ctx:
            return RedirectResponse(HOME[ctx.user.role], status_code=303)
    token, is_new = ensure_pre_csrf(request)
    response = render(
        request,
        "login.html",
        csrf=token,
        next_url=safe_next(next_url),
        notice=NOTICES.get(ok or ""),
    )
    if is_new:
        set_pre_csrf_cookie(response, token, get_settings(request))
    return response


@router.post("/login")
def login(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    csrf: str = Form(""),
    next_url: str = Form("", alias="next"),
):
    check_pre_csrf(request, csrf)
    settings = get_settings(request)
    ip = client_ip(request)
    target = safe_next(next_url)
    failure = None
    raw = None
    destination = "/"
    with get_db(request).session() as s:
        result = users.authenticate(s, email, password, ip=ip)
        if result.ok:
            sessions.revoke(s, request.cookies.get(SESSION_COOKIE))
            _row, raw = sessions.create_session(
                s,
                result.user,
                days=settings.session_days,
                ip=ip,
                user_agent=request.headers.get("user-agent"),
            )
            destination = target or HOME[result.user.role]
        else:
            failure = LOGIN_ERRORS.get(result.reason or "", LOGIN_ERRORS["invalid"])
    if failure is None and raw is not None:
        response = RedirectResponse(destination, status_code=303)
        set_session_cookie(response, raw, settings)
        return response
    return render(
        request,
        "login.html",
        status_code=failure[1],
        csrf=request.cookies.get(PRE_CSRF_COOKIE, ""),
        error=failure[0],
        email=email,
        next_url=target,
    )


@router.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    with get_db(request).session() as s:
        ctx = require(request, s)
        check_csrf(ctx, csrf)
        sessions.revoke(s, request.cookies.get(SESSION_COOKIE))
        audit.record(
            s,
            org_id=ctx.user.org_id,
            actor_id=ctx.user.id,
            action="logout",
            ip=client_ip(request),
        )
    response = RedirectResponse("/login?ok=signedout", status_code=303)
    clear_session_cookie(response)
    return response


def _details(invite) -> dict | None:
    if invite is None:
        return None
    return {
        "invite_email": invite.email,
        "invite_name": invite.name,
        "invite_role": invite.role,
    }


@router.get("/invite/{token}")
def invite_form(request: Request, token: str):
    with get_db(request).session() as s:
        details = _details(invites.find_valid(s, token))
    csrf_token, is_new = ensure_pre_csrf(request)
    if details is None:
        response = render(
            request, "invite.html", status_code=404, valid=False, csrf=csrf_token
        )
    else:
        response = render(
            request, "invite.html", valid=True, csrf=csrf_token, **details
        )
    if is_new:
        set_pre_csrf_cookie(response, csrf_token, get_settings(request))
    return response


@router.post("/invite/{token}")
def invite_accept(
    request: Request,
    token: str,
    name: str = Form(""),
    password: str = Form(""),
    confirm: str = Form(""),
    csrf: str = Form(""),
):
    check_pre_csrf(request, csrf)
    settings = get_settings(request)
    ip = client_ip(request)
    error = None
    raw = None
    role = None
    with get_db(request).session() as s:
        invite = invites.find_valid(s, token)
        if invite is None:
            details = None
        elif password != confirm:
            error = "The passwords do not match."
            details = _details(invite)
        else:
            try:
                user = invites.accept(
                    s, token, password=password, name=name or None, ip=ip
                )
            except NotFound:
                s.rollback()
                details = None
            except ServiceError as exc:
                s.rollback()
                error = exc.message
                details = _details(invites.find_valid(s, token))
            else:
                _row, raw = sessions.create_session(
                    s,
                    user,
                    days=settings.session_days,
                    ip=ip,
                    user_agent=request.headers.get("user-agent"),
                )
                role = user.role
                details = None
    if raw is not None and role is not None:
        response = RedirectResponse(HOME[role], status_code=303)
        set_session_cookie(response, raw, settings)
        return response
    csrf_token = request.cookies.get(PRE_CSRF_COOKIE, "")
    if details is None:
        return render(
            request, "invite.html", status_code=404, valid=False, csrf=csrf_token
        )
    if name.strip():
        details = {**details, "invite_name": name.strip()}
    return render(
        request,
        "invite.html",
        status_code=400,
        valid=True,
        csrf=csrf_token,
        error=error,
        **details,
    )
