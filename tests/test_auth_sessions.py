from datetime import timedelta

from parley.auth import sessions
from parley.auth.tokens import hash_token
from parley.db import utcnow
from parley.db.models import AuthSession
from parley.services import users

PASSWORD = "correct-horse-battery"


def test_create_and_resolve(s, admin):
    row, raw = sessions.create_session(s, admin, ip="1.2.3.4", user_agent="pytest")
    found = sessions.resolve(s, raw)
    assert found is not None
    assert found[1].id == admin.id
    assert found[0].csrf_token


def test_raw_token_is_never_stored(s, admin):
    row, raw = sessions.create_session(s, admin)
    assert row.token_hash == hash_token(raw)
    assert raw not in (row.token_hash, row.csrf_token)


def test_unknown_or_empty_tokens_resolve_to_nothing(s):
    assert sessions.resolve(s, "nope") is None
    assert sessions.resolve(s, "") is None
    assert sessions.resolve(s, None) is None


def test_expired_sessions_are_rejected_and_purged(s, admin):
    now = utcnow()
    row, raw = sessions.create_session(s, admin, days=1, now=now)
    assert sessions.resolve(s, raw, now=now + timedelta(days=2)) is None
    assert s.get(AuthSession, row.id) is None


def test_activity_extends_the_session(s, admin):
    now = utcnow()
    row, raw = sessions.create_session(s, admin, days=7, now=now)
    later = now + timedelta(days=3)
    assert sessions.resolve(s, raw, days=7, now=later) is not None
    assert row.expires_at >= later + timedelta(days=6, hours=23)


def test_sessions_have_an_absolute_lifetime(s, admin):
    now = utcnow()
    row, raw = sessions.create_session(s, admin, days=7, now=now)
    for day in (5, 10, 15, 20, 25):
        assert sessions.resolve(s, raw, days=7, now=now + timedelta(days=day))
    assert row.expires_at == row.created_at + timedelta(days=30)
    assert sessions.resolve(s, raw, days=7, now=now + timedelta(days=31)) is None


def test_disabled_users_cannot_resolve(s, org, admin):
    other = users.create_user(
        s,
        org_id=org.id,
        email="eve@example.com",
        name="Eve",
        role="evaluator",
        password=PASSWORD,
    )
    row, raw = sessions.create_session(s, other)
    other.status = "disabled"
    assert sessions.resolve(s, raw) is None


def test_revoke(s, admin):
    row, raw = sessions.create_session(s, admin)
    assert sessions.revoke(s, raw) is True
    assert sessions.resolve(s, raw) is None
    assert sessions.revoke(s, raw) is False


def test_revoke_all_can_keep_the_current_session(s, admin):
    keep, keep_raw = sessions.create_session(s, admin)
    drop, drop_raw = sessions.create_session(s, admin)
    assert sessions.revoke_all(s, admin.id, except_id=keep.id) == 1
    assert sessions.resolve(s, keep_raw) is not None
    assert sessions.resolve(s, drop_raw) is None


def test_purge_expired(s, admin):
    now = utcnow()
    sessions.create_session(s, admin, days=1, now=now)
    sessions.create_session(s, admin, days=10, now=now)
    assert sessions.purge_expired(s, now=now + timedelta(days=2)) == 1
