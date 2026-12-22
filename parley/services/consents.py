from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.base import utcnow
from ..db.models import User
from ..db.models_runs import Consent
from . import audit

CURRENT_VERSION = "2026-12"

POINTS = (
    "You are being interviewed by an AI interviewer. Human evaluators make every decision about you. The AI only prepares notes and suggestions for them.",
    "Your spoken answers are converted to text. The transcript, the questions you were asked and how many times you retried are stored and shown to evaluators.",
    "Your voice is sent to a speech-to-text service to create the transcript, and the text is processed by language-model and text-to-speech services. We do not store audio recordings.",
    "Do not share sensitive personal information that you do not want evaluators to see.",
    "You can leave at any time with the End button. If you leave early, your attempt counts as used.",
)


def accepted_at(s: Session, user_id: int) -> datetime | None:
    return s.scalar(
        select(Consent.accepted_at).where(
            Consent.user_id == user_id, Consent.version == CURRENT_VERSION
        )
    )


def has_consent(s: Session, user_id: int) -> bool:
    return accepted_at(s, user_id) is not None


def record(
    s: Session, user: User, *, ip: str | None = None, now: datetime | None = None
) -> Consent:
    existing = s.scalar(
        select(Consent).where(
            Consent.user_id == user.id, Consent.version == CURRENT_VERSION
        )
    )
    if existing is not None:
        return existing
    consent = Consent(
        user_id=user.id,
        version=CURRENT_VERSION,
        accepted_at=now or utcnow(),
        ip=ip,
    )
    s.add(consent)
    s.flush()
    audit.record(
        s,
        org_id=user.org_id,
        actor_id=user.id,
        action="consent.accepted",
        target_type="user",
        target_id=user.id,
        detail={"version": CURRENT_VERSION},
        ip=ip,
    )
    return consent
