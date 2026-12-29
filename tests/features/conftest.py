import os

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from tests.env import BASE_ENV
from tests.features.postgres import find_initdb, postgres_server

# src modules read settings at import time; give them a complete environment.
# Values set here win over a local .env file.
os.environ.update(BASE_ENV)

# Tests must not reach Google Cloud. Without this, one that does passes on a
# machine with gcloud credentials and fails in CI.
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = "/nonexistent"


@pytest.fixture(scope="session")
def postgres_url(tmp_path_factory):
    initdb = find_initdb()
    if initdb is None:
        message = "PostgreSQL (initdb) is not installed"
        # Never skip silently in CI, where these tests guard a release.
        pytest.fail(message) if os.environ.get("CI") else pytest.skip(message)
    with postgres_server(initdb, tmp_path_factory.mktemp("postgres")) as url:
        yield url


@pytest.fixture
async def sessions(postgres_url):
    """Session factory on an empty schema, configured like the application's."""
    import src.main  # noqa: F401  (registers every model)
    from src.core.models import Base

    engine = create_async_engine(postgres_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(bind=engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def api(sessions, monkeypatch):
    """The application on the test database."""
    from src.common.database import get_session
    from src.main import api

    async def session_override():
        async with sessions() as session:
            yield session

    monkeypatch.setattr(api, "dependency_overrides", {get_session: session_override})
    return api


@pytest.fixture
async def client(api):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(api), base_url="https://test"
    ) as client:
        yield client
