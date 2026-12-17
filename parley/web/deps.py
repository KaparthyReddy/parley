from __future__ import annotations

from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..auth import csrf as csrf_lib
from ..auth import sessions
from ..auth.csrf import new_csrf_token
from ..config import Settings
from ..db import Database
from ..db.models import AuthSession, User

SESSION_COOKIE = "parley_session"
PRE_CSRF_COOKIE = "parley_csrf"
PRE_CSRF_MAX_AGE = 8 * 3600

HOME = {"admin": "/admin", "evaluator": "/evaluator", "interviewee": "/home"}


class AuthRequired(Exception):
    pass


class RoleDenied(Exception):
    pass


class CsrfFailed(Exception):
    pass


@dataclass
class Ctx:
    user: User
    auth: AuthSession

    @property
    def csrf(self) -> str:
        return self.auth.csrf_token


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _secure(settings: Settings) -> bool:
    return settings.cookie_secure or settings.is_production


def load_ctx(request: Request, s: Session) -> Ctx | None:
    found = sessions.resolve(
        s,
        request.cookies.get(SESSION_COOKIE),
        days=get_settings(request).session_days,
    )
    if found is None:
        return None
    row, user = found
    return Ctx(user=user, auth=row)


def require(request: Request, s: Session, *roles: str) -> Ctx:
    ctx = load_ctx(request, s)
    if ctx is None:
        raise AuthRequired()
    if roles and ctx.user.role not in roles:
        raise RoleDenied()
    return ctx


def check_csrf(ctx: Ctx, supplied: str | None) -> None:
    if not csrf_lib.valid(ctx.csrf, supplied):
        raise CsrfFailed()


def ensure_pre_csrf(request: Request) -> tuple[str, bool]:
    existing = request.cookies.get(PRE_CSRF_COOKIE)
    if existing and len(existing) >= 20:
        return existing, False
    return new_csrf_token(), True


def check_pre_csrf(request: Request, supplied: str | None) -> None:
    if not csrf_lib.valid(request.cookies.get(PRE_CSRF_COOKIE), supplied):
        raise CsrfFailed()


def set_pre_csrf_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        PRE_CSRF_COOKIE,
        token,
        max_age=PRE_CSRF_MAX_AGE,
        httponly=True,
        samesite="lax",
        secure=_secure(settings),
        path="/",
    )


def set_session_cookie(response: Response, raw: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        raw,
        max_age=sessions.MAX_SESSION_DAYS * 86400,
        httponly=True,
        samesite="lax",
        secure=_secure(settings),
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")


def safe_next(value: str | None) -> str | None:
    if not value:
        return None
    if not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value or "\n" in value or "\r" in value:
        return None
    return value
