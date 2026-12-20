from __future__ import annotations

import contextlib
import json
import os
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse

from ...auth import sessions
from ...config import ROOT
from ...services import interviews, scripts
from ...services.errors import NotFound
from ...session import InterviewSession
from ..deps import SESSION_COOKIE, RoleDenied, get_db, require

router = APIRouter()

WEB_DIR = ROOT / "web"
REPORT_DIR = ROOT / "reports"
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "50"))
ROOM_ROLES = ("interviewee", "admin")
PREVIEW_COOKIE = "parley_preview"
PREVIEW_MAX_AGE = 2 * 3600


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _preview_id(role: str, value: str | None) -> int | None:
    if role != "admin" or not value:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _resolve_script(app, s, role: str, org_id: int, cookie_value: str | None):
    preview = _preview_id(role, cookie_value)
    if preview is None:
        return app.state.script, None
    try:
        script, interview = scripts.load_script(s, org_id, preview)
    except (NotFound, ValueError):
        return app.state.script, None
    return script, interview.retries_max


@router.get("/room")
def room(request: Request, interview: int | None = Query(None)):
    settings = request.app.state.settings
    with get_db(request).session() as s:
        ctx = require(request, s, *ROOM_ROLES)
        if interview is not None:
            if ctx.user.role != "admin":
                raise RoleDenied()
            try:
                found = interviews.get_interview(s, ctx.user.org_id, interview)
            except NotFound:
                raise HTTPException(status_code=404)
            if not interviews.list_questions(s, found.id):
                raise HTTPException(status_code=409)
    page = WEB_DIR / "index.html"
    if not page.exists():
        raise HTTPException(status_code=404)
    response = FileResponse(
        page, media_type="text/html", headers={"Cache-Control": "no-store"}
    )
    if interview is not None:
        response.set_cookie(
            PREVIEW_COOKIE,
            str(interview),
            max_age=PREVIEW_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=settings.cookie_secure or settings.is_production,
            path="/",
        )
    else:
        response.delete_cookie(PREVIEW_COOKIE, path="/")
    return response


@router.get("/api/interview")
def interview_info(request: Request) -> dict:
    with get_db(request).session() as s:
        ctx = require(request, s)
        script, _retries = _resolve_script(
            request.app,
            s,
            ctx.user.role,
            ctx.user.org_id,
            request.cookies.get(PREVIEW_COOKIE),
        )
    return {
        "title": script.title,
        "company": script.company,
        "role": script.role,
        "interviewer": script.interviewer_name,
        "time_budget_seconds": script.time_budget_seconds,
        "questions": len(script.questions),
    }


async def _identify(ws: WebSocket) -> tuple[str, int] | None:
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host", ""):
        return None
    raw = ws.cookies.get(SESSION_COOKIE)
    app = ws.app

    def check() -> tuple[str, int] | None:
        with app.state.db.session() as s:
            found = sessions.resolve(s, raw, days=app.state.settings.session_days)
            if found is None or found[1].role not in ROOM_ROLES:
                return None
            return found[1].role, found[1].org_id

    return await run_in_threadpool(check)


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    app = ws.app
    identity = await _identify(ws)
    if identity is None:
        await ws.close(code=1008)
        return
    role, org_id = identity
    preview = ws.cookies.get(PREVIEW_COOKIE)

    def resolve():
        with app.state.db.session() as s:
            return _resolve_script(app, s, role, org_id, preview)

    script, retries = await run_in_threadpool(resolve)
    await ws.accept()
    if app.state.active >= MAX_SESSIONS:
        await ws.send_json({"type": "error", "message": "server busy"})
        await ws.close(code=1013)
        return
    app.state.active += 1
    llm, stt, tts = app.state.providers
    options = dict(app.state.session_options)
    if retries is not None:
        options["max_retries"] = retries
    session = InterviewSession(
        script,
        llm,
        stt,
        tts,
        ws.send_json,
        ws.send_bytes,
        report_dir=REPORT_DIR,
        **options,
    )
    try:
        while True:
            message = await ws.receive()
            if message["type"] == "websocket.disconnect":
                break
            data = message.get("bytes")
            if data is not None:
                await session.on_audio(data)
                continue
            text = message.get("text")
            if not text:
                continue
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            kind = payload.get("type")
            if kind == "start":
                review = payload.get("review")
                await session.start(
                    playback_ack=bool(payload.get("playback_ack")),
                    review=review if isinstance(review, bool) else None,
                )
            elif kind == "playback_idle":
                count = payload.get("count")
                if isinstance(count, int) and not isinstance(count, bool):
                    await session.on_playback_idle(count)
            elif kind == "confirm":
                await session.on_confirm()
            elif kind == "retry":
                await session.on_retry()
            elif kind == "choose":
                await session.on_choose(payload.get("option"))
            elif kind == "interrupt":
                await session.on_interrupt(_number(payload.get("progress")))
            elif kind == "interrupt_cancel":
                await session.on_interrupt_cancel()
            elif kind == "stop":
                break
    except WebSocketDisconnect:
        pass
    finally:
        await session.close()
        app.state.active -= 1
        with contextlib.suppress(Exception):
            await ws.close()
