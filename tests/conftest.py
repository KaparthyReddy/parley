import dataclasses
import re

import pytest
from fastapi.testclient import TestClient

from parley.auth import passwords
from parley.config import load_settings
from parley.db import Database
from parley.main import create_app
from parley.services import users

PASSWORD = "correct-horse-battery"
CSRF_FIELD = re.compile(r'name="csrf" value="([^"]+)"')
ACCOUNTS = (
    ("admin@example.com", "Admin", "admin"),
    ("eve@example.com", "Eve", "evaluator"),
    ("ian@example.com", "Ian", "interviewee"),
)


@pytest.fixture(autouse=True)
def fast_scrypt(monkeypatch):
    monkeypatch.setattr(passwords, "SCRYPT_N", 2**10)


@pytest.fixture
def db(tmp_path):
    database = Database(f"sqlite:///{tmp_path / 'test.db'}")
    database.create_all()
    yield database
    database.dispose()


@pytest.fixture
def s(db):
    with db.session() as session:
        yield session


@pytest.fixture
def org(s):
    return users.ensure_org(s, "Test Org")


@pytest.fixture
def admin(s, org):
    return users.create_user(
        s,
        org_id=org.id,
        email="admin@example.com",
        name="Admin",
        role="admin",
        password=PASSWORD,
    )


def web_settings(tmp_path, **changes):
    options = dict(
        cookie_secure=False,
        app_env="development",
        base_url="http://testserver",
        database_url=f"sqlite:///{tmp_path / 'web.db'}",
        timezone="UTC",
    )
    options.update(changes)
    return dataclasses.replace(load_settings(), **options)


class Web:
    def __init__(self, app, client: TestClient) -> None:
        self.app = app
        self.client = client

    def new_client(self) -> TestClient:
        return TestClient(self.app)

    def login(self, client=None, email="admin@example.com", password=PASSWORD, next_url=None):
        client = client or self.client
        client.get("/login")
        data = {
            "email": email,
            "password": password,
            "csrf": client.cookies.get("parley_csrf"),
        }
        if next_url:
            data["next"] = next_url
        return client.post("/login", data=data, follow_redirects=False)

    def csrf(self, client=None) -> str:
        client = client or self.client
        page = client.get("/account")
        return CSRF_FIELD.search(page.text).group(1)

    def post(self, path, data=None, client=None):
        client = client or self.client
        payload = dict(data or {})
        payload.setdefault("csrf", self.csrf(client))
        return client.post(path, data=payload, follow_redirects=False)


@pytest.fixture
def web(tmp_path):
    app = create_app(mock=True, settings=web_settings(tmp_path))
    with TestClient(app) as client:
        with app.state.db.session() as session:
            organisation = users.ensure_org(session, "Test Org")
            for email, name, role in ACCOUNTS:
                users.create_user(
                    session,
                    org_id=organisation.id,
                    email=email,
                    name=name,
                    role=role,
                    password=PASSWORD,
                )
        yield Web(app, client)
