from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from parley.db import Database
from parley.db.models import Org, User
from parley.services import users


def test_sqlite_pragmas_are_applied(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'p.db'}")
    with database.engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        assert connection.exec_driver_sql("PRAGMA journal_mode").scalar().lower() == "wal"
    database.dispose()


def test_the_database_directory_is_created(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'nested' / 'deep' / 'p.db'}")
    database.create_all()
    assert (tmp_path / "nested" / "deep" / "p.db").exists()
    database.dispose()


def test_sessions_commit_on_success(db):
    with db.session() as s:
        users.ensure_org(s, "Kept")
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Org)) == 1


def test_sessions_roll_back_on_error(db):
    with pytest.raises(RuntimeError):
        with db.session() as s:
            users.ensure_org(s, "Temporary")
            raise RuntimeError("boom")
    with db.session() as s:
        assert s.scalar(select(func.count()).select_from(Org)) == 0


def test_foreign_keys_are_enforced(db):
    with pytest.raises(IntegrityError):
        with db.session() as s:
            s.add(
                User(
                    org_id=999,
                    email="x@example.com",
                    name="X",
                    role="admin",
                    password_hash="x",
                )
            )


def test_check_constraints_are_enforced(db):
    with pytest.raises(IntegrityError):
        with db.session() as s:
            org = users.ensure_org(s, "Org")
            s.add(
                User(
                    org_id=org.id,
                    email="x@example.com",
                    name="X",
                    role="superuser",
                    password_hash="x",
                )
            )


def test_datetimes_round_trip_as_utc(db):
    when = datetime(2026, 12, 15, 10, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    with db.session() as s:
        org = Org(name="T", slug="t", created_at=when)
        s.add(org)
        s.flush()
        org_id = org.id
    with db.session() as s:
        loaded = s.get(Org, org_id)
        assert loaded.created_at == when
        assert loaded.created_at.utcoffset() == timedelta(0)
