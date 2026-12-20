from __future__ import annotations

from fastapi import APIRouter, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from ...db.models import DRIVE_KINDS
from ...services import drives, interviews
from ...services.errors import NotFound, ServiceError
from ..deps import check_csrf, client_ip, get_db, get_settings, require
from ..messages import NOTICES
from ..render import render

router = APIRouter(prefix="/admin")


def _list_page(
    request: Request,
    s,
    ctx,
    *,
    status_code: int = 200,
    error: str | None = None,
    notice: str | None = None,
    form: dict | None = None,
):
    return render(
        request,
        "admin/sessions.html",
        ctx=ctx,
        status_code=status_code,
        rows=drives.list_drives(s, ctx.user.org_id),
        kinds=DRIVE_KINDS,
        form=form or {},
        error=error,
        notice=notice,
    )


def _detail_page(
    request: Request,
    s,
    ctx,
    drive,
    *,
    status_code: int = 200,
    error: str | None = None,
    notice: str | None = None,
    form: dict | None = None,
):
    return render(
        request,
        "admin/session.html",
        ctx=ctx,
        status_code=status_code,
        drive=drive,
        rows=interviews.list_interviews(s, ctx.user.org_id, drive_id=drive.id),
        kinds=DRIVE_KINDS,
        form=form or drives.drive_form(drive),
        error=error,
        notice=notice,
    )


def _drive_or_404(s, ctx, drive_id: int):
    try:
        return drives.get_drive(s, ctx.user.org_id, drive_id)
    except NotFound:
        raise HTTPException(status_code=404)


@router.get("/sessions")
def sessions_list(request: Request, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        return _list_page(request, s, ctx, notice=NOTICES.get(ok or ""))


@router.post("/sessions")
def session_create(
    request: Request,
    name: str = Form(""),
    kind: str = Form("main"),
    starts_on: str = Form(""),
    ends_on: str = Form(""),
    default_duration: str = Form(""),
    notes: str = Form(""),
    csrf: str = Form(""),
):
    form = {
        "name": name,
        "kind": kind,
        "starts_on": starts_on,
        "ends_on": ends_on,
        "default_duration": default_duration,
        "notes": notes,
    }
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        try:
            drive = drives.create_drive(
                s, actor=ctx.user, ip=client_ip(request), **form
            )
        except ServiceError as exc:
            s.rollback()
            return _list_page(
                request, s, ctx, status_code=400, error=exc.message, form=form
            )
        return RedirectResponse(f"/admin/sessions/{drive.id}?ok=created", status_code=303)


@router.get("/sessions/{drive_id}")
def session_detail(request: Request, drive_id: int, ok: str | None = Query(None)):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        drive = _drive_or_404(s, ctx, drive_id)
        return _detail_page(request, s, ctx, drive, notice=NOTICES.get(ok or ""))


@router.post("/sessions/{drive_id}")
def session_update(
    request: Request,
    drive_id: int,
    name: str = Form(""),
    kind: str = Form("main"),
    starts_on: str = Form(""),
    ends_on: str = Form(""),
    default_duration: str = Form(""),
    notes: str = Form(""),
    csrf: str = Form(""),
):
    form = {
        "name": name,
        "kind": kind,
        "starts_on": starts_on,
        "ends_on": ends_on,
        "default_duration": default_duration,
        "notes": notes,
    }
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        drive = _drive_or_404(s, ctx, drive_id)
        try:
            drives.update_drive(
                s,
                actor=ctx.user,
                drive_id=drive.id,
                tz=get_settings(request).tz,
                ip=client_ip(request),
                **form,
            )
        except ServiceError as exc:
            s.rollback()
            return _detail_page(
                request, s, ctx, drive, status_code=400, error=exc.message, form=form
            )
        return RedirectResponse(f"/admin/sessions/{drive.id}?ok=saved", status_code=303)


@router.post("/sessions/{drive_id}/delete")
def session_delete(request: Request, drive_id: int, csrf: str = Form("")):
    with get_db(request).session() as s:
        ctx = require(request, s, "admin")
        check_csrf(ctx, csrf)
        drive = _drive_or_404(s, ctx, drive_id)
        try:
            drives.delete_drive(
                s, actor=ctx.user, drive_id=drive.id, ip=client_ip(request)
            )
        except ServiceError as exc:
            s.rollback()
            return _detail_page(request, s, ctx, drive, status_code=400, error=exc.message)
        return RedirectResponse("/admin/sessions?ok=deleted", status_code=303)
