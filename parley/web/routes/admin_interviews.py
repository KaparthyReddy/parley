from __future__ import annotations

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ...db.models import DIFFICULTIES
from ...services import drives, interviews, slots
from ...services.errors import NotFound, ServiceError
from ..deps import check_csrf, client_ip, get_db, get_settings, require
from ..messages import NOTICES
from ..render import render

router = APIRouter(prefix="/admin/interviews")


def settings_form(
    title: str = Form(""),
    role_title: str = Form(""),
    round_no: str = Form(""),
    scope: str = Form("session"),
    day: str = Form(""),
    duration: str = Form(""),
    question_count: str = Form(""),
    retries_max: str = Form(""),
    think_policy: str = Form("difficulty"),
    think_fixed: str = Form(""),
    interviewer_name: str = Form(""),
    persona: str = Form(""),
    intro: str = Form(""),
    outro: str = Form(""),
) -> dict:
    return {
        "title": title,
        "role_title": role_title,
        "round_no": round_no,
        "scope": scope,
        "day": day,
        "duration": duration,
        "question_count": question_count,
        "retries_max": retries_max,
        "think_policy": think_policy,
        "think_fixed": think_fixed,
        "interviewer_name": interviewer_name,
        "persona": persona,
        "intro": intro,
        "outro": outro,
    }


def question_form(
    text: str = Form(""),
    expected_answer: str = Form(""),
    rubric: str = Form(""),
    difficulty: str = Form("medium"),
    think_seconds: str = Form(""),
    est_seconds: str = Form(""),
    weight: str = Form(""),
    optional: str = Form(""),
    max_probes: str = Form(""),
) -> dict:
    return {
        "text": text,
        "expected_answer": expected_answer,
        "rubric": rubric,
        "difficulty": difficulty,
        "think_seconds": think_seconds,
        "est_seconds": est_seconds,
        "weight": weight,
        "optional": optional,
        "max_probes": max_probes,
    }


def _load(s, ctx, interview_id: int):
    try:
        interview = interviews.get_interview(s, ctx.user.org_id, interview_id)
        drive = drives.get_drive(s, ctx.user.org_id, interview.drive_id)
    except NotFound:
        raise HTTPException(status_code=404)
    return interview, drive


def _head(s, interview, drive, tab: str) -> dict:
    questions = interviews.list_questions(s, interview.id)
    return {
        "tab": tab,
        "interview": interview,
        "drive": drive,
        "n_questions": len(questions),
        "questions_list": questions,
        "locked": interview.status != "draft",
    }


def _overview(
    request: Request,
    s,
    ctx,
    interview,
    drive,
    *,
    status_code: int = 200,
    error: str | None = None,
    notice: str | None = None,
    form: dict | None = None,
):
    head = _head(s, interview, drive, "overview")
    return render(
        request,
        "admin/interview.html",
        ctx=ctx,
        status_code=status_code,
        est=interviews.estimate(interview, drive, head["questions_list"]),
        form=form or interviews.settings_form(interview),
        error=error,
        notice=notice,
        **head,
    )


def _questions_page(
    request: Request,
    s,
    ctx,
    interview,
    drive,
    *,
    status_code: int = 200,
    error: str | None = None,
    notice: str | None = None,
    new_form: dict | None = None,
):
    head = _head(s, interview, drive, "questions")
    items = [
        {"q": question, "rubric": "\n".join(interviews.rubric_of(question))}
        for question in head["questions_list"]
    ]
    return render(
        request,
        "admin/interview_questions.html",
        ctx=ctx,
        status_code=status_code,
        items=items,
        facts=interviews.list_facts(s, interview.id),
        difficulties=DIFFICULTIES,
        new_form=new_form or {},
        error=error,
        notice=notice,
        **head,
    )


def _schedule_page(
    request: Request,
    s,
    ctx,
    interview,
    drive,
    *,
    status_code: int = 200,
    error: str | None = None,
    notice: str | None = None,
    form: dict | None = None,
    selected_candidates=(),
    selected_evaluators=(),
    skipped=(),
):
    head = _head(s, interview, drive, "schedule")
    org_id = ctx.user.org_id
    return render(
        request,
        "admin/interview_schedule.html",
        ctx=ctx,
        status_code=status_code,
        rows=slots.list_slots(s, org_id, interview.id),
        candidates=slots.assignable_candidates(s, org_id),
        evaluators=slots.assignable_evaluators(s, org_id),
        form=form or {},
        selected_candidates=list(selected_candidates),
        selected_evaluators=list(selected_evaluators),
        skipped=list(skipped),
        minutes=interviews.effective_duration(interview, drive),
        error=error,
        notice=notice,
        **head,
    )


@router.get("")
def interviews_list(
    request: Request,
    session: str = Query(""),
    ok: str | None = Query(None),
):
    drive_filter = int(session) if session.isdigit() else None
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        org_id = ctx.user.org_id
        return render(
            request,
            "admin/interviews.html",
            ctx=ctx,
            rows=interviews.list_interviews(s, org_id, drive_id=drive_filter),
            drive_rows=drives.list_drives(s, org_id),
            drive_filter=drive_filter,
            notice=NOTICES.get(ok or ""),
        )


