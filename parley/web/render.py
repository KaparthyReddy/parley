from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .deps import Ctx
from .nav import build_nav

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"

env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(["html"]),
    trim_blocks=True,
    lstrip_blocks=True,
)


def _dt(value: datetime | None, empty: str = "-") -> str:
    if value is None:
        return empty
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


env.filters["dt"] = _dt


def render(
    request: Request,
    template: str,
    *,
    ctx: Ctx | None = None,
    status_code: int = 200,
    **context,
) -> HTMLResponse:
    base = {
        "user": ctx.user if ctx else None,
        "csrf": ctx.csrf if ctx else "",
        "nav": build_nav(ctx.user.role, request.url.path) if ctx else [],
        "path": request.url.path,
    }
    base.update(context)
    html = env.get_template(template).render(**base)
    return HTMLResponse(
        html, status_code=status_code, headers={"Cache-Control": "no-store"}
    )
