import dataclasses

import pytest
from fastapi.testclient import TestClient

from parley.config import load_settings
from parley.main import create_app
from parley.services import users
from tests.conftest import PASSWORD, web_settings


def session_cookie_header(response):
    for header in response.headers.get_list("set-cookie"):
        if header.startswith("parley_session="):
            return header
    return None


def test_anonymous_visitors_are_sent_to_the_login_page(web):
    response = web.client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_login_page_has_a_csrf_field_and_security_headers(web):
    response = web.client.get("/login")
    assert response.status_code == 200
    assert 'name="csrf"' in response.text
    assert web.client.cookies.get("parley_csrf")
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "email, home",
    [
        ("admin@example.com", "/admin"),
        ("eve@example.com", "/evaluator"),
        ("ian@example.com", "/home"),
    ],
)
def test_each_role_lands_on_its_own_home(web, email, home):
    response = web.login(email=email)
    assert response.status_code == 303
    assert response.headers["location"] == home
    assert web.client.get(home).status_code == 200


def test_the_session_cookie_is_hardened(web):
    header = session_cookie_header(web.login()).lower()
    assert "httponly" in header
    assert "samesite=lax" in header
    assert "path=/" in header
    assert "; secure" not in header


def test_cookies_are_secure_when_configured(tmp_path):
    settings = web_settings(tmp_path, ) if False else dataclasses.replace(
        load_settings(),
        cookie_secure=True,
        database_url=f"sqlite:///{tmp_path / 'secure.db'}",
    )
    app = create_app(mock=True, settings=settings)
    with TestClient(app) as client:
        response = client.get("/login")
        headers = response.headers.get_list("set-cookie")
        assert any("; secure" in h.lower() for h in headers)
        assert "strict-transport-security" in response.headers


def test_a_wrong_password_is_rejected_without_a_session(web):
    response = web.login(password="wrong-password-123")
    assert response.status_code == 401
    assert "Invalid email or password." in response.text
    assert session_cookie_header(response) is None
    assert web.client.get("/admin", follow_redirects=False).status_code == 303


def test_login_requires_the_csrf_token(web):
    web.client.get("/login")
    forged = web.client.post(
        "/login",
        data={"email": "admin@example.com", "password": PASSWORD, "csrf": "forged"},
        follow_redirects=False,
    )
    missing = web.client.post(
        "/login",
        data={"email": "admin@example.com", "password": PASSWORD},
        follow_redirects=False,
    )
    assert forged.status_code == 403
    assert missing.status_code in (400, 403)


def test_repeated_failures_lock_the_account_out(web):
    for _ in range(5):
        assert web.login(password="wrong-password-123").status_code == 401
    assert web.login().status_code == 429


def test_a_disabled_account_cannot_sign_in(web):
    with web.app.state.db.session() as session:
        users.get_by_email(session, "ian@example.com").status = "disabled"
    wrong = web.login(email="ian@example.com", password="wrong-password-123")
    right = web.login(email="ian@example.com")
    assert wrong.status_code == 401
    assert right.status_code == 403
    assert "disabled" in right.text.lower()


def test_next_is_honoured_only_for_local_paths(web):
    response = web.login(next_url="/admin/people")
    assert response.headers["location"] == "/admin/people"
    for bad in ("//evil.example", "https://evil.example", "/\\evil.example"):
        web.client.cookies.clear()
        response = web.login(next_url=bad)
        assert response.headers["location"] == "/admin"


def test_anonymous_requests_are_redirected_with_a_return_path(web):
    response = web.client.get("/admin/people?role=admin", follow_redirects=False)
    assert response.status_code == 303
    assert (
        response.headers["location"]
        == "/login?next=%2Fadmin%2Fpeople%3Frole%3Dadmin"
    )
    post = web.client.post("/logout", data={"csrf": "x"}, follow_redirects=False)
    assert post.status_code == 303
    assert post.headers["location"] == "/login"


def test_logout_needs_csrf_and_ends_the_session(web):
    web.login()
    assert web.client.get("/admin").status_code == 200
    forged = web.client.post("/logout", data={"csrf": "forged"}, follow_redirects=False)
    assert forged.status_code == 403
    assert web.client.get("/admin").status_code == 200
    done = web.post("/logout")
    assert done.status_code == 303
    assert done.headers["location"] == "/login?ok=signedout"
    assert web.client.get("/admin", follow_redirects=False).status_code == 303
    assert "signed out" in web.client.get("/login?ok=signedout").text.lower()


def test_roles_are_enforced(web):
    web.login(email="ian@example.com")
    for path in ("/admin", "/admin/people", "/admin/audit", "/evaluator", "/admin/sessions"):
        assert web.client.get(path).status_code == 403, path
    assert web.client.get("/room").status_code == 200

    other = web.new_client()
    web.login(client=other, email="eve@example.com")
    assert other.get("/room").status_code == 403
    assert other.get("/home").status_code == 403
    assert other.get("/admin").status_code == 403

    boss = web.new_client()
    web.login(client=boss)
    assert boss.get("/home").status_code == 403
    assert boss.get("/room").status_code == 200


def test_unknown_pages_get_a_friendly_404(web):
    response = web.client.get("/definitely-not-a-page")
    assert response.status_code == 404
    assert "Page not found" in response.text


def test_signed_in_pages_are_not_cached(web):
    web.login()
    assert web.client.get("/admin").headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "email, path",
    [
        ("admin@example.com", "/admin/sessions"),
        ("eve@example.com", "/evaluator/drafts"),
        ("ian@example.com", "/interviews"),
    ],
)
def test_planned_pages_show_a_placeholder(web, email, path):
    web.login(email=email)
    response = web.client.get(path)
    assert response.status_code == 200
    assert "Planned for batch" in response.text
