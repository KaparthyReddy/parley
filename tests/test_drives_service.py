from datetime import timezone

import pytest

from parley.db.models import Org
from parley.services import drives, slots
from parley.services.errors import Conflict, Forbidden, NotFound, ValidationError
from tests.helpers import (
    drive_args,
    make_drive,
    make_interview,
    make_user,
    published_interview,
)


def test_create_and_normalise(s, admin):
    drive = make_drive(s, admin, name="  SDE-1  ", notes="  hello ")
    assert drive.name == "SDE-1"
    assert drive.notes == "hello"
    assert drive.default_duration_minutes == 15
    assert drive.org_id == admin.org_id


def test_validation(s, admin):
    for bad in (
        drive_args(kind="weekly"),
        drive_args(starts_on="2030-01-09", ends_on="2030-01-07"),
        drive_args(default_duration="0"),
        drive_args(name="  "),
        drive_args(starts_on=""),
    ):
        with pytest.raises(ValidationError):
            drives.create_drive(s, actor=admin, **bad)


def test_duplicate_names_are_rejected_ignoring_case(s, admin):
    make_drive(s, admin, name="SDE-1")
    with pytest.raises(Conflict):
        make_drive(s, admin, name="sde-1")


def test_only_admins_can_manage(s, org, admin):
    evaluator = make_user(s, org, "eve@example.com", "evaluator")
    with pytest.raises(Forbidden):
        drives.create_drive(s, actor=evaluator, **drive_args())


def test_other_organisations_cannot_see_a_drive(s, admin):
    drive = make_drive(s, admin)
    other = Org(name="Other", slug="other")
    s.add(other)
    s.flush()
    with pytest.raises(NotFound):
        drives.get_drive(s, other.id, drive.id)


def test_update_and_list_counts(s, org, admin):
    drive = make_drive(s, admin)
    make_interview(s, admin, drive)
    updated = drives.update_drive(
        s,
        actor=admin,
        drive_id=drive.id,
        tz=timezone.utc,
        **drive_args(name="SDE-1 (Jan)", ends_on="2030-01-12", default_duration=""),
    )
    assert updated.name == "SDE-1 (Jan)"
    assert updated.default_duration_minutes is None
    rows = drives.list_drives(s, org.id)
    assert [(row.drive.name, row.interviews) for row in rows] == [("SDE-1 (Jan)", 1)]


def test_narrowing_dates_is_blocked_by_day_scoped_interviews(s, admin):
    drive = make_drive(s, admin)
    make_interview(s, admin, drive, scope="day", day="2030-01-09")
    with pytest.raises(ValidationError):
        drives.update_drive(
            s,
            actor=admin,
            drive_id=drive.id,
            tz=timezone.utc,
            **drive_args(ends_on="2030-01-08"),
        )


def test_narrowing_dates_is_blocked_by_scheduled_slots(s, org, admin):
    drive = make_drive(s, admin)
    interview = published_interview(s, admin, drive)
    candidate = make_user(s, org, "ian@example.com", "interviewee")
    slots.create_slots(
        s,
        actor=admin,
        interview_id=interview.id,
        candidate_ids=[candidate.id],
        window_start="2030-01-09T09:00",
        window_end="2030-01-09T17:00",
        tz=timezone.utc,
    )
    with pytest.raises(ValidationError):
        drives.update_drive(
            s,
            actor=admin,
            drive_id=drive.id,
            tz=timezone.utc,
            **drive_args(ends_on="2030-01-08"),
        )


def test_delete_rules(s, admin):
    empty = make_drive(s, admin, name="Empty")
    full = make_drive(s, admin, name="Full")
    make_interview(s, admin, full)
    drives.delete_drive(s, actor=admin, drive_id=empty.id)
    with pytest.raises(NotFound):
        drives.get_drive(s, admin.org_id, empty.id)
    with pytest.raises(Conflict):
        drives.delete_drive(s, actor=admin, drive_id=full.id)
