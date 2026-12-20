from datetime import datetime, timedelta, timezone

import pytest

from parley.services import interviews, slots
from parley.services.errors import Conflict, Forbidden, NotFound, ValidationError
from tests.helpers import make_drive, make_interview, make_user, published_interview


def setup(s, org, admin, **interview_over):
    drive = make_drive(s, admin)
    interview = published_interview(s, admin, drive, questions=2, **interview_over)
    ian = make_user(s, org, "ian@example.com", "interviewee", "Ian")
    nina = make_user(s, org, "nina@example.com", "interviewee", "Nina")
    eve = make_user(s, org, "eve@example.com", "evaluator", "Eve")
    return drive, interview, ian, nina, eve


def schedule(
    s,
    admin,
    interview,
    candidates,
    evaluators=(),
    start="2030-01-07T09:00",
    end="2030-01-07T17:00",
    tz=timezone.utc,
):
    return slots.create_slots(
        s,
        actor=admin,
        interview_id=interview.id,
        candidate_ids=[c.id for c in candidates],
        window_start=start,
        window_end=end,
        evaluator_ids=[e.id for e in evaluators],
        tz=tz,
    )


def test_scheduling_creates_slots_and_assigns_evaluators(s, org, admin):
    _drive, interview, ian, nina, eve = setup(s, org, admin)
    result = schedule(s, admin, interview, [ian, nina], [eve])
    assert len(result.created) == 2
    assert result.skipped == []
    rows = slots.list_slots(s, org.id, interview.id)
    assert [row.candidate.name for row in rows] == ["Ian", "Nina"]
    assert all([e.name for e in row.evaluators] == ["Eve"] for row in rows)
    assert all(row.slot.status == "scheduled" for row in rows)


def test_local_times_are_stored_as_utc(s, org, admin):
    _drive, interview, ian, _nina, _eve = setup(s, org, admin)
    ist = timezone(timedelta(hours=5, minutes=30))
    schedule(
        s, admin, interview, [ian], start="2030-01-07T09:00", end="2030-01-07T17:00", tz=ist
    )
    slot = slots.list_slots(s, org.id, interview.id)[0].slot
    assert (slot.window_start.hour, slot.window_start.minute) == (3, 30)
    assert slot.window_start.utcoffset() == timedelta(0)


def test_duplicates_are_skipped(s, org, admin):
    _drive, interview, ian, nina, _eve = setup(s, org, admin)
    schedule(s, admin, interview, [ian])
    again = schedule(s, admin, interview, [ian, nina])
    assert again.skipped == [("Ian", "already scheduled")]
    assert len(again.created) == 1


def test_a_cancelled_slot_is_reused(s, org, admin):
    _drive, interview, ian, _nina, eve = setup(s, org, admin)
    first = schedule(s, admin, interview, [ian], [eve]).created[0]
    slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=first.id)
    again = schedule(
        s, admin, interview, [ian], start="2030-01-08T09:00", end="2030-01-08T17:00"
    )
    assert len(again.reused) == 1
    assert again.reused[0].id == first.id
    row = slots.list_slots(s, org.id, interview.id)[0]
    assert row.slot.status == "scheduled"
    assert row.evaluators == []
    assert row.slot.window_start.day == 8


def test_a_draft_interview_cannot_be_scheduled(s, org, admin):
    drive = make_drive(s, admin)
    draft = make_interview(s, admin, drive)
    ian = make_user(s, org, "ian@example.com", "interviewee")
    with pytest.raises(Conflict):
        schedule(s, admin, draft, [ian])


def test_window_validation(s, org, admin):
    _drive, interview, ian, _nina, _eve = setup(s, org, admin)
    cases = [
        ("2030-01-07T10:00", "2030-01-07T09:00", "must end after"),
        ("2030-01-07T09:00", "2030-01-07T09:10", "at least as long"),
        ("2030-01-10T09:00", "2030-01-10T10:00", "session dates"),
        ("2029-12-31T23:00", "2030-01-01T02:00", "session dates"),
        ("garbage", "2030-01-07T10:00", "valid date and time"),
    ]
    for start, end, message in cases:
        with pytest.raises(ValidationError) as caught:
            schedule(s, admin, interview, [ian], start=start, end=end)
        assert message in caught.value.message
    ok = schedule(
        s, admin, interview, [ian], start="2030-01-07T23:00", end="2030-01-08T01:00"
    )
    assert len(ok.created) == 1


def test_day_scoped_interviews_only_accept_that_day(s, org, admin):
    _drive, interview, ian, nina, _eve = setup(
        s, org, admin, scope="day", day="2030-01-08"
    )
    with pytest.raises(ValidationError) as wrong_day:
        schedule(s, admin, interview, [ian])
    assert "2030-01-08" in wrong_day.value.message
    with pytest.raises(ValidationError):
        schedule(
            s, admin, interview, [ian], start="2030-01-08T23:00", end="2030-01-09T01:00"
        )
    ok = schedule(
        s, admin, interview, [nina], start="2030-01-08T09:00", end="2030-01-08T17:00"
    )
    assert len(ok.created) == 1


