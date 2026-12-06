"""Run the Alembic migrations programmatically (`supplier-risk db init`, tests)."""

from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS_DIR = Path(__file__).with_name("migrations")


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))  # ConfigParser interpolation
    return cfg


def upgrade(url: str) -> None:
    """Bring the database at `url` to the latest schema (creating a SQLite file if needed)."""
    command.upgrade(alembic_config(url), "head")


def check(url: str) -> None:
    """Raise if the models have changes no migration captures (alembic check)."""
    command.check(alembic_config(url))
