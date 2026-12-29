# alembic/env.py
import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config, create_async_engine

from src.common.cloud_sql import CloudSQLConnectionFactory
from src.common.utils.migration_settings import migration_settings
from src.core.models import Base

# Import all models so they register with Base.metadata before Alembic compares
# metadata or runs migration scripts.
from src.features.auth.models import *  # noqa: F403
from src.features.users.models import *  # noqa: F403


config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def configure_context(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=False,
        compare_type=True,
    )


def run_migrations_offline() -> None:
    """Offline migration generation is supported only for TCP configuration."""
    if migration_settings.postgres_connection_mode != "tcp":
        raise RuntimeError(
            "Offline Alembic migrations require POSTGRES_CONNECTION_MODE=tcp. "
            "Use an online migration job for Cloud SQL IAM authentication."
        )

    config.set_main_option(
        "sqlalchemy.url",
        migration_settings.async_postgres_base_url,
    )

    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=False,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations(connection: Connection) -> None:
    configure_context(connection)

    with context.begin_transaction():
        context.run_migrations()


async def run_tcp_migrations() -> None:
    """Run migrations using local TCP/password database configuration."""
    engine = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)

    await engine.dispose()


async def run_cloud_sql_connector_migrations() -> None:
    """Run migrations through Cloud SQL Connector with IAM DB authentication."""
    if not migration_settings.cloud_sql_instance_connection_name:
        raise RuntimeError(
            "CLOUD_SQL_INSTANCE_CONNECTION_NAME is required for "
            "Cloud SQL connector migrations."
        )

    factory = CloudSQLConnectionFactory(
        migration_settings.cloud_sql_instance_connection_name,
        user=migration_settings.postgres_user,
        db=migration_settings.postgres_db,
        ip_type=migration_settings.cloud_sql_ip_type,
    )

    engine = create_async_engine(
        "postgresql+asyncpg://",
        async_creator=factory.connect,
        poolclass=pool.NullPool,
    )

    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await engine.dispose()
        await factory.close()


async def run_migrations_online() -> None:
    """Select TCP or IAM-authenticated Cloud SQL migration connectivity."""
    if migration_settings.postgres_connection_mode == "tcp":
        config.set_main_option(
            "sqlalchemy.url",
            migration_settings.async_postgres_base_url,
        )
        await run_tcp_migrations()
        return

    if migration_settings.postgres_connection_mode == "cloud_sql_connector":
        await run_cloud_sql_connector_migrations()
        return

    raise RuntimeError(
        f"Unsupported POSTGRES_CONNECTION_MODE: {migration_settings.postgres_connection_mode}"
    )


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
