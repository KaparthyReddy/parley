from datetime import datetime, timedelta, timezone

import pytest

from parley.services import attempts, consents, interviews, slots
from parley.services.errors import Conflict, NotFound, ValidationError
from tests.helpers import make_drive, make_user, published_interview, schedule_candidate

UTC = timezone.utc
START = datetime(2030, 1, 7, 9, 0, tzinfo=UTC)
END = datetime(2030, 1, 7, 17, 0, tzinfo=UTC)
OPEN = datetime(2030, 1, 7, 10, 0, tzinfo=UTC)


def setup(s, org, admin):
    drive = make_drive(s, admin)
    interview = published_interview(s, admin, drive)
    ian = make_user(s, org, "ian@example.com", "interviewee", "Ian")
    slot = schedule_candidate(
        s, admin, interview, ian, "2030-01-07T09:00", "2030-01-07T17:00"
    )
    return interview, ian, slot


def start(s, ian, slot, consent=True, now=OPEN, live=frozenset()):
    return attempts.start_attempt(
        s, user=ian, slot_id=slot.id, consent=consent, now=now, live=live
    )


def test_join_windows(s, org, admin):
    _interview, _ian, slot = setup(s, org, admin)
    assert attempts.join_info(slot, START - timedelta(minutes=16)).state == "early"
    check = attempts.join_info(slot, START - timedelta(minutes=10))
    assert (check.state, check.can_check, check.can_start) == ("check", True, False)
    open_ = attempts.join_info(slot, OPEN)
    assert (open_.state, open_.can_check, open_.can_start) == ("open", True, True)
    assert attempts.join_info(slot, END + timedelta(minutes=1)).state == "closed"


