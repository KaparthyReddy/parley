from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    path: str
    soon: int | None = None
    blurb: str = ""


HOMES = frozenset({"/admin", "/evaluator", "/home"})

NAV: dict[str, tuple[NavItem, ...]] = {
    "admin": (
        NavItem("dashboard", "Dashboard", "/admin"),
        NavItem("people", "People", "/admin/people"),
        NavItem(
            "sessions",
            "Sessions",
            "/admin/sessions",
            7,
            "Recruitment windows such as SDE-1, SDE-2, Remedials and Backups, with dates and durations that apply to a whole session or a single day.",
        ),
        NavItem(
            "interviews",
            "Interviews",
            "/admin/interviews",
            7,
            "Create interviews: duration, number of questions, retry limit, think time per question, persona and closing message.",
        ),
        NavItem(
            "documents",
            "Documents",
            "/admin/documents",
            12,
            "Upload a document or a question-and-answer sheet so the interviewer only asks from it.",
        ),
        NavItem(
            "results",
            "Results",
            "/admin/results",
            13,
            "Collect submitted evaluations, set outcomes and publish them to candidates.",
        ),
        NavItem(
            "analytics",
            "Analytics",
            "/admin/analytics",
            13,
            "Completion rates, score distributions, drop-off points and response times.",
        ),
        NavItem("audit", "Audit log", "/admin/audit"),
    ),
    "evaluator": (
        NavItem(
            "review",
            "Review",
            "/evaluator",
            11,
            "Pick a date, open a candidate and review every response with AI feedback, stars and comments, then give a final verdict.",
        ),
        NavItem(
            "drafts",
            "Drafts",
            "/evaluator/drafts",
            11,
            "Saved evaluations you can edit or submit, with the candidate, interview date and last edit.",
        ),
        NavItem(
            "submitted",
            "Submitted",
            "/evaluator/submitted",
            11,
            "Your final evaluations. Once submitted they can never be changed.",
        ),
        NavItem(
            "assigned",
            "Assigned",
            "/evaluator/assigned",
            7,
            "Candidates assigned to you for review.",
        ),
        NavItem(
            "calibration",
            "Calibration",
            "/evaluator/calibration",
            14,
            "How often your verdicts match the AI, and where you differ.",
        ),
    ),
    "interviewee": (
        NavItem("home", "Home", "/home"),
        NavItem(
            "interviews",
            "My interviews",
            "/interviews",
            8,
            "Your past interviews and their outcomes, for example SDE-1 Round 1: Selected.",
        ),
        NavItem(
            "practice",
            "Practice",
            "/practice",
            8,
            "An unrecorded practice interview with instant tips.",
        ),
    ),
}


def build_nav(role: str, path: str) -> list[dict]:
    items = []
    for item in NAV.get(role, ()):
        if item.path in HOMES:
            active = path == item.path
        else:
            active = path == item.path or path.startswith(item.path + "/")
        items.append(
            {
                "label": item.label,
                "path": item.path,
                "soon": item.soon,
                "active": active,
            }
        )
    return items
