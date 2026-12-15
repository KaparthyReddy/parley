from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    ADMIN = "admin"
    EVALUATOR = "evaluator"
    INTERVIEWEE = "interviewee"


PERMISSIONS: dict[str, frozenset[str]] = {
    "interviewee": frozenset({"interview.take", "history.view_own"}),
    "evaluator": frozenset(
        {"transcripts.view", "evaluation.write", "calibration.view_own"}
    ),
    "admin": frozenset(
        {
            "transcripts.view",
            "evaluation.write",
            "content.manage",
            "users.manage",
            "outcomes.publish",
            "analytics.view",
            "audit.view",
        }
    ),
}


def can(role: Role | str, permission: str) -> bool:
    value = role.value if isinstance(role, Role) else role
    return permission in PERMISSIONS.get(value, frozenset())
