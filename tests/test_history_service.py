from datetime import datetime, timedelta, timezone

from parley.services import attempts, history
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
    return drive, interview, ian, slot


def test_unattended_past_slots_become_missed(s, org, admin):
    _drive, _interview, _ian, slot = setup(s, org, admin)
    assert history.sweep_missed(s, END - timedelta(hours=1)) == 0
    assert slot.status == "scheduled"
    assert history.sweep_missed(s, END + timedelta(hours=1)) == 1
    assert slot.status == "missed"
    assert history.sweep_missed(s, END + timedelta(hours=2)) == 0


def test_slots_with_a_fresh_open_attempt_are_not_missed(s, org, admin):
    _drive, _interview, ian, slot = setup(s, org, admin)
    attempt = attempts.start_attempt(
        s, user=ian, slot_id=slot.id, consent=True, now=OPEN
    )
    attempts.begin(s, attempt.id, now=END - timedelta(minutes=30))
    assert history.sweep_missed(s, END + timedelta(hours=1)) == 0
    assert slot.status == "scheduled"
    assert attempt.ended_at is None


def test_stale_attempts_are_closed_and_the_slot_then_missed(s, org, admin):
    _drive, _interview, ian, slot = setup(s, org, admin)
    attempt = attempts.start_attempt(
        s, user=ian, slot_id=slot.id, consent=True, now=OPEN
    )
    attempts.begin(s, attempt.id, now=OPEN)
    assert history.sweep_missed(s, OPEN + timedelta(hours=8)) == 1
    assert attempt.end_reason == "disconnected"
    assert slot.status == "missed"


def test_upcoming_items_carry_join_state_and_open_attempts(s, org, admin):
    _drive, _interview, ian, slot = setup(s, org, admin)
    early = history.upcoming_items(s, ian, now=START - timedelta(minutes=10))
    assert [(i.interview.title, i.info.state, i.attempt) for i in early] == [
        ("SDE-1 Round 1", "check", None)
    ]
    open_items = history.upcoming_items(s, ian, now=OPEN)
    assert open_items[0].info.state == "open"
    assert open_items[0].minutes == 15
    attempt = attempts.start_attempt(
        s, user=ian, slot_id=slot.id, consent=True, now=OPEN
    )
    assert history.upcoming_items(s, ian, now=OPEN)[0].attempt.id == attempt.id
    attempts.begin(s, attempt.id, now=OPEN)
    attempts.finish(s, attempt.id, "completed", now=OPEN)
    assert history.upcoming_items(s, ian, now=OPEN) == []


def test_history_rows_label_every_status(s, org, admin):
    drive, _first, ian, first_slot = setup(s, org, admin)
    plans = {
        "Completed round": ("completed", "2030-01-07T09:00", "2030-01-07T10:00"),
        "Missed round": ("missed", "2030-01-08T09:00", "2030-01-08T10:00"),
        "Cancelled round": ("cancelled", "2030-01-09T09:00", "2030-01-09T10:00"),
    }
    first_slot.status = "completed"
    slot_for = {"Completed round": first_slot}
    for title, (status, start, end) in plans.items():
        if title == "Completed round":
            continue
        interview = published_interview(s, admin, drive, title=title)
        slot = schedule_candidate(s, admin, interview, ian, start, end)
        slot.status = status
        slot_for[title] = slot
    upcoming = published_interview(s, admin, drive, title="Upcoming round")
    schedule_candidate(s, admin, upcoming, ian, "2030-01-09T11:00", "2030-01-09T12:00")

    rows = history.history_rows(s, ian, now=OPEN)
    summary = {
        row.interview.title: (row.status, row.result, row.tone) for row in rows
    }
    assert summary["SDE-1 Round 1"] == ("Completed", "Awaiting result", "ok")
    assert summary["Missed round"] == ("Missed", "-", "off")
    assert summary["Cancelled round"] == ("Cancelled", "-", "off")
    assert summary["Upcoming round"] == ("Upcoming", "-", "")
    starts = [row.slot.window_start for row in rows]
    assert starts == sorted(starts, reverse=True)
