"""The migrations on a real database: from scratch, and on existing data."""

import os
import subprocess
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from tests.env import BACKEND_DIR, BASE_ENV

FIRST_REVISION = "2b99d73fdfc0"
RUNTIME_ROLE = "api@project.iam"  # needs quoting, like Cloud SQL IAM users


@pytest.fixture
async def database(postgres_url):
    """An empty database; yields its port and name."""
    url = make_url(postgres_url)
    name = f"migrations_{uuid4().hex}"
    server = await connect(url.port, "postgres")
    await server.execute(f"CREATE DATABASE {name}")
    if not await server.fetchval(
        "SELECT 1 FROM pg_roles WHERE rolname=$1", RUNTIME_ROLE
    ):
        await server.execute(f'CREATE ROLE "{RUNTIME_ROLE}" LOGIN')
    yield url.port, name
    await server.execute(f"DROP DATABASE {name} WITH (FORCE)")
    await server.close()


async def connect(port: int, name: str, user: str = "postgres") -> asyncpg.Connection:
    return await asyncpg.connect(host="127.0.0.1", port=port, user=user, database=name)


def alembic(database, *arguments: str, **env: str) -> str:
    port, name = database
    result = subprocess.run(
        [*arguments],
        check=False,
        cwd=BACKEND_DIR,
        env={
            "PATH": f"{BACKEND_DIR}/.venv/bin:{os.environ.get('PATH', '')}",
            **BASE_ENV,
            "POSTGRES_HOST": "127.0.0.1",
            "POSTGRES_PORT": str(port),
            "POSTGRES_DB": name,
            "POSTGRES_RUNTIME_USER": "",
            **env,
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


async def test_script_creates_the_schema_of_the_models(database):
    alembic(database, "scripts/migrate.sh")

    alembic(database, "alembic", "check")  # fails if a model differs


async def test_existing_data_survives_and_the_upgrade_can_be_undone(database):
    alembic(database, "alembic", "upgrade", FIRST_REVISION)
    connection = await connect(*database)
    moderator, member = uuid4(), uuid4()
    for user_id, name in ((moderator, "moderator"), (member, "member")):
        await connection.execute(
            "INSERT INTO users (id, username, roles, is_guest, is_active,"
            " created_at, updated_at)"
            " VALUES ($1, $2, 'REGULAR', false, true, now(), now())",
            user_id,
            name,
        )
    await connection.execute(
        "INSERT INTO bans (id, user_id, banned_at, is_currently_active, banned_by_id)"
        " VALUES ($1, $2, now(), true, $3)",
        uuid4(),
        member,
        moderator,
    )

    alembic(database, "alembic", "upgrade", "head")
    alembic(database, "alembic", "downgrade", FIRST_REVISION)
    alembic(database, "alembic", "upgrade", "head")

    await connection.execute("DELETE FROM users WHERE id = $1", moderator)
    bans = await connection.fetch("SELECT user_id, banned_by_id FROM bans")
    assert [tuple(ban) for ban in bans] == [(member, None)]
    await connection.close()


async def test_runtime_role_can_use_existing_and_later_tables(database):
    role = {"POSTGRES_RUNTIME_USER": RUNTIME_ROLE}
    alembic(database, "alembic", "upgrade", "head", **role)
    owner = await connect(*database)
    await owner.execute("CREATE TABLE later (id int)")
    runtime = await connect(*database, user=RUNTIME_ROLE)

    assert await runtime.fetchval("SELECT count(*) FROM users") == 0
    await runtime.execute("INSERT INTO later VALUES (1)")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("DROP TABLE users")
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await runtime.execute("DELETE FROM alembic_version")

    await runtime.close()
    alembic(database, "alembic", "downgrade", FIRST_REVISION, **role)
    assert not await owner.fetchval(
        "SELECT has_table_privilege($1, 'users', 'SELECT')", RUNTIME_ROLE
    )
    await owner.close()
