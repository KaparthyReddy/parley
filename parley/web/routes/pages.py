from __future__ import annotations

from fastapi import APIRouter, Request

from ...db.base import utcnow
from ...services import history, slots
from ..deps import get_db, require
from ..nav import NAV, NavItem
from ..render import render

router = APIRouter()


@router.get("/home")
def home(request: Request):
    now = utcnow()
    with get_db(request).session() as s:
        ctx = require(request, s, "interviewee")
        history.sweep_missed(s, now)
        items = history.upcoming_items(s, ctx.user, now)
        return render(request, "interviewee/home.html", ctx=ctx, items=items)


@router.get("/evaluator/assigned")
def assigned(request: Request):
    with get_db(request).session() as s:
        ctx = require(request, s, "evaluator")
        rows = slots.evaluator_assignments(s, ctx.user)
        return render(request, "evaluator/assigned.html", ctx=ctx, rows=rows)


def _soon_handler(role: str, item: NavItem):
    def handler(request: Request):
        with get_db(request).session() as s:
            ctx = require(request, s, role)
            return render(request, "soon.html", ctx=ctx, item=item)

    return handler


for _role, _items in NAV.items():
    for _item in _items:
        if _item.soon:
            router.add_api_route(
                _item.path,
                _soon_handler(_role, _item),
                methods=["GET"],
                include_in_schema=False,
            )
