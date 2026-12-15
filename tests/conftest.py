import pytest

from parley.auth import passwords
from parley.db import Database
from parley.services import users

PASSWORD = "correct-horse-battery"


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
