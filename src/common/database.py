# src.common.database
from typing import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import asyncpg
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.common.cloud_sql import CloudSQLConnectionFactory
from src.common.utils.settings import settings


AsyncCreator = Callable[[], Awaitable[asyncpg.Connection]]
CloseCallback = Callable[[], Awaitable[None]]


class DatabaseSessionManager:
    """Manages the SQLAlchemy async engine and session creation.

    The manager supports one connection configuration at a time:

    - URL mode: provide a SQLAlchemy async database URL.
    - Creator mode: provide an ``async_creator`` callback that creates
      database-driver connections, such as one backed by the Cloud SQL
      Python Connector.

    Runtime configuration and provider-specific setup intentionally belong
    outside this class. This keeps the manager reusable and easier to test.

    Attributes:
        _engine: The SQLAlchemy async engine instance.
        _sessionmaker: The SQLAlchemy async sessionmaker instance.
        _close_callback: Optional callback for closing external resources
            associated with an injected connection creator.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        async_creator: AsyncCreator | None = None,
        close_callback: CloseCallback | None = None,
        engine_kwargs: dict[str, Any] | None = None,
    ):
        """Initializes the DatabaseSessionManager.

        Exactly one of ``url`` or ``async_creator`` must be provided.

        Args:
            url: A SQLAlchemy async database URL, for example
                ``postgresql+asyncpg://user:password@host/database``.
            async_creator: An async zero-argument callback that returns a
                database-driver connection. This is useful for providers such
                as the Cloud SQL Python Connector.
            close_callback: Optional async callback used to release resources
                owned by ``async_creator`` when the manager is closed.
            engine_kwargs: Keyword arguments passed to
                ``sqlalchemy.ext.asyncio.create_async_engine``.

        Raises:
            ValueError: If neither or both of ``url`` and ``async_creator``
                are provided.
        """
        if (url is None) == (async_creator is None):
            raise ValueError(
                "Provide exactly one of 'url' or 'async_creator' when "
                "initializing DatabaseSessionManager."
            )

        engine_kwargs = {} if engine_kwargs is None else engine_kwargs
        self._close_callback = close_callback

        if url is not None:
            self._engine = create_async_engine(url, **engine_kwargs)
        else:
            # SQLAlchemy still needs a URL to select the PostgreSQL asyncpg
            # dialect. Actual connections are created by async_creator.
            self._engine = create_async_engine(
                "postgresql+asyncpg://",
                async_creator=async_creator,
                **engine_kwargs,
            )

        self._sessionmaker = async_sessionmaker(
            autocommit=False,
            bind=self._engine,
            expire_on_commit=False,
        )

    async def close(self) -> None:
        """Closes database and externally managed connection resources.

        This disposes the SQLAlchemy engine and connection pool first. If a
        ``close_callback`` was supplied, it is then awaited to close resources
        used by an injected connection creator, such as a Cloud SQL Connector.
        """
        if self._engine is not None:
            await self._engine.dispose()

        if self._close_callback is not None:
            await self._close_callback()

        self._engine = None
        self._sessionmaker = None
        self._close_callback = None

    @asynccontextmanager
    async def connect(self) -> AsyncGenerator[AsyncConnection, None]:
        """Provides a transactional database connection from the pool.

        The connection is committed when the context exits successfully and
        rolled back when an exception escapes the context.

        Yields:
            An async SQLAlchemy database connection.

        Raises:
            RuntimeError: If the manager has already been closed.
        """
        if self._engine is None:
            raise RuntimeError("DatabaseSessionManager is not initialized")

        async with self._engine.begin() as connection:
            yield connection

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[AsyncSession, None]:
        """Provides a database session.

        The session is rolled back if an exception escapes the context and is
        always closed afterward. Successful contexts are not auto-committed;
        callers performing writes must explicitly call ``await session.commit()``.

        Yields:
            An async SQLAlchemy database session.

        Raises:
            RuntimeError: If the manager has already been closed.
        """
        if self._sessionmaker is None:
            raise RuntimeError("DatabaseSessionManager is not initialized")

        session = self._sessionmaker()
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


def create_sessionmanager() -> DatabaseSessionManager:
    """Creates the application database session manager from runtime settings.

    Connection-mode selection and Cloud SQL-specific configuration are kept
    here rather than in ``DatabaseSessionManager``.
    """
    engine_kwargs = {
        "echo": settings.postgres_echo,
        # Exceptions are logged; keep query values (password hashes, emails) out
        # of their messages.
        "hide_parameters": settings.environment != "development",
    }

    if settings.postgres_connection_mode == "tcp":
        return DatabaseSessionManager(
            url=settings.async_postgres_base_url.unicode_string(),
            engine_kwargs=engine_kwargs,
        )

    if settings.postgres_connection_mode == "cloud_sql_connector":
        if not settings.cloud_sql_instance_connection_name:
            raise ValueError(
                "CLOUD_SQL_INSTANCE_CONNECTION_NAME is required when "
                "POSTGRES_CONNECTION_MODE=cloud_sql_connector"
            )

        factory = CloudSQLConnectionFactory(
            settings.cloud_sql_instance_connection_name,
            user=settings.postgres_user,
            db=settings.postgres_db,
            ip_type=settings.cloud_sql_ip_type,
        )

        return DatabaseSessionManager(
            async_creator=factory.connect,
            close_callback=factory.close,
            # Cloud Run may scale to multiple instances. Keep each instance's pool
            # intentionally small so a traffic spike cannot exhaust Cloud SQL
            # connection limits.
            engine_kwargs={
                **engine_kwargs,
                "hide_parameters": True,
                "pool_size": 2,
                "max_overflow": 0,
                "pool_pre_ping": True,
                "pool_recycle": 1800,
            },
        )

    raise ValueError(
        f"Unsupported POSTGRES_CONNECTION_MODE: {settings.postgres_connection_mode}"
    )


sessionmanager = create_sessionmanager()


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields an application database session.

    The yielded session is closed after the request. Write operations must
    explicitly commit their transaction.
    """
    async with sessionmanager.session() as session:
        yield session
