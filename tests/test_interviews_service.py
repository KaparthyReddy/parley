import json
from datetime import timezone

import pytest

from parley.services import interviews, slots
from parley.services.errors import Conflict, Forbidden, NotFound, ValidationError
from tests.helpers import (
    add_question,
    interview_form,
    make_drive,
    make_interview,
    make_user,
    published_interview,
    question_form,
)


def test_create_applies_defaults(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    assert interview.status == "draft"
    assert interview.mode == "manual"
    assert (interview.scope, interview.day) == ("session", None)
    assert interview.retries_max == 3
    assert interview.interviewer_name == "Alex"
    assert interview.persona == interviews.DEFAULT_PERSONA
    assert interview.intro == interviews.DEFAULT_INTRO
    assert interview.outro == interviews.DEFAULT_OUTRO


def test_settings_validation(s, admin):
    drive = make_drive(s, admin)
    bad_forms = [
        dict(title=""),
        dict(role_title=""),
        dict(round_no="0"),
        dict(scope="week"),
        dict(scope="day", day=""),
        dict(scope="day", day="2031-01-01"),
        dict(duration="500"),
        dict(question_count="0"),
        dict(retries_max="11"),
        dict(think_policy="random"),
        dict(think_policy="fixed", think_fixed=""),
        dict(think_policy="fixed", think_fixed="2"),
    ]
    for over in bad_forms:
        with pytest.raises(ValidationError):
            interviews.create_interview(
                s, actor=admin, form=interview_form(drive.id, **over)
            )
    with pytest.raises(NotFound):
        interviews.create_interview(s, actor=admin, form=interview_form(9999))


def test_only_admins_can_create(s, org, admin):
    drive = make_drive(s, admin)
    evaluator = make_user(s, org, "eve@example.com", "evaluator")
    with pytest.raises(Forbidden):
        interviews.create_interview(
            s, actor=evaluator, form=interview_form(drive.id)
        )


def test_duration_and_question_counts(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    questions = [add_question(s, admin, interview, est_seconds="300") for _ in range(4)]
    assert interviews.effective_duration(interview, drive) == 15
    assert interviews.default_question_count(15, questions) == 2
    assert interviews.target_count(interview, drive, questions) == 2
    interview.question_count = 3
    assert interviews.target_count(interview, drive, questions) == 3
    interview.question_count = 10
    assert interviews.target_count(interview, drive, questions) == 4
    interview.duration_minutes = 60
    interview.question_count = None
    assert interviews.effective_duration(interview, drive) == 60
    assert interviews.target_count(interview, drive, questions) == 4
    assert interviews.target_count(interview, drive, []) == 0


def test_estimate_flags_overruns(s, admin):
    drive = make_drive(s, admin, default_duration="10")
    interview = make_interview(s, admin, drive, question_count="3")
    for _ in range(3):
        add_question(s, admin, interview, est_seconds="300")
    info = interviews.estimate(interview, drive, interviews.list_questions(s, interview.id))
    assert info["target"] == 3
    assert info["seconds"] == 900
    assert info["fits"] is False


def test_the_duration_falls_back_when_nothing_is_set(s, admin):
    drive = make_drive(s, admin, default_duration="")
    interview = make_interview(s, admin, drive)
    assert interviews.effective_duration(interview, drive) == interviews.FALLBACK_MINUTES


def test_questions_crud_and_ordering(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    first = add_question(s, admin, interview, text="First?")
    second = add_question(s, admin, interview, text="Second?", rubric="a\nb")
    third = add_question(s, admin, interview, text="Third?")
    assert [q.position for q in (first, second, third)] == [1, 2, 3]
    assert json.loads(second.rubric_json) == ["a", "b"]

    interviews.move_question(
        s, actor=admin, interview_id=interview.id, question_id=third.id, direction="up"
    )
    assert [q.text for q in interviews.list_questions(s, interview.id)] == [
        "First?",
        "Third?",
        "Second?",
    ]
    interviews.move_question(
        s, actor=admin, interview_id=interview.id, question_id=first.id, direction="up"
    )
    assert interviews.list_questions(s, interview.id)[0].text == "First?"
    with pytest.raises(ValidationError):
        interviews.move_question(
            s, actor=admin, interview_id=interview.id, question_id=first.id, direction="left"
        )

    interviews.update_question(
        s,
        actor=admin,
        interview_id=interview.id,
        question_id=first.id,
        form=question_form(text="Updated?", optional="on", difficulty="hard", think_seconds="120"),
    )
    updated = interviews.list_questions(s, interview.id)[0]
    assert (updated.text, updated.optional, updated.difficulty, updated.think_seconds) == (
        "Updated?",
        True,
        "hard",
        120,
    )

    interviews.delete_question(
        s, actor=admin, interview_id=interview.id, question_id=first.id
    )
    assert [q.position for q in interviews.list_questions(s, interview.id)] == [1, 2]


def test_question_validation(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    for over in (
        dict(text=""),
        dict(difficulty="impossible"),
        dict(est_seconds="5"),
        dict(think_seconds="1"),
        dict(weight="0"),
        dict(max_probes="4"),
        dict(rubric="\n".join(str(i) for i in range(11))),
    ):
        with pytest.raises(ValidationError):
            add_question(s, admin, interview, **over)


def test_questions_of_another_interview_are_not_reachable(s, admin):
    drive = make_drive(s, admin)
    one = make_interview(s, admin, drive, title="One")
    two = make_interview(s, admin, drive, title="Two")
    question = add_question(s, admin, one)
    with pytest.raises(NotFound):
        interviews.delete_question(
            s, actor=admin, interview_id=two.id, question_id=question.id
        )


def test_facts(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    fact = interviews.add_fact(
        s, actor=admin, interview_id=interview.id, topic="Team size", answer="Eight engineers."
    )
    with pytest.raises(Conflict):
        interviews.add_fact(
            s, actor=admin, interview_id=interview.id, topic="team SIZE", answer="Nine."
        )
    with pytest.raises(ValidationError):
        interviews.add_fact(
            s, actor=admin, interview_id=interview.id, topic="", answer="x"
        )
    assert [f.topic for f in interviews.list_facts(s, interview.id)] == ["Team size"]
    interviews.delete_fact(s, actor=admin, interview_id=interview.id, fact_id=fact.id)
    assert interviews.list_facts(s, interview.id) == []
    with pytest.raises(NotFound):
        interviews.delete_fact(s, actor=admin, interview_id=interview.id, fact_id=fact.id)


def test_publishing_locks_editing(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    with pytest.raises(Conflict):
        interviews.publish(s, actor=admin, interview_id=interview.id)
    add_question(s, admin, interview)
    interviews.publish(s, actor=admin, interview_id=interview.id)
    assert interview.status == "published"
    assert interview.published_at is not None
    with pytest.raises(Conflict):
        add_question(s, admin, interview)
    with pytest.raises(Conflict):
        interviews.update_interview(
            s,
            actor=admin,
            interview_id=interview.id,
            form=interview_form(drive.id, title="New"),
            tz=timezone.utc,
        )
    with pytest.raises(Conflict):
        interviews.delete_interview(s, actor=admin, interview_id=interview.id)
    interviews.unpublish(s, actor=admin, interview_id=interview.id)
    assert interview.status == "draft"
    interviews.update_interview(
        s,
        actor=admin,
        interview_id=interview.id,
        form=interview_form(drive.id, title="New title"),
        tz=timezone.utc,
    )
    assert interview.title == "New title"


def test_updating_settings_cannot_break_existing_slots(s, org, admin):
    drive = make_drive(s, admin)
    interview = published_interview(s, admin, drive)
    candidate = make_user(s, org, "ian@example.com", "interviewee")
    slots.create_slots(
        s,
        actor=admin,
        interview_id=interview.id,
        candidate_ids=[candidate.id],
        window_start="2030-01-07T09:00",
        window_end="2030-01-07T09:20",
        tz=timezone.utc,
    )
    interviews.unpublish(s, actor=admin, interview_id=interview.id)
    with pytest.raises(ValidationError):
        interviews.update_interview(
            s,
            actor=admin,
            interview_id=interview.id,
            form=interview_form(drive.id, duration="60"),
            tz=timezone.utc,
        )


def test_settings_form_round_trips(s, admin):
    drive = make_drive(s, admin)
    interview = make_interview(
        s,
        admin,
        drive,
        title="Round trip",
        duration="30",
        question_count="4",
        think_policy="fixed",
        think_fixed="45",
    )
    form = interviews.settings_form(interview)
    assert form["duration"] == "30"
    assert form["think_fixed"] == "45"
    interviews.update_interview(
        s, actor=admin, interview_id=interview.id, form=form, tz=timezone.utc
    )
    assert interview.title == "Round trip"
    assert interview.duration_minutes == 30
    assert interview.question_count == 4
    assert interview.think_seconds_fixed == 45
    assert interview.persona == interviews.DEFAULT_PERSONA


def test_deleting_an_interview_removes_its_content(s, org, admin):
    drive = make_drive(s, admin)
    interview = make_interview(s, admin, drive)
    add_question(s, admin, interview)
    interviews.add_fact(
        s, actor=admin, interview_id=interview.id, topic="t", answer="a"
    )
    interviews.delete_interview(s, actor=admin, interview_id=interview.id)
    with pytest.raises(NotFound):
        interviews.get_interview(s, org.id, interview.id)
    assert interviews.list_questions(s, interview.id) == []
    assert interviews.list_facts(s, interview.id) == []


def test_deleting_needs_scheduled_slots_cancelled_first(s, org, admin):
    drive = make_drive(s, admin)
    interview = published_interview(s, admin, drive)
    candidate = make_user(s, org, "ian@example.com", "interviewee")
    created = slots.create_slots(
        s,
        actor=admin,
        interview_id=interview.id,
        candidate_ids=[candidate.id],
        window_start="2030-01-07T09:00",
        window_end="2030-01-07T17:00",
        tz=timezone.utc,
    )
    interviews.unpublish(s, actor=admin, interview_id=interview.id)
    with pytest.raises(Conflict):
        interviews.delete_interview(s, actor=admin, interview_id=interview.id)
    slots.cancel_slot(
        s, actor=admin, interview_id=interview.id, slot_id=created.created[0].id
    )
    interviews.delete_interview(s, actor=admin, interview_id=interview.id)


def test_list_interviews_counts_questions_and_slots(s, org, admin):
    first = make_drive(s, admin, name="SDE-1")
    second = make_drive(
        s, admin, name="SDE-2", starts_on="2030-02-04", ends_on="2030-02-06"
    )
    one = published_interview(s, admin, first, questions=2, title="One")
    make_interview(s, admin, second, title="Two")
    ian = make_user(s, org, "ian@example.com", "interviewee")
    slots.create_slots(
        s,
        actor=admin,
        interview_id=one.id,
        candidate_ids=[ian.id],
        window_start="2030-01-07T09:00",
        window_end="2030-01-07T17:00",
        tz=timezone.utc,
    )
    rows = interviews.list_interviews(s, org.id)
    by_title = {row.interview.title: row for row in rows}
    assert (by_title["One"].questions, by_title["One"].slots) == (2, 1)
    assert (by_title["Two"].questions, by_title["Two"].slots) == (0, 0)
    filtered = interviews.list_interviews(s, org.id, drive_id=second.id)
    assert [row.interview.title for row in filtered] == ["Two"]
