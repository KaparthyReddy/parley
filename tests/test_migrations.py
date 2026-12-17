from sqlalchemy import create_engine, inspect

from parley.db import Base
from parley.db.migrate import downgrade, upgrade


def url_for(tmp_path):
    return f"sqlite:///{tmp_path / 'migrated.db'}"


def test_upgrade_creates_every_model_table_and_column(tmp_path):
    url = url_for(tmp_path)
    upgrade(url)
    engine = create_engine(url)
    inspector = inspect(engine)
    names = set(inspector.get_table_names()) - {"alembic_version"}
    assert names == set(Base.metadata.tables)
    for name, table in Base.metadata.tables.items():
        columns = {column["name"] for column in inspector.get_columns(name)}
        assert columns == {column.name for column in table.columns}, name
    engine.dispose()


def test_upgrade_is_idempotent(tmp_path):
    url = url_for(tmp_path)
    upgrade(url)
    upgrade(url)


def test_downgrade_removes_everything(tmp_path):
    url = url_for(tmp_path)
    upgrade(url)
    downgrade(url, "base")
    engine = create_engine(url)
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    engine.dispose()


def test_upgrade_creates_a_missing_database_directory(tmp_path):
    target = tmp_path / "does" / "not" / "exist" / "migrated.db"
    upgrade(f"sqlite:///{target}")
    assert target.exists()
