"""Alembic environment. URL precedence: -x url=..., the config's sqlalchemy.url, settings.DATABASE_URL."""

from alembic import context

from supplier_risk import config as settings
from supplier_risk.adapters.persistence.sql.engine import engine_for, is_sqlite
from supplier_risk.adapters.persistence.sql.orm import Base

target_metadata = Base.metadata


def _url() -> str:
    return (
        context.get_x_argument(as_dictionary=True).get("url")
        or context.config.get_main_option("sqlalchemy.url")
        or settings.DATABASE_URL
    )


def run_migrations_offline() -> None:
    url = _url()
    context.configure(url=url, target_metadata=target_metadata, literal_binds=True, render_as_batch=is_sqlite(url))
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _url()
    with engine_for(url).connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=is_sqlite(url), compare_type=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