def test_people_must_be_available_and_of_the_right_role(s, org, admin):
    _drive, interview, ian, nina, eve = setup(s, org, admin)
    with pytest.raises(ValidationError):
        schedule(s, admin, interview, [])
    with pytest.raises(ValidationError):
        schedule(s, admin, interview, [eve])
    with pytest.raises(ValidationError):
        schedule(s, admin, interview, [ian], evaluators=[nina])
    nina.status = "disabled"
    with pytest.raises(ValidationError):
        schedule(s, admin, interview, [nina])


def test_only_admins_can_schedule(s, org, admin):
    _drive, interview, ian, _nina, eve = setup(s, org, admin)
    with pytest.raises(Forbidden):
        schedule(s, eve, interview, [ian])


def test_rescheduling_assigning_and_cancelling(s, org, admin):
    _drive, interview, ian, nina, eve = setup(s, org, admin)
    created = schedule(s, admin, interview, [ian]).created[0]
    updated = slots.update_window(
        s,
        actor=admin,
        interview_id=interview.id,
        slot_id=created.id,
        window_start="2030-01-08T10:00",
        window_end="2030-01-08T12:00",
        tz=timezone.utc,
    )
    assert updated.window_start.day == 8
    with pytest.raises(ValidationError):
        slots.update_window(
            s,
            actor=admin,
            interview_id=interview.id,
            slot_id=created.id,
            window_start="2030-01-08T12:00",
            window_end="2030-01-08T10:00",
            tz=timezone.utc,
        )

    chosen = slots.set_evaluators(
        s, actor=admin, interview_id=interview.id, slot_id=created.id, evaluator_ids=[eve.id]
    )
    assert [e.name for e in chosen] == ["Eve"]
    with pytest.raises(ValidationError):
        slots.set_evaluators(
            s, actor=admin, interview_id=interview.id, slot_id=created.id, evaluator_ids=[nina.id]
        )
    assert (
        slots.set_evaluators(
            s, actor=admin, interview_id=interview.id, slot_id=created.id, evaluator_ids=[]
        )
        == []
    )

    slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=created.id)
    with pytest.raises(Conflict):
        slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=created.id)
    with pytest.raises(Conflict):
        slots.update_window(
            s,
            actor=admin,
            interview_id=interview.id,
            slot_id=created.id,
            window_start="2030-01-08T10:00",
            window_end="2030-01-08T12:00",
            tz=timezone.utc,
        )
    with pytest.raises(Conflict):
        slots.set_evaluators(
            s, actor=admin, interview_id=interview.id, slot_id=created.id, evaluator_ids=[eve.id]
        )
    with pytest.raises(NotFound):
        slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=9999)


def test_candidates_see_their_upcoming_interviews(s, org, admin):
    _drive, interview, ian, nina, _eve = setup(s, org, admin)
    created = schedule(s, admin, interview, [ian]).created[0]
    rows = slots.candidate_upcoming(s, ian)
    assert [(r.interview.title, r.drive.name, r.minutes) for r in rows] == [
        ("SDE-1 Round 1", "SDE-1", 15)
    ]
    assert slots.candidate_upcoming(s, nina) == []
    past = datetime(2031, 1, 1, tzinfo=timezone.utc)
    assert slots.candidate_upcoming(s, ian, now=past) == []
    interviews.unpublish(s, actor=admin, interview_id=interview.id)
    assert slots.candidate_upcoming(s, ian) == []
    interviews.publish(s, actor=admin, interview_id=interview.id)
    assert len(slots.candidate_upcoming(s, ian)) == 1
    slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=created.id)
    assert slots.candidate_upcoming(s, ian) == []


def test_evaluators_see_their_assignments(s, org, admin):
    _drive, interview, ian, nina, eve = setup(s, org, admin)
    result = schedule(s, admin, interview, [ian, nina], [eve])
    slots.cancel_slot(
        s, actor=admin, interview_id=interview.id, slot_id=result.created[1].id
    )
    rows = slots.evaluator_assignments(s, eve)
    assert [row.candidate.name for row in rows] == ["Ian"]
    assert slots.evaluator_assignments(s, ian) == []


def test_only_active_people_can_be_assigned(s, org, admin):
    _drive, _interview, ian, nina, eve = setup(s, org, admin)
    assert [u.name for u in slots.assignable_candidates(s, org.id)] == ["Ian", "Nina"]
    assert [u.name for u in slots.assignable_evaluators(s, org.id)] == ["Eve"]
    ian.status = "disabled"
    assert [u.name for u in slots.assignable_candidates(s, org.id)] == ["Nina"]
