# src.common.cloud_sql
import asyncio

import asyncpg
from google.cloud.sql.connector import Connector, IPTypes, create_async_connector

IP_TYPES = {
    "public": IPTypes.PUBLIC,
    "private": IPTypes.PRIVATE,
}


class CloudSQLConnectionFactory:
    """Creates IAM-authenticated asyncpg connections via the Cloud SQL Connector.

    ``Connector()`` without an explicit loop runs on its own background-thread
    event loop, and ``connect_async()`` raises ``ConnectorLoopError`` when called
    from any other loop. The connector is therefore created lazily, on first
    ``connect()``, so it binds to the event loop that actually uses it (uvicorn's
    loop for the app, ``asyncio.run`` for Alembic).
    """

    def __init__(
        self,
        instance_connection_name: str,
        *,
        user: str,
        db: str,
        ip_type: str,
    ):
        try:
            self._ip_type = IP_TYPES[ip_type]
        except KeyError as error:
            raise ValueError(
                "CLOUD_SQL_IP_TYPE must be either 'private' or 'public'"
            ) from error

        self._instance_connection_name = instance_connection_name
        self._user = user
        self._db = db
        self._connector: Connector | None = None
        self._lock = asyncio.Lock()

    async def get_connector(self) -> Connector:
        """Returns the connector, creating it on the running loop if needed."""
        async with self._lock:
            if self._connector is None:
                self._connector = await create_async_connector()
            return self._connector

    async def connect(self) -> asyncpg.Connection:
        """Async creator suitable for SQLAlchemy's ``async_creator``."""
        connector = await self.get_connector()
        return await connector.connect_async(
            self._instance_connection_name,
            "asyncpg",
            user=self._user,
            db=self._db,
            ip_type=self._ip_type,
            enable_iam_auth=True,
        )

    async def close(self) -> None:
        """Closes the connector if one was created."""
        if self._connector is not None:
            await self._connector.close_async()
            self._connector = None
