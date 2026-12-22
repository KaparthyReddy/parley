from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ...db.base import utcnow
from ...db.models_runs import Attempt
from ...services import attempts, consents, history, interviews
from ...services.errors import NotFound, ServiceError
from ..deps import check_csrf, client_ip, get_db, require
from ..render import render

router = APIRouter()


def _precheck_page(
    request: Request,
    s,
    ctx,
    slot_id: int,
    *,
    now,
    status_code: int = 200,
    error: str | None = None,
):
    try:
        view = attempts.load(s, ctx.user, slot_id)
    except NotFound:
        raise HTTPException(status_code=404)
    info = attempts.join_info(view.slot, now)
    blocked = attempts.blocked_reason(view, now)
    return render(
        request,
        "interviewee/precheck.html",
        ctx=ctx,
        status_code=status_code,
        slot=view.slot,
        interview=view.interview,
        drive=view.drive,
        info=info,
        blocked=blocked,
        can_start=blocked is None and info.can_start,
        resume=view.open_attempt is not None,
        consent_at=consents.accepted_at(s, ctx.user.id),
        points=consents.POINTS,
        minutes=interviews.effective_duration(view.interview, view.drive),
        error=error,
    )


@router.get("/interviews")
def my_interviews(request: Request):
    now = utcnow()
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee")
        history.sweep_missed(s, now)
        rows = history.history_rows(s, ctx.user, now)
        return render(request, "interviewee/interviews.html", ctx=ctx, rows=rows)


@router.get("/practice")
def practice(request: Request):
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee")
        return render(request, "interviewee/practice.html", ctx=ctx)


@router.get("/interview/thanks")
def thanks(request: Request, attempt: int | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee", "admin")
        real = False
        if attempt is not None and ctx.user.role == "interviewee":
            found = s.get(Attempt, attempt)
            real = found is not None and found.candidate_id == ctx.user.id
        return render(request, "interviewee/thanks.html", ctx=ctx, real=real)


@router.get("/interview/{slot_id}")
def precheck(request: Request, slot_id: int):
    now = utcnow()
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee")
        history.sweep_missed(s, now)
        return _precheck_page(request, s, ctx, slot_id, now=now)


@router.post("/interview/{slot_id}/start")
def start(
    request: Request,
    slot_id: int,
    consent: str = Form(""),
    csrf: str = Form(""),
):
    now = utcnow()
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee")
        check_csrf(ctx, csrf)
        try:
            attempt = attempts.start_attempt(
                s,
                user=ctx.user,
                slot_id=slot_id,
                consent=bool(consent.strip()),
                ip=client_ip(request),
                now=now,
                live=frozenset(request.app.state.live_attempts),
            )
        except NotFound:
            raise HTTPException(status_code=404)
        except ServiceError as exc:
            return _precheck_page(
                request, s, ctx, slot_id, now=now, status_code=400, error=exc.message
            )
        return RedirectResponse(f"/room?attempt={attempt.id}", status_code=303)
