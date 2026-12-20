from __future__ import annotations

import re

from sqlalchemy.orm import Session

from ..db.models import Drive, Interview, Org
from ..dialogue.script import Fact, InterviewScript, Question
from . import interviews
from .errors import NotFound

_VARIABLES = re.compile(r"\{(name|role|company|minutes)\}")


def fill(text: str, values: dict) -> str:
    return _VARIABLES.sub(lambda match: str(values[match.group(1)]), text)


def build_script(
    *,
    org_name: str,
    interview: Interview,
    drive: Drive,
    questions,
    facts,
) -> InterviewScript:
    minutes = interviews.effective_duration(interview, drive)
    target = interviews.target_count(interview, drive, questions)
    values = {
        "name": interview.interviewer_name,
        "role": interview.role_title,
        "company": org_name,
        "minutes": minutes,
    }
    compiled = []
    for number, question in enumerate(questions[:target], start=1):
        listen = question.think_seconds
        if interview.think_policy == "fixed":
            listen = listen or interview.think_seconds_fixed
        compiled.append(
            Question(
                id=f"q{number}",
                text=question.text,
                rubric=interviews.rubric_of(question),
                max_probes=question.max_probes,
                optional=question.optional,
                est_seconds=question.est_seconds,
                difficulty=question.difficulty,
                listen_seconds=listen,
            )
        )
    return InterviewScript(
        title=interview.title,
        company=org_name,
        role=interview.role_title,
        interviewer_name=interview.interviewer_name,
        persona=interview.persona,
        intro=fill(interview.intro, values),
        outro=fill(interview.outro, values),
        time_budget_seconds=minutes * 60,
        facts=[Fact(topic=fact.topic, answer=fact.answer) for fact in facts],
        questions=compiled,
    )


def load_script(
    s: Session, org_id: int, interview_id: int
) -> tuple[InterviewScript, Interview]:
    interview = interviews.get_interview(s, org_id, interview_id)
    from . import drives

    drive = drives.get_drive(s, org_id, interview.drive_id)
    org = s.get(Org, org_id)
    if org is None:
        raise NotFound("Organization not found.")
    script = build_script(
        org_name=org.name,
        interview=interview,
        drive=drive,
        questions=interviews.list_questions(s, interview.id),
        facts=interviews.list_facts(s, interview.id),
    )
    return script, interview
