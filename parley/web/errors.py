from __future__ import annotations

import http
import re
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import Settings
from .deps import AuthRequired, CsrfFailed, RoleDenied
from .render import render

HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]+$")


def _is_api(request: Request) -> bool:
    return request.url.path.startswith("/api/")


def _page(request: Request, status: int, title: str, message: str):
    return render(
        request,
        "error.html",
        status_code=status,
        code=status,
        title=title,
        message=message,
    )


def _csp(host: str) -> str:
    connect = "'self'"
    if HOST_RE.match(host or ""):
        connect += f" ws://{host} wss://{host}"
    return (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; media-src 'self' blob:; "
        f"connect-src {connect}; object-src 'none'; base-uri 'self'; "
        "form-action 'self'; frame-ancestors 'none'"
    )


def install_security_headers(app: FastAPI, settings: Settings) -> None:
    hsts = settings.cookie_secure or settings.is_production

    @app.middleware("http")
    async def add_headers(request: Request, call_next):
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("Content-Security-Policy", _csp(request.headers.get("host", "")))
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "same-origin")
        headers.setdefault(
            "Permissions-Policy", "camera=(), geolocation=(), microphone=(self)"
        )
        if hsts:
            headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(AuthRequired)
    async def on_auth_required(request: Request, exc: AuthRequired):
        if _is_api(request):
            return JSONResponse({"detail": "Not authenticated."}, status_code=401)
        if request.method == "GET":
            target = request.url.path
            if request.url.query:
                target += "?" + request.url.query
            return RedirectResponse(
                f"/login?next={quote(target, safe='')}", status_code=303
            )
        return RedirectResponse("/login", status_code=303)

    @app.exception_handler(RoleDenied)
    async def on_role_denied(request: Request, exc: RoleDenied):
        return _page(
            request,
            403,
            "No access",
            "Your account does not have access to this page.",
        )

    @app.exception_handler(CsrfFailed)
    async def on_csrf_failed(request: Request, exc: CsrfFailed):
        return _page(
            request,
            403,
            "Form expired",
            "This form is no longer valid. Go back, reload the page and try again.",
        )

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(request: Request, exc: StarletteHTTPException):
        if _is_api(request):
            return JSONResponse(
                {"detail": exc.detail},
                status_code=exc.status_code,
                headers=getattr(exc, "headers", None),
            )
        try:
            phrase = http.HTTPStatus(exc.status_code).phrase
        except ValueError:
            phrase = "Error"
        if exc.status_code == 404:
            return _page(
                request, 404, "Page not found", "The page you asked for does not exist."
            )
        return _page(request, exc.status_code, phrase, "Something went wrong with this request.")

    @app.exception_handler(RequestValidationError)
    async def on_validation_error(request: Request, exc: RequestValidationError):
        if _is_api(request):
            return JSONResponse({"detail": "Invalid request."}, status_code=422)
        return _page(
            request, 400, "Invalid request", "Some of the information sent was not valid."
        )