def test_consent_is_asked_for_once(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    with pytest.raises(ValidationError):
        start(s, ian, slot, consent=False)
    assert not consents.has_consent(s, ian.id)
    first = start(s, ian, slot)
    assert consents.has_consent(s, ian.id)
    assert first.started_at is None
    resumed = start(s, ian, slot, consent=False)
    assert resumed.id == first.id


def test_consent_record_is_idempotent(s, org, admin):
    _interview, ian, _slot = setup(s, org, admin)
    first = consents.record(s, ian, now=OPEN)
    second = consents.record(s, ian, now=OPEN + timedelta(days=1))
    assert first.id == second.id
    assert consents.accepted_at(s, ian.id) == OPEN


def test_cannot_start_outside_the_window(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    with pytest.raises(Conflict) as early:
        start(s, ian, slot, now=START - timedelta(minutes=5))
    assert "not open yet" in early.value.message
    with pytest.raises(Conflict) as late:
        start(s, ian, slot, now=END + timedelta(minutes=1))
    assert "closed" in late.value.message


def test_slots_belong_to_their_candidate(s, org, admin):
    _interview, _ian, slot = setup(s, org, admin)
    other = make_user(s, org, "nina@example.com", "interviewee", "Nina")
    with pytest.raises(NotFound):
        start(s, other, slot)
    with pytest.raises(NotFound):
        attempts.load(s, other, slot.id)


def test_completing_an_attempt_completes_the_slot(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    attempt = start(s, ian, slot)
    attempts.begin(s, attempt.id, now=OPEN)
    assert attempt.started_at == OPEN
    attempts.finish(s, attempt.id, "completed", now=OPEN + timedelta(minutes=10))
    assert attempt.end_reason == "completed"
    assert attempt.ended_at is not None
    assert slot.status == "completed"
    with pytest.raises(Conflict) as caught:
        start(s, ian, slot)
    assert "already completed" in caught.value.message


def test_finishing_twice_keeps_the_first_reason(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    attempt = start(s, ian, slot)
    attempts.begin(s, attempt.id, now=OPEN)
    attempts.finish(s, attempt.id, "ended_by_candidate", now=OPEN)
    attempts.finish(s, attempt.id, "completed", now=OPEN + timedelta(minutes=1))
    assert attempt.end_reason == "ended_by_candidate"


def test_dropped_connections_allow_new_attempts_until_the_limit(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    ids = []
    for number in range(attempts.MAX_ATTEMPTS):
        attempt = start(s, ian, slot)
        ids.append(attempt.id)
        attempts.begin(s, attempt.id, now=OPEN)
        attempts.finish(s, attempt.id, "disconnected", now=OPEN + timedelta(minutes=1))
        if number < attempts.MAX_ATTEMPTS - 1:
            assert slot.status == "scheduled"
    assert len(set(ids)) == attempts.MAX_ATTEMPTS
    assert slot.status == "completed"
    with pytest.raises(Conflict) as caught:
        start(s, ian, slot)
    assert "no attempts left" in caught.value.message


def test_a_stale_started_attempt_is_closed_when_the_candidate_returns(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    first = start(s, ian, slot)
    attempts.begin(s, first.id, now=OPEN)
    second = start(s, ian, slot, now=OPEN + timedelta(minutes=30))
    assert second.id != first.id
    assert first.end_reason == "disconnected"
    assert slot.status == "scheduled"


def test_an_attempt_open_in_another_window_blocks_a_new_one(s, org, admin):
    _interview, ian, slot = setup(s, org, admin)
    first = start(s, ian, slot)
    attempts.begin(s, first.id, now=OPEN)
    with pytest.raises(Conflict) as caught:
        start(s, ian, slot, live=frozenset({first.id}))
    assert "another window" in caught.value.message


def test_unpublished_and_cancelled_interviews_cannot_be_started(s, org, admin):
    interview, ian, slot = setup(s, org, admin)
    interviews.unpublish(s, actor=admin, interview_id=interview.id)
    with pytest.raises(Conflict) as unavailable:
        start(s, ian, slot)
    assert "not available" in unavailable.value.message
    interviews.publish(s, actor=admin, interview_id=interview.id)
    slots.cancel_slot(s, actor=admin, interview_id=interview.id, slot_id=slot.id)
    with pytest.raises(Conflict) as cancelled:
        start(s, ian, slot)
    assert "cancelled" in cancelled.value.message


def test_validate_checks_ownership_state_and_window(s, org, admin):
    interview, ian, slot = setup(s, org, admin)
    other = make_user(s, org, "nina@example.com", "interviewee", "Nina")
    attempt = start(s, ian, slot)
    found = attempts.validate(s, user_id=ian.id, attempt_id=attempt.id, now=OPEN)
    assert found[0].id == attempt.id
    assert found[2].id == interview.id
    with pytest.raises(NotFound):
        attempts.validate(s, user_id=other.id, attempt_id=attempt.id, now=OPEN)
    with pytest.raises(Conflict):
        attempts.validate(
            s,
            user_id=ian.id,
            attempt_id=attempt.id,
            now=END + timedelta(hours=1),
        )
    attempts.begin(s, attempt.id, now=OPEN)
    assert attempts.validate(
        s, user_id=ian.id, attempt_id=attempt.id, now=END + timedelta(hours=1)
    )
    with pytest.raises(Conflict):
        attempts.validate(
            s,
            user_id=ian.id,
            attempt_id=attempt.id,
            now=OPEN,
            live=frozenset({attempt.id}),
        )
    attempts.finish(s, attempt.id, "completed", now=OPEN)
    with pytest.raises(NotFound):
        attempts.validate(s, user_id=ian.id, attempt_id=attempt.id, now=OPEN)


def test_end_reason_mapping():
    reason = attempts.end_reason
    assert reason(terminated=True, finished=True, time_up=False, stop_requested=True) == "terminated"
    assert reason(terminated=False, finished=True, time_up=True, stop_requested=False) == "time_up"
    assert reason(terminated=False, finished=True, time_up=False, stop_requested=True) == "completed"
    assert reason(terminated=False, finished=False, time_up=False, stop_requested=True) == "ended_by_candidate"
    assert reason(terminated=False, finished=False, time_up=False, stop_requested=False) == "disconnected"