def _new_page(
    request: Request,
    s,
    ctx,
    *,
    status_code: int = 200,
    error: str | None = None,
    form: dict | None = None,
):
    base = interviews.default_form()
    base.update(form or {})
    return render(
        request,
        "admin/interview_new.html",
        ctx=ctx,
        status_code=status_code,
        drive_rows=drives.list_drives(s, ctx.user.org_id),
        form=base,
        error=error,
    )


@router.get("/new")
def interview_new(request: Request, session: str = Query("")):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        return _new_page(request, s, ctx, form={"drive_id": session})


@router.post("/new")
def interview_create(
    request: Request,
    drive_id: str = Form(""),
    csrf: str = Form(""),
    form: dict = Depends(settings_form),
):
    form = {**form, "drive_id": drive_id}
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            interview = interviews.create_interview(
                s, actor=ctx.user, form=form, ip=client_ip(request)
            )
        except ServiceError as exc:
            s.rollback()
            return _new_page(request, s, ctx, status_code=400, error=exc.message, form=form)
        return RedirectResponse(
            f"/admin/interviews/{interview.id}/questions?ok=created", status_code=303
        )


@router.get("/{interview_id}")
def interview_overview(request: Request, interview_id: int, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        interview, drive = _load(s, ctx, interview_id)
        return _overview(request, s, ctx, interview, drive, notice=NOTICES.get(ok or ""))


@router.post("/{interview_id}")
def interview_update(
    request: Request,
    interview_id: int,
    csrf: str = Form(""),
    form: dict = Depends(settings_form),
):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            interviews.update_interview(
                s,
                actor=ctx.user,
                interview_id=interview.id,
                form=form,
                tz=get_settings(request).tz,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _overview(
                request, s, ctx, interview, drive, status_code=400, error=exc.message, form=form
            )
        return RedirectResponse(f"/admin/interviews/{interview.id}?ok=saved", status_code=303)


def _simple_action(request: Request, interview_id: int, csrf: str, action, ok: str):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            action(s, actor=ctx.user, interview_id=interview.id, ip=client_ip(request))
        except ServiceError as exc:
            s.rollback()
            return _overview(
                request, s, ctx, interview, drive, status_code=400, error=exc.message
            )
        return RedirectResponse(f"/admin/interviews/{interview.id}?ok={ok}", status_code=303)


@router.post("/{interview_id}/publish")
def interview_publish(request: Request, interview_id: int, csrf: str = Form("")):
    return _simple_action(request, interview_id, csrf, interviews.publish, "published")


@router.post("/{interview_id}/unpublish")
def interview_unpublish(request: Request, interview_id: int, csrf: str = Form("")):
    return _simple_action(request, interview_id, csrf, interviews.unpublish, "unpublished")


@router.post("/{interview_id}/delete")
def interview_delete(request: Request, interview_id: int, csrf: str = Form("")):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            interviews.delete_interview(
                s, actor=ctx.user, interview_id=interview.id, ip=client_ip(request)
            )
        except ServiceError as exc:
            s.rollback()
            return _overview(
                request, s, ctx, interview, drive, status_code=400, error=exc.message
            )
        return RedirectResponse("/admin/interviews?ok=deleted", status_code=303)


@router.get("/{interview_id}/questions")
def questions_page(request: Request, interview_id: int, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        interview, drive = _load(s, ctx, interview_id)
        return _questions_page(request, s, ctx, interview, drive, notice=NOTICES.get(ok or ""))


def _question_action(
    request: Request, interview_id: int, csrf: str, action, new_form: dict | None = None
):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            action(s, ctx, interview, client_ip(request))
        except ServiceError as exc:
            s.rollback()
            return _questions_page(
                request,
                s,
                ctx,
                interview,
                drive,
                status_code=400,
                error=exc.message,
                new_form=new_form,
            )
        return RedirectResponse(
            f"/admin/interviews/{interview.id}/questions?ok=saved", status_code=303
        )


@router.post("/{interview_id}/questions")
def question_add(
    request: Request,
    interview_id: int,
    csrf: str = Form(""),
    form: dict = Depends(question_form),
):
    def action(s, ctx, interview, ip):
        interviews.add_question(
            s, actor=ctx.user, interview_id=interview.id, form=form, ip=ip
        )

    return _question_action(request, interview_id, csrf, action, new_form=form)


@router.post("/{interview_id}/questions/{question_id}")
def question_update(
    request: Request,
    interview_id: int,
    question_id: int,
    csrf: str = Form(""),
    form: dict = Depends(question_form),
):
    def action(s, ctx, interview, ip):
        interviews.update_question(
            s,
            actor=ctx.user,
            interview_id=interview.id,
            question_id=question_id,
            form=form,
            ip=ip,
        )

    return _question_action(request, interview_id, csrf, action)


@router.post("/{interview_id}/questions/{question_id}/delete")
def question_delete(
    request: Request, interview_id: int, question_id: int, csrf: str = Form("")
):
    def action(s, ctx, interview, ip):
        interviews.delete_question(
            s, actor=ctx.user, interview_id=interview.id, question_id=question_id, ip=ip
        )

    return _question_action(request, interview_id, csrf, action)


@router.post("/{interview_id}/questions/{question_id}/move")
def question_move(
    request: Request,
    interview_id: int,
    question_id: int,
    direction: str = Form(""),
    csrf: str = Form(""),
):
    def action(s, ctx, interview, ip):
        interviews.move_question(
            s,
            actor=ctx.user,
            interview_id=interview.id,
            question_id=question_id,
            direction=direction,
            ip=ip,
        )

    return _question_action(request, interview_id, csrf, action)


@router.post("/{interview_id}/facts")
def fact_add(
    request: Request,
    interview_id: int,
    topic: str = Form(""),
    answer: str = Form(""),
    csrf: str = Form(""),
):
    def action(s, ctx, interview, ip):
        interviews.add_fact(
            s, actor=ctx.user, interview_id=interview.id, topic=topic, answer=answer, ip=ip
        )

    return _question_action(request, interview_id, csrf, action)


@router.post("/{interview_id}/facts/{fact_id}/delete")
def fact_delete(
    request: Request, interview_id: int, fact_id: int, csrf: str = Form("")
):
    def action(s, ctx, interview, ip):
        interviews.delete_fact(
            s, actor=ctx.user, interview_id=interview.id, fact_id=fact_id, ip=ip
        )

    return _question_action(request, interview_id, csrf, action)


@router.get("/{interview_id}/schedule")
def schedule_page(request: Request, interview_id: int, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        interview, drive = _load(s, ctx, interview_id)
        return _schedule_page(request, s, ctx, interview, drive, notice=NOTICES.get(ok or ""))


@router.post("/{interview_id}/schedule")
def schedule_create(
    request: Request,
    interview_id: int,
    window_start: str = Form(""),
    window_end: str = Form(""),
    candidate_ids: list[int] = Form([]),
    evaluator_ids: list[int] = Form([]),
    csrf: str = Form(""),
):
    form = {"window_start": window_start, "window_end": window_end}
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            result = slots.create_slots(
                s,
                actor=ctx.user,
                interview_id=interview.id,
                candidate_ids=candidate_ids,
                window_start=window_start,
                window_end=window_end,
                evaluator_ids=evaluator_ids,
                tz=get_settings(request).tz,
                ip=client_ip(request),
            )
        except ServiceError as exc:
            s.rollback()
            return _schedule_page(
                request,
                s,
                ctx,
                interview,
                drive,
                status_code=400,
                error=exc.message,
                form=form,
                selected_candidates=candidate_ids,
                selected_evaluators=evaluator_ids,
            )
        total = len(result.created) + len(result.reused)
        plural = "" if total == 1 else "s"
        return _schedule_page(
            request,
            s,
            ctx,
            interview,
            drive,
            notice=f"Scheduled {total} candidate{plural}.",
            skipped=result.skipped,
        )


def _slot_action(request: Request, interview_id: int, csrf: str, action, ok: str):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        interview, drive = _load(s, ctx, interview_id)
        try:
            action(s, ctx, interview, client_ip(request))
        except ServiceError as exc:
            s.rollback()
            return _schedule_page(
                request, s, ctx, interview, drive, status_code=400, error=exc.message
            )
        return RedirectResponse(
            f"/admin/interviews/{interview.id}/schedule?ok={ok}", status_code=303
        )


@router.post("/{interview_id}/slots/{slot_id}/cancel")
def slot_cancel(request: Request, interview_id: int, slot_id: int, csrf: str = Form("")):
    def action(s, ctx, interview, ip):
        slots.cancel_slot(
            s, actor=ctx.user, interview_id=interview.id, slot_id=slot_id, ip=ip
        )

    return _slot_action(request, interview_id, csrf, action, "cancelled")


@router.post("/{interview_id}/slots/{slot_id}/window")
def slot_window(
    request: Request,
    interview_id: int,
    slot_id: int,
    window_start: str = Form(""),
    window_end: str = Form(""),
    csrf: str = Form(""),
):
    tz = get_settings(request).tz

    def action(s, ctx, interview, ip):
        slots.update_window(
            s,
            actor=ctx.user,
            interview_id=interview.id,
            slot_id=slot_id,
            window_start=window_start,
            window_end=window_end,
            tz=tz,
            ip=ip,
        )

    return _slot_action(request, interview_id, csrf, action, "rescheduled")


@router.post("/{interview_id}/slots/{slot_id}/evaluators")
def slot_evaluators(
    request: Request,
    interview_id: int,
    slot_id: int,
    evaluator_ids: list[int] = Form([]),
    csrf: str = Form(""),
):
    def action(s, ctx, interview, ip):
        slots.set_evaluators(
            s,
            actor=ctx.user,
            interview_id=interview.id,
            slot_id=slot_id,
            evaluator_ids=evaluator_ids,
            ip=ip,
        )

    return _slot_action(request, interview_id, csrf, action, "assigned")
