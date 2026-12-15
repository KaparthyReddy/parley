from datetime import timedelta

import pytest

from parley.auth import passwords, sessions
from parley.db import utcnow
from parley.db.models import Org
from parley.services import audit, users
from parley.services.errors import Conflict, Forbidden, NotFound, ValidationError

PASSWORD = "correct-horse-battery"


def make_user(s, org, email="eve@example.com", role="evaluator", name="Eve"):
    return users.create_user(
        s, org_id=org.id, email=email, name=name, role=role, password=PASSWORD
    )


def test_create_user_normalises_input(s, org):
    user = users.create_user(
        s,
        org_id=org.id,
        email="  Jane@Example.COM ",
        name="  Jane   Doe ",
        role="evaluator",
        password=PASSWORD,
    )
    assert user.email == "jane@example.com"
    assert user.name == "Jane Doe"
    assert user.status == "active"
    assert user.password_hash != PASSWORD


def test_duplicate_email_is_rejected(s, org, admin):
    with pytest.raises(Conflict):
        make_user(s, org, email="ADMIN@example.com")


def test_invalid_input_is_rejected(s, org):
    for kwargs in (
        dict(email="not-an-email", name="A", role="admin", password=PASSWORD),
        dict(email="a@example.com", name="A", role="owner", password=PASSWORD),
        dict(email="a@example.com", name="A", role="admin", password="short"),
        dict(email="a@example.com", name="   ", role="admin", password=PASSWORD),
    ):
        with pytest.raises(ValidationError):
            users.create_user(s, org_id=org.id, **kwargs)


def test_authenticate_success_records_the_login(s, admin):
    result = users.authenticate(s, "admin@example.com", PASSWORD, ip="1.1.1.1")
    assert result.ok and result.user.id == admin.id
    assert admin.last_login_at is not None


def test_wrong_password_and_unknown_email_look_identical(s, admin):
    wrong = users.authenticate(s, "admin@example.com", "wrong-password-123")
    unknown = users.authenticate(s, "nobody@example.com", "wrong-password-123")
    assert (wrong.ok, wrong.reason, wrong.user) == (False, "invalid", None)
    assert (unknown.ok, unknown.reason, unknown.user) == (False, "invalid", None)


def test_repeated_failures_lock_the_account(s, admin):
    for _ in range(5):
        users.authenticate(s, "admin@example.com", "wrong-password-123")
    result = users.authenticate(s, "admin@example.com", PASSWORD)
    assert (result.ok, result.reason) == (False, "limited")


def test_the_lock_expires(s, admin):
    now = utcnow()
    for _ in range(5):
        users.authenticate(s, "admin@example.com", "wrong-password-123", now=now)
    later = now + timedelta(minutes=16)
    assert users.authenticate(s, "admin@example.com", PASSWORD, now=later).ok


def test_one_address_cannot_guess_across_many_accounts(s, admin):
    for index in range(20):
        users.authenticate(s, f"user{index}@example.com", "x" * 12, ip="9.9.9.9")
    result = users.authenticate(s, "admin@example.com", PASSWORD, ip="9.9.9.9")
    assert (result.ok, result.reason) == (False, "limited")
    assert users.authenticate(s, "admin@example.com", PASSWORD, ip="8.8.8.8").ok


def test_a_disabled_account_is_only_revealed_to_the_right_password(s, org, admin):
    other = make_user(s, org)
    users.set_status(s, actor=admin, user_id=other.id, status="disabled")
    wrong = users.authenticate(s, "eve@example.com", "wrong-password-123")
    right = users.authenticate(s, "eve@example.com", PASSWORD)
    assert wrong.reason == "invalid"
    assert (right.ok, right.reason) == (False, "disabled")


def test_login_upgrades_old_hashes(s, org):
    user = make_user(s, org)
    user.password_hash = passwords.hash_password(
        PASSWORD, n=passwords.SCRYPT_N // 2
    )
    assert passwords.needs_rehash(user.password_hash)
    assert users.authenticate(s, "eve@example.com", PASSWORD).ok
    assert not passwords.needs_rehash(user.password_hash)


def test_change_password_flow(s, admin):
    keep, keep_raw = sessions.create_session(s, admin)
    other, other_raw = sessions.create_session(s, admin)
    with pytest.raises(ValidationError):
        users.change_password(s, admin, current="not-the-password", new="another-long-pass")
    with pytest.raises(ValidationError):
        users.change_password(s, admin, current=PASSWORD, new="short")
    with pytest.raises(ValidationError):
        users.change_password(s, admin, current=PASSWORD, new=PASSWORD)
    users.change_password(
        s, admin, current=PASSWORD, new="another-long-pass", keep_session_id=keep.id
    )
    assert users.authenticate(s, "admin@example.com", "another-long-pass").ok
    assert not users.authenticate(s, "admin@example.com", PASSWORD).ok
    assert sessions.resolve(s, keep_raw) is not None
    assert sessions.resolve(s, other_raw) is None


def test_set_status_rules(s, org, admin):
    other = make_user(s, org)
    row, raw = sessions.create_session(s, other)
    disabled = users.set_status(s, actor=admin, user_id=other.id, status="disabled")
    assert disabled.status == "disabled"
    assert sessions.resolve(s, raw) is None
    users.set_status(s, actor=admin, user_id=other.id, status="active")
    assert other.status == "active"
    with pytest.raises(Forbidden):
        users.set_status(s, actor=admin, user_id=admin.id, status="disabled")
    with pytest.raises(Forbidden):
        users.set_status(s, actor=other, user_id=admin.id, status="disabled")
    with pytest.raises(NotFound):
        users.set_status(s, actor=admin, user_id=9999, status="disabled")
    with pytest.raises(ValidationError):
        users.set_status(s, actor=admin, user_id=other.id, status="banned")


def test_other_organisations_are_invisible(s, org, admin):
    other_org = Org(name="Other", slug="other")
    s.add(other_org)
    s.flush()
    stranger = users.create_user(
        s,
        org_id=other_org.id,
        email="stranger@example.com",
        name="Stranger",
        role="evaluator",
        password=PASSWORD,
    )
    with pytest.raises(NotFound):
        users.set_status(s, actor=admin, user_id=stranger.id, status="disabled")
    assert stranger.id not in [u.id for u in users.list_users(s, org.id)]


def test_listing_and_counts(s, org, admin):
    make_user(s, org, "a@example.com", "interviewee", "Ann")
    make_user(s, org, "b@example.com", "interviewee", "Bob")
    assert users.role_counts(s, org.id) == {
        "admin": 1,
        "evaluator": 0,
        "interviewee": 2,
    }
    assert [u.name for u in users.list_users(s, org.id, role="interviewee")] == [
        "Ann",
        "Bob",
    ]
    assert [u.name for u in users.list_users(s, org.id, search="bob")] == ["Bob"]


def test_important_actions_are_audited(s, org, admin):
    users.authenticate(s, "admin@example.com", "wrong-password-123", ip="1.1.1.1")
    users.authenticate(s, "admin@example.com", PASSWORD, ip="1.1.1.1")
    actions = [entry.action for entry in audit.recent(s, org.id)]
    assert {"user.created", "login.failed", "login.succeeded"} <= set(actions)
