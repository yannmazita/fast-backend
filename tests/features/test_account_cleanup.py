"""Which accounts and sessions the cleanup command deletes, and what stays."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import pytest
from sqlalchemy import select, update

from src.common.utils.settings import settings
from src.features.auth.models import OAuthAccount, RefreshToken
from src.features.auth.utils.password import get_password_hash
from src.features.users.models import Ban, User
from src.features.users.services.cleanup import UserCleanupService
from tests.env import BACKEND_DIR, BASE_ENV


def days_ago(days: float) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)


def guest(name: str, **fields) -> User:
    return User(username=name, roles="GUEST", is_guest=True, **fields)


def member(name: str, **fields) -> User:
    return User(username=name, roles="REGULAR", **fields)


@pytest.fixture
async def accounts(sessions):
    """Accounts on both sides of each limit."""
    async with sessions() as session:
        session.add_all(
            [
                guest("active guest", updated_at=days_ago(29)),
                guest("inactive guest", updated_at=days_ago(31)),
                member("inactive member", updated_at=days_ago(1000)),
                member("disabled recently", disabled_at=days_ago(29)),
                member("disabled long ago", disabled_at=days_ago(31)),
                # Disabled by an administrator, who can enable it again.
                member("blocked", is_active=False, updated_at=days_ago(1000)),
            ]
        )
        await session.commit()


KEPT = {
    "active guest",
    "inactive member",
    "disabled recently",
    "blocked",
}
DELETED = {"inactive guest", "disabled long ago"}


async def cleanup(sessions, **options) -> dict[str, int]:
    async with sessions() as session:
        return await UserCleanupService(session).run(**options)


async def usernames(sessions) -> set[str]:
    async with sessions() as session:
        return set((await session.execute(select(User.username))).scalars())


async def test_only_accounts_past_their_limit_are_deleted(sessions, accounts):
    counts = await cleanup(sessions)

    assert await usernames(sessions) == KEPT
    assert counts == {
        "inactive_guests": 1,
        "disabled_accounts": 1,
        "expired_sessions": 0,
    }


async def test_dry_run_counts_the_same_and_deletes_nothing(sessions, accounts):
    planned = await cleanup(sessions, dry_run=True)

    assert await usernames(sessions) == KEPT | DELETED
    assert await cleanup(sessions) == planned


async def test_logins_and_bans_of_deleted_accounts_are_deleted(sessions, accounts):
    async with sessions() as session:
        user = await session.scalar(
            select(User).where(User.username == "disabled long ago")
        )
        session.add_all(
            [
                RefreshToken(user_id=user.id, jti="member", expires_at=days_ago(-1)),
                OAuthAccount(user_id=user.id, oauth_name="x", provider_user_id="1"),
                Ban(user_id=user.id),
            ]
        )
        await session.commit()

    await cleanup(sessions)

    async with sessions() as session:
        for model in (RefreshToken, OAuthAccount, Ban):
            assert (await session.scalars(select(model))).all() == []


async def test_only_expired_sessions_are_deleted(sessions):
    async with sessions() as session:
        user = member("member")
        session.add(user)
        await session.flush()
        session.add_all(
            [
                RefreshToken(user_id=user.id, jti="expired", expires_at=days_ago(1)),
                RefreshToken(user_id=user.id, jti="valid", expires_at=days_ago(-1)),
                # Kept until it expires, so that using it again is recognized.
                RefreshToken(
                    user_id=user.id,
                    jti="revoked",
                    expires_at=days_ago(-1),
                    revoked_at=days_ago(0),
                ),
            ]
        )
        await session.commit()

    assert (await cleanup(sessions))["expired_sessions"] == 1
    async with sessions() as session:
        jtis = set((await session.execute(select(RefreshToken.jti))).scalars())
    assert jtis == {"valid", "revoked"}


# --- activity ------------------------------------------------------------------


async def make_everyone_inactive(sessions) -> None:
    async with sessions() as session:
        await session.execute(update(User).values(updated_at=days_ago(1000)))
        await session.commit()


async def last_activity(sessions) -> datetime:
    async with sessions() as session:
        return (await session.execute(select(User.updated_at))).scalar_one()


@pytest.mark.parametrize("renewal", ["/auth/refresh", "/auth/guest-login"])
async def test_guests_who_come_back_are_kept(sessions, client, renewal):
    await client.post("/auth/guest-login")
    await make_everyone_inactive(sessions)

    response = await client.post(renewal)

    assert response.is_success, response.text
    assert await last_activity(sessions) > days_ago(1)
    assert (await cleanup(sessions))["inactive_guests"] == 0


async def test_login_of_a_member_counts_as_activity(sessions, client):
    async with sessions() as session:
        session.add(member("member", hashed_password=get_password_hash("secret")))
        await session.commit()
    await make_everyone_inactive(sessions)

    response = await client.post(
        "/auth/login", data={"username": "member", "password": "secret"}
    )

    assert response.is_success, response.text
    assert await last_activity(sessions) > days_ago(1)


@pytest.mark.parametrize(("days", "status"), [(29, 200), (31, 403)])
async def test_disabled_accounts_can_log_in_until_they_are_due(
    sessions, client, days, status
):
    async with sessions() as session:
        password = get_password_hash("secret")
        session.add(
            member("member", hashed_password=password, disabled_at=days_ago(days))
        )
        await session.commit()

    response = await client.post(
        "/auth/login", data={"username": "member", "password": "secret"}
    )

    assert response.status_code == status, response.text
    due = (await cleanup(sessions))["disabled_accounts"]
    assert due == (0 if status == 200 else 1)


def test_guests_are_kept_as_long_as_their_session_lasts():
    session_lifetime = timedelta(minutes=settings.refresh_token_expire_minutes)
    assert timedelta(days=settings.guest_account_cleanup_days) >= session_lifetime


# --- command -------------------------------------------------------------------


def run_command(postgres_url: str, *arguments: str) -> dict:
    """Runs the command as an operator would and returns its last log entry."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        **BASE_ENV,
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": str(urlparse(postgres_url).port),
    }
    result = subprocess.run(
        [sys.executable, "-m", "src.manage", "cleanup-users", *arguments],
        check=False,
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


async def test_command_deletes_unless_it_is_a_dry_run(postgres_url, sessions, accounts):
    entry = run_command(postgres_url, "--dry-run")
    assert (entry["dry_run"], entry["inactive_guests"]) == (True, 1)
    assert await usernames(sessions) == KEPT | DELETED

    entry = run_command(postgres_url)
    assert (entry["dry_run"], entry["inactive_guests"]) == (False, 1)
    assert await usernames(sessions) == KEPT
