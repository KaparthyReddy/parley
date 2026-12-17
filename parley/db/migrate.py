from pathlib import Path

from alembic import command
from alembic.config import Config

from .engine import ensure_sqlite_dir

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def make_config(url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def upgrade(url: str, revision: str = "head") -> None:
    ensure_sqlite_dir(url)
    command.upgrade(make_config(url), revision)


def downgrade(url: str, revision: str = "base") -> None:
    ensure_sqlite_dir(url)
    command.downgrade(make_config(url), revision)
