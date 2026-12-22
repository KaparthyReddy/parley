from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from dataclasses import dataclass
from urllib.parse import urlparse

import anyio
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, RedirectResponse

from ...auth import sessions
from ...config import ROOT
from ...db.base import utcnow
from ...dialogue.script import InterviewScript
from ...services import attempts, interviews, scripts
from ...services.errors import NotFound, ServiceError
from ...session import InterviewSession
from ..deps import SESSION_COOKIE, RoleDenied, get_db, require

logger = logging.getLogger(__name__)

router = APIRouter()

WEB_DIR = ROOT / "web"
REPORT_DIR = ROOT / "reports"
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "50"))
ROOM_ROLES = ("interviewee", "admin")
PREVIEW_COOKIE = "parley_preview"
PREVIEW_MAX_AGE = 2 * 3600
CLOSE_TIMEOUT = 10.0


@dataclass
class Plan:
    script: InterviewScript
    retries: int | None = None
    attempt_id: int | None = None
    review: bool | None = None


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


def _attempt_plan(app, s, *, user_id: int, org_id: int, attempt_id: int, live) -> Plan:
    attempt, _slot, interview, _drive = attempts.validate(
        s, user_id=user_id, attempt_id=attempt_id, now=utcnow(), live=live
    )
    script, loaded = scripts.load_script(s, org_id, interview.id)
    return Plan(script, loaded.retries_max, attempt.id, loaded.retries_max > 0)


async def _run_db(app, fn):
    def run():
        with app.state.db.session() as s:
            return fn(s)

    return await run_in_threadpool(run)


@router.get("/room")
def room(
    request: Request,
    interview: int | None = Query(None),
    attempt: int | None = Query(None),
):
    settings = request.app.state.settings
    with get_db(request).session() as s:
        ctx = require(request, s, *ROOM_ROLES)
        if attempt is not None:
            if ctx.user.role != "interviewee":
                raise RoleDenied()
            try:
                attempts.validate(s, user_id=ctx.user.id, attempt_id=attempt, now=utcnow())
            except ServiceError:
                return RedirectResponse("/interviews", status_code=303)
        elif interview is not None:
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
    if interview is not None and attempt is None:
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
def interview_info(request: Request, attempt: int | None = Query(None)) -> dict:
    with get_db(request).session() as s:
        ctx = require(request, s)
        if attempt is not None:
            if ctx.user.role != "interviewee":
                raise RoleDenied()
            try:
                plan = _attempt_plan(
                    request.app,
                    s,
                    user_id=ctx.user.id,
                    org_id=ctx.user.org_id,
                    attempt_id=attempt,
                    live=frozenset(),
                )
            except (ServiceError, ValueError):
                raise HTTPException(status_code=404)
            script = plan.script
        else:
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


async def _identify(ws: WebSocket) -> tuple[str, int, int] | None:
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host", ""):
        return None
    raw = ws.cookies.get(SESSION_COOKIE)
    app = ws.app

    def check() -> tuple[str, int, int] | None:
        with app.state.db.session() as s:
            found = sessions.resolve(s, raw, days=app.state.settings.session_days)
            if found is None or found[1].role not in ROOM_ROLES:
                return None
            user = found[1]
            return user.role, user.org_id, user.id

    return await run_in_threadpool(check)


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    app = ws.app
    identity = await _identify(ws)
    if identity is None:
        await ws.close(code=1008)
        return
    role, org_id, user_id = identity
    preview = ws.cookies.get(PREVIEW_COOKIE)
    attempt_param = ws.query_params.get("attempt")

    def resolve() -> Plan | None:
        with app.state.db.session() as s:
            if attempt_param is not None:
                if role != "interviewee" or not attempt_param.isdigit():
                    return None
                try:
                    return _attempt_plan(
                        app,
                        s,
                        user_id=user_id,
                        org_id=org_id,
                        attempt_id=int(attempt_param),
                        live=frozenset(app.state.live_attempts),
                    )
                except (ServiceError, ValueError):
                    return None
            script, retries = _resolve_script(app, s, role, org_id, preview)
            return Plan(script, retries)

    plan = await run_in_threadpool(resolve)
    if plan is None:
        await ws.close(code=1008)
        return
    await ws.accept()
    if app.state.active >= MAX_SESSIONS:
        await ws.send_json({"type": "error", "message": "server busy"})
        await ws.close(code=1013)
        return
    app.state.active += 1
    if plan.attempt_id is not None:
        app.state.live_attempts.add(plan.attempt_id)
    llm, stt, tts = app.state.providers
    options = dict(app.state.session_options)
    if plan.retries is not None:
        options["max_retries"] = plan.retries
    extra = {}
    if plan.review is not None:
        extra["review"] = plan.review
    session = InterviewSession(
        plan.script,
        llm,
        stt,
        tts,
        ws.send_json,
        ws.send_bytes,
        report_dir=REPORT_DIR,
        **extra,
        **options,
    )
    begun = False
    stop_requested = False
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
                if plan.attempt_id is not None:
                    if not begun:
                        begun = True
                        await _run_db(
                            app, lambda s: attempts.begin(s, plan.attempt_id)
                        )
                    await session.start(playback_ack=bool(payload.get("playback_ack")))
                else:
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
                stop_requested = True
                break
    except WebSocketDisconnect:
        pass
    finally:
        with anyio.CancelScope(shield=True):
            try:
                await asyncio.wait_for(session.close(), timeout=CLOSE_TIMEOUT)
            except Exception:
                logger.exception("closing the interview session failed")
            if plan.attempt_id is not None:
                app.state.live_attempts.discard(plan.attempt_id)
                if begun:
                    state = session.planner.state
                    reason = attempts.end_reason(
                        terminated=state.terminated,
                        finished=state.finished,
                        time_up=state.time_up,
                        stop_requested=stop_requested,
                    )
                    try:
                        await _run_db(
                            app, lambda s: attempts.finish(s, plan.attempt_id, reason)
                        )
                    except Exception:
                        logger.exception(
                            "could not record the end of attempt %s", plan.attempt_id
                        )
            app.state.active -= 1
            with contextlib.suppress(Exception):
                await ws.close()
