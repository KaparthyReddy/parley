from tests.conftest import PASSWORD

NEW_PASSWORD = "a-brand-new-pass"


def test_account_page_shows_the_profile(web):
    web.login(email="eve@example.com")
    page = web.client.get("/account")
    assert page.status_code == 200
    assert "eve@example.com" in page.text
    assert "Evaluator" in page.text
    assert "1 active session" in page.text


def test_changing_the_password_signs_out_other_devices(web):
    web.login(email="ian@example.com")
    other = web.new_client()
    web.login(client=other, email="ian@example.com")
    assert other.get("/home").status_code == 200

    wrong = web.post(
        "/account/password",
        {
            "current_password": "not-the-password",
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )
    assert wrong.status_code == 400
    assert "incorrect" in wrong.text.lower()

    mismatch = web.post(
        "/account/password",
        {
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD + "x",
        },
    )
    assert mismatch.status_code == 400
    assert "do not match" in mismatch.text.lower()

    weak = web.post(
        "/account/password",
        {"current_password": PASSWORD, "new_password": "short", "confirm_password": "short"},
    )
    assert weak.status_code == 400

    done = web.post(
        "/account/password",
        {
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )
    assert done.status_code == 303
    assert done.headers["location"] == "/account?ok=password"
    assert other.get("/home", follow_redirects=False).status_code == 303
    assert web.client.get("/home").status_code == 200

    fresh = web.new_client()
    assert web.login(client=fresh, email="ian@example.com").status_code == 401
    assert (
        web.login(client=fresh, email="ian@example.com", password=NEW_PASSWORD).status_code
        == 303
    )


def test_signing_out_other_devices(web):
    web.login(email="ian@example.com")
    other = web.new_client()
    web.login(client=other, email="ian@example.com")
    assert "2 active sessions" in web.client.get("/account").text
    done = web.post("/account/signout-others")
    assert done.status_code == 303
    assert done.headers["location"] == "/account?ok=others"
    assert other.get("/home", follow_redirects=False).status_code == 303
    assert web.client.get("/home").status_code == 200
    assert "1 active session" in web.client.get("/account").text


def test_account_forms_need_a_valid_token(web):
    web.login(email="ian@example.com")
    forged = web.client.post(
        "/account/password",
        data={
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
            "csrf": "forged",
        },
        follow_redirects=False,
    )
    assert forged.status_code == 403
    assert web.login(client=web.new_client(), email="ian@example.com").status_code == 303
