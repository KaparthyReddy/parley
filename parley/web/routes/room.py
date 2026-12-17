from __future__ import annotations

import contextlib
import json
import os
from urllib.parse import urlparse

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import HTTPException
from fastapi.responses import FileResponse

from ...auth import sessions
from ...config import ROOT
from ...session import InterviewSession
from ..deps import SESSION_COOKIE, get_db, require

router = APIRouter()

WEB_DIR = ROOT / "web"
REPORT_DIR = ROOT / "reports"
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "50"))
ROOM_ROLES = ("interviewee", "admin")


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


@router.get("/room")
def room(request: Request):
    with get_db(request).session() as s:
        require(request, s, *ROOM_ROLES)
    page = WEB_DIR / "index.html"
    if not page.exists():
        raise HTTPException(status_code=404)
    return FileResponse(
        page, media_type="text/html", headers={"Cache-Control": "no-store"}
    )


@router.get("/api/interview")
def interview(request: Request) -> dict:
    with get_db(request).session() as s:
        require(request, s)
    script = request.app.state.script
    return {
        "title": script.title,
        "company": script.company,
        "role": script.role,
        "interviewer": script.interviewer_name,
        "time_budget_seconds": script.time_budget_seconds,
        "questions": len(script.questions),
    }


async def _authorized(ws: WebSocket) -> bool:
    origin = ws.headers.get("origin")
    if origin and urlparse(origin).netloc != ws.headers.get("host", ""):
        return False
    raw = ws.cookies.get(SESSION_COOKIE)
    app = ws.app

    def check() -> bool:
        with app.state.db.session() as s:
            found = sessions.resolve(s, raw, days=app.state.settings.session_days)
            return found is not None and found[1].role in ROOM_ROLES

    return await run_in_threadpool(check)


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    app = ws.app
    if not await _authorized(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    if app.state.active >= MAX_SESSIONS:
        await ws.send_json({"type": "error", "message": "server busy"})
        await ws.close(code=1013)
        return
    app.state.active += 1
    llm, stt, tts = app.state.providers
    session = InterviewSession(
        app.state.script,
        llm,
        stt,
        tts,
        ws.send_json,
        ws.send_bytes,
        report_dir=REPORT_DIR,
        **app.state.session_options,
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
