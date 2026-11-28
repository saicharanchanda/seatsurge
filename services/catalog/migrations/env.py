"""Alembic environment: async engine, catalog schema only, run as the catalog_svc role (ADR-0002)."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.models import SCHEMA, Base
from app.settings import Settings
from seatsurge_common.logging import configure_logging

settings = Settings()
configure_logging(f"{settings.service_name}-migrate", settings.environment, settings.log_level)
target_metadata = Base.metadata


def _include_name(name: str | None, type_: str, parent_names: object) -> bool:
    # Compare only the service schema (and the default schema, which is public here and holds no tables).
    if type_ == "schema":
        return name in (None, SCHEMA)
    return True


def _configure(**kwargs: object) -> None:
    context.configure(
        target_metadata=target_metadata,
        version_table_schema=SCHEMA,  # alembic_version lives in the service schema (no access to public)
        include_schemas=True,
        include_name=_include_name,
        compare_type=True,
        **kwargs,
    )


def run_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it (for review)."""
    _configure(url=settings.database_url.render_as_string(hide_password=True), literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    # The service role defaults to search_path "<schema>, public". Migrations connect with just
    # "public", so the service schema is never the implicit default: every object is created and
    # compared as <schema>.<name>, exactly as the models declare it. Set at connect time because
    # SQLAlchemy caches the default schema on the first connection. (public stays on the path for
    # extension types like citext.)
    engine = create_async_engine(
        settings.database_url,
        poolclass=NullPool,
        connect_args={"server_settings": {"search_path": "public", "application_name": "catalog-migrate"}},
    )
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_sync)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_offline()
else:
    asyncio.run(run_online())
