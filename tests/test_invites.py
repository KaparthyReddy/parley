from datetime import timedelta

import pytest

from parley.auth.tokens import hash_token
from parley.db import utcnow
from parley.services import invites, users
from parley.services.errors import Conflict, Forbidden, NotFound, ValidationError

PASSWORD = "correct-horse-battery"


def invite_eve(s, org, admin, **kwargs):
    defaults = dict(
        org_id=org.id,
        actor=admin,
        email="Eve@Example.com",
        name="Eve",
        role="evaluator",
    )
    defaults.update(kwargs)
    return invites.create_invite(s, **defaults)


def test_invite_to_account_flow(s, org, admin):
    invite, raw = invite_eve(s, org, admin)
    assert invite.token_hash == hash_token(raw)
    assert raw != invite.token_hash
    assert invites.find_valid(s, raw).id == invite.id
    user = invites.accept(s, raw, password=PASSWORD)
    assert (user.email, user.role, user.name) == ("eve@example.com", "evaluator", "Eve")
    assert invites.find_valid(s, raw) is None
    with pytest.raises(NotFound):
        invites.accept(s, raw, password=PASSWORD)


def test_invitee_can_choose_their_display_name(s, org, admin):
    invite, raw = invite_eve(s, org, admin)
    user = invites.accept(s, raw, password=PASSWORD, name="Eve Adams")
    assert user.name == "Eve Adams"


def test_only_admins_can_invite(s, org, admin):
    evaluator = users.create_user(
        s,
        org_id=org.id,
        email="ev@example.com",
        name="Ev",
        role="evaluator",
        password=PASSWORD,
    )
    with pytest.raises(Forbidden):
        invite_eve(s, org, evaluator)


def test_existing_users_cannot_be_invited(s, org, admin):
    with pytest.raises(Conflict):
        invite_eve(s, org, admin, email="admin@example.com")


def test_invalid_invite_details_are_rejected(s, org, admin):
    with pytest.raises(ValidationError):
        invite_eve(s, org, admin, email="nope")
    with pytest.raises(ValidationError):
        invite_eve(s, org, admin, role="owner")


def test_a_newer_invite_replaces_the_older_one(s, org, admin):
    _first, first_raw = invite_eve(s, org, admin)
    _second, second_raw = invite_eve(s, org, admin)
    assert invites.find_valid(s, first_raw) is None
    assert invites.find_valid(s, second_raw) is not None


def test_invitations_expire(s, org, admin):
    now = utcnow()
    _invite, raw = invite_eve(s, org, admin, days=1, now=now)
    assert invites.find_valid(s, raw, now=now + timedelta(hours=23)) is not None
    assert invites.find_valid(s, raw, now=now + timedelta(days=2)) is None
    with pytest.raises(NotFound):
        invites.accept(s, raw, password=PASSWORD, now=now + timedelta(days=2))


def test_revoking_an_invitation(s, org, admin):
    invite, raw = invite_eve(s, org, admin)
    invites.revoke(s, actor=admin, invite_id=invite.id)
    assert invites.find_valid(s, raw) is None
    with pytest.raises(NotFound):
        invites.revoke(s, actor=admin, invite_id=invite.id)


def test_regenerating_replaces_the_link(s, org, admin):
    now = utcnow()
    invite, old_raw = invite_eve(s, org, admin, days=1, now=now)
    same, new_raw = invites.regenerate(
        s, actor=admin, invite_id=invite.id, days=5, now=now
    )
    assert same.id == invite.id
    assert invites.find_valid(s, old_raw, now=now) is None
    assert invites.find_valid(s, new_raw, now=now) is not None
    assert invite.expires_at == now + timedelta(days=5)


def test_accepted_invitations_cannot_be_regenerated(s, org, admin):
    invite, raw = invite_eve(s, org, admin)
    invites.accept(s, raw, password=PASSWORD)
    with pytest.raises(NotFound):
        invites.regenerate(s, actor=admin, invite_id=invite.id)


def test_a_weak_password_keeps_the_invitation_usable(s, org, admin):
    _invite, raw = invite_eve(s, org, admin)
    with pytest.raises(ValidationError):
        invites.accept(s, raw, password="short")
    assert invites.find_valid(s, raw) is not None
    assert users.get_by_email(s, "eve@example.com") is None


def test_pending_listing(s, org, admin):
    invite, raw = invite_eve(s, org, admin)
    assert [i.email for i in invites.list_invites(s, org.id)] == ["eve@example.com"]
    invites.accept(s, raw, password=PASSWORD)
    assert invites.list_invites(s, org.id) == []
    assert len(invites.list_invites(s, org.id, pending_only=False)) == 1


def test_invite_url():
    assert invites.invite_url("http://x.test/", "abc") == "http://x.test/invite/abc"
