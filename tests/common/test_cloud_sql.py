import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from google.cloud.sql.connector import Connector, IPTypes

from src.common import cloud_sql
from src.common.cloud_sql import CloudSQLConnectionFactory


@pytest.fixture
def mock_adc(mocker):
    """Avoid requiring real Application Default Credentials in tests."""
    credentials = MagicMock(name="credentials", universe_domain="googleapis.com")
    return mocker.patch(
        "google.auth.default",
        return_value=(credentials, "test-project"),
    )


def make_factory(ip_type: str = "public") -> CloudSQLConnectionFactory:
    return CloudSQLConnectionFactory(
        "project:region:instance",
        user="migrator@project.iam",
        db="app",
        ip_type=ip_type,
    )


async def test_bare_connector_uses_a_different_loop(mock_adc):
    """Documents the root cause: Connector() ignores the running loop."""
    connector = Connector()
    try:
        assert connector._loop is not asyncio.get_running_loop()
    finally:
        await asyncio.to_thread(connector.close)


async def test_connector_is_bound_to_running_loop(mock_adc):
    factory = make_factory()
    try:
        connector = await factory.get_connector()
        assert connector._loop is asyncio.get_running_loop()
    finally:
        await factory.close()


async def test_connector_is_created_once_under_concurrency(mocker):
    connector = MagicMock(spec=Connector)
    create = mocker.patch.object(
        cloud_sql, "create_async_connector", AsyncMock(return_value=connector)
    )
    factory = make_factory()

    results = await asyncio.gather(*(factory.get_connector() for _ in range(5)))

    assert all(result is connector for result in results)
    create.assert_awaited_once()


async def test_connect_delegates_to_connect_async(mocker):
    connector = MagicMock(spec=Connector)
    connector.connect_async = AsyncMock(return_value="conn")
    mocker.patch.object(
        cloud_sql, "create_async_connector", AsyncMock(return_value=connector)
    )
    factory = make_factory(ip_type="private")

    assert await factory.connect() == "conn"
    connector.connect_async.assert_awaited_once_with(
        "project:region:instance",
        "asyncpg",
        user="migrator@project.iam",
        db="app",
        ip_type=IPTypes.PRIVATE,
        enable_iam_auth=True,
    )


async def test_close_without_connector_is_noop():
    await make_factory().close()


async def test_close_closes_created_connector(mocker):
    connector = MagicMock(spec=Connector)
    connector.close_async = AsyncMock()
    mocker.patch.object(
        cloud_sql, "create_async_connector", AsyncMock(return_value=connector)
    )
    factory = make_factory()
    await factory.get_connector()

    await factory.close()

    connector.close_async.assert_awaited_once()


def test_invalid_ip_type_raises():
    with pytest.raises(ValueError, match="CLOUD_SQL_IP_TYPE"):
        make_factory(ip_type="bogus")
