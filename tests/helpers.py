from datetime import timezone

from parley.services import drives, interviews, slots, users

PASSWORD = "correct-horse-battery"


def drive_args(**over):
    args = dict(
        name="SDE-1",
        kind="main",
        starts_on="2030-01-07",
        ends_on="2030-01-09",
        default_duration="15",
        notes="",
    )
    args.update(over)
    return args


def make_drive(s, admin, **over):
    return drives.create_drive(s, actor=admin, **drive_args(**over))


def interview_form(drive_id, **over):
    form = dict(
        drive_id=str(drive_id),
        title="SDE-1 Round 1",
        role_title="Software Engineer",
        round_no="1",
        scope="session",
        day="",
        duration="",
        question_count="",
        retries_max="3",
        think_policy="difficulty",
        think_fixed="",
        interviewer_name="Alex",
        persona="",
        intro="",
        outro="",
    )
    form.update(over)
    return form


def make_interview(s, admin, drive, **over):
    return interviews.create_interview(
        s, actor=admin, form=interview_form(drive.id, **over)
    )


def question_form(**over):
    form = dict(
        text="Tell me about a project you built.",
        expected_answer="",
        rubric="problem\ncontribution",
        difficulty="medium",
        think_seconds="",
        est_seconds="90",
        weight="1",
        optional="",
        max_probes="1",
    )
    form.update(over)
    return form


def add_question(s, admin, interview, **over):
    return interviews.add_question(
        s, actor=admin, interview_id=interview.id, form=question_form(**over)
    )


def published_interview(s, admin, drive, questions=3, **over):
    interview = make_interview(s, admin, drive, **over)
    for number in range(1, questions + 1):
        add_question(s, admin, interview, text=f"Question number {number}?")
    interviews.publish(s, actor=admin, interview_id=interview.id)
    return interview


def make_user(s, org, email, role, name=None):
    return users.create_user(
        s,
        org_id=org.id,
        email=email,
        name=name or email.split("@")[0].title(),
        role=role,
        password=PASSWORD,
    )


def schedule_candidate(s, admin, interview, candidate, start, end, tz=timezone.utc):
    result = slots.create_slots(
        s,
        actor=admin,
        interview_id=interview.id,
        candidate_ids=[candidate.id],
        window_start=start,
        window_end=end,
        tz=tz,
    )
    return (result.created or result.reused)[0]
