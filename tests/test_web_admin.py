import re

from sqlalchemy import select

from parley.db.models import Invite
from parley.services import users
from tests.conftest import PASSWORD

LINK = re.compile(r'value="(http[^"]*/invite/[^"]+)"')


def make_invite(web, **overrides):
    data = {
        "email": "nina@example.com",
        "name": "Nina",
        "role": "interviewee",
        "days": "7",
    }
    data.update(overrides)
    response = web.post("/admin/people/invite", data)
    match = LINK.search(response.text)
    return response, (match.group(1) if match else None)


def path_of(link: str) -> str:
    return "/invite/" + link.rsplit("/invite/", 1)[1]


def user_id(web, email: str) -> int:
    with web.app.state.db.session() as session:
        return users.get_by_email(session, email).id


def test_an_invitation_becomes_a_working_account(web):
    web.login()
    response, link = make_invite(web)
    assert response.status_code == 200
    assert link
    assert "shown only once" in response.text.lower()

    path = path_of(link)
    invitee = web.new_client()
    page = invitee.get(path)
    assert page.status_code == 200
    assert "nina@example.com" in page.text
    token = invitee.cookies.get("parley_csrf")
    done = invitee.post(
        path,
        data={"name": "Nina K", "password": PASSWORD, "confirm": PASSWORD, "csrf": token},
        follow_redirects=False,
    )
    assert done.status_code == 303
    assert done.headers["location"] == "/home"
    assert invitee.get("/home").status_code == 200
    assert invitee.get(path).status_code == 404

    with web.app.state.db.session() as session:
        created = users.get_by_email(session, "nina@example.com")
        assert (created.name, created.role) == ("Nina K", "interviewee")


def test_bad_invitation_attempts_are_explained_and_keep_the_link_usable(web):
    web.login()
    _response, link = make_invite(web)
    path = path_of(link)
    invitee = web.new_client()
    invitee.get(path)
    token = invitee.cookies.get("parley_csrf")

    weak = invitee.post(
        path,
        data={"name": "Nina", "password": "short", "confirm": "short", "csrf": token},
        follow_redirects=False,
    )
    assert weak.status_code == 400
    assert "at least 10 characters" in weak.text.lower()

    mismatch = invitee.post(
        path,
        data={"name": "Nina", "password": PASSWORD, "confirm": PASSWORD + "x", "csrf": token},
        follow_redirects=False,
    )
    assert mismatch.status_code == 400
    assert "do not match" in mismatch.text.lower()

    forged = invitee.post(
        path,
        data={"name": "Nina", "password": PASSWORD, "confirm": PASSWORD, "csrf": "forged"},
        follow_redirects=False,
    )
    assert forged.status_code == 403
    assert invitee.get(path).status_code == 200


def test_unknown_invitation_links_are_rejected(web):
    response = web.client.get("/invite/not-a-real-token")
    assert response.status_code == 404
    assert "invalid or has expired" in response.text


def test_people_page_lists_and_filters(web):
    web.login()
    everyone = web.client.get("/admin/people").text
    assert "eve@example.com" in everyone and "ian@example.com" in everyone
    evaluators = web.client.get("/admin/people?role=evaluator").text
    assert "eve@example.com" in evaluators and "ian@example.com" not in evaluators
    searched = web.client.get("/admin/people?q=ian").text
    assert "ian@example.com" in searched and "eve@example.com" not in searched


def test_admins_can_disable_and_enable_users(web):
    web.login()
    ian = user_id(web, "ian@example.com")
    disabled = web.post(f"/admin/people/{ian}/status", {"status": "disabled"})
    assert disabled.status_code == 303
    assert disabled.headers["location"] == "/admin/people?ok=disabled"
    other = web.new_client()
    assert web.login(client=other, email="ian@example.com").status_code == 403
    enabled = web.post(f"/admin/people/{ian}/status", {"status": "active"})
    assert enabled.headers["location"] == "/admin/people?ok=enabled"
    assert web.login(client=other, email="ian@example.com").status_code == 303


def test_disabling_a_user_ends_their_sessions(web):
    ian_client = web.new_client()
    web.login(client=ian_client, email="ian@example.com")
    assert ian_client.get("/home").status_code == 200
    web.login()
    web.post(f"/admin/people/{user_id(web, 'ian@example.com')}/status", {"status": "disabled"})
    assert ian_client.get("/home", follow_redirects=False).status_code == 303


def test_admins_cannot_disable_themselves(web):
    web.login()
    response = web.post(
        f"/admin/people/{user_id(web, 'admin@example.com')}/status",
        {"status": "disabled"},
    )
    assert response.status_code == 400
    assert "cannot change your own status" in response.text.lower()


def test_only_admins_with_a_valid_token_can_change_things(web):
    web.login(email="eve@example.com")
    response = web.client.post(
        "/admin/people/invite",
        data={"email": "x@example.com", "name": "X", "role": "interviewee", "csrf": "x"},
        follow_redirects=False,
    )
    assert response.status_code == 403
    web.client.cookies.clear()
    web.login()
    forged = web.client.post(
        "/admin/people/invite",
        data={"email": "x@example.com", "name": "X", "role": "interviewee", "csrf": "forged"},
        follow_redirects=False,
    )
    assert forged.status_code == 403


def test_invalid_invitations_show_the_reason(web):
    web.login()
    bad_email = web.post(
        "/admin/people/invite",
        {"email": "nope", "name": "X", "role": "interviewee", "days": "7"},
    )
    assert bad_email.status_code == 400
    assert "valid email" in bad_email.text.lower()
    existing = web.post(
        "/admin/people/invite",
        {"email": "eve@example.com", "name": "Eve", "role": "evaluator", "days": "7"},
    )
    assert existing.status_code == 400
    assert "already exists" in existing.text.lower()


def test_invitations_can_be_regenerated_and_revoked(web):
    web.login()
    _response, first = make_invite(web)
    with web.app.state.db.session() as session:
        invite_id = session.scalar(select(Invite.id))
    invitee = web.new_client()

    regenerated = web.post(f"/admin/invites/{invite_id}/regenerate")
    second = LINK.search(regenerated.text).group(1)
    assert second != first
    assert invitee.get(path_of(first)).status_code == 404
    assert invitee.get(path_of(second)).status_code == 200

    revoked = web.post(f"/admin/invites/{invite_id}/revoke")
    assert revoked.status_code == 303
    assert revoked.headers["location"] == "/admin/people?ok=revoked"
    assert invitee.get(path_of(second)).status_code == 404
    assert web.post(f"/admin/invites/{invite_id}/revoke").status_code == 400


def test_the_audit_log_page(web):
    web.login()
    page = web.client.get("/admin/audit")
    assert page.status_code == 200
    assert "login.succeeded" in page.text
    filtered = web.client.get("/admin/audit?prefix=user")
    assert "user.created" in filtered.text
    assert "login.succeeded" not in filtered.text
    assert web.client.get("/admin/audit?page=abc").status_code == 200
    assert web.client.get("/admin/audit?page=999").status_code == 200
    assert web.client.get("/admin/audit?prefix=unknown").status_code == 200


def test_the_dashboard_shows_counts_and_activity(web):
    web.login()
    page = web.client.get("/admin").text
    assert "Recent activity" in page
    assert "Evaluators" in page
    assert "Open interview room" in page


def test_the_audit_log_is_for_admins_only(web):
    web.login(email="eve@example.com")
    assert web.client.get("/admin/audit").status_code == 403
