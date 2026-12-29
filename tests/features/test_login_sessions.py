"""Session renewal, and what a login reveals about a blocked account."""

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, update

from src.common.utils.settings import settings
from src.features.auth.models import RefreshToken
from src.features.auth.utils.password import get_password_hash
from src.features.users.models import Ban, User

COOKIE = settings.refresh_token_cookie_name
NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
async def member(sessions) -> None:
    async with sessions() as session:
        session.add(
            User(
                username="member",
                roles="REGULAR",
                hashed_password=get_password_hash("secret"),
            )
        )
        await session.commit()


async def login(client, password: str = "secret") -> httpx.Response:
    return await client.post(
        "/auth/login", data={"username": "member", "password": password}
    )


async def session_token(client) -> str:
    """Log in and return the refresh token."""
    response = await login(client)
    assert response.status_code == 200, response.text
    return response.cookies[COOKIE]


async def send(client, path: str, token: str) -> httpx.Response:
    """Send a request with this refresh token and no other cookies."""
    client.cookies.clear()
    return await client.post(path, headers={"Cookie": f"{COOKIE}={token}"})


async def renew(client, token: str) -> httpx.Response:
    return await send(client, "/auth/refresh", token)


async def change(sessions, model, **values) -> None:
    async with sessions() as session:
        await session.execute(update(model).values(**values))
        await session.commit()


async def expiries(sessions) -> list[datetime]:
    async with sessions() as session:
        query = select(RefreshToken.expires_at).order_by(RefreshToken.created_at)
        return list((await session.execute(query)).scalars())


# --- renewal -------------------------------------------------------------------


async def test_an_exchanged_token_works_again_for_a_moment(client):
    token = await session_token(client)

    lost, repeated = await renew(client, token), await renew(client, token)

    assert (lost.status_code, repeated.status_code) == (200, 200), repeated.text
    assert (await renew(client, repeated.cookies[COOKIE])).status_code == 200


async def test_two_tabs_can_renew_at_the_same_time(client):
    token = await session_token(client)

    responses = await asyncio.gather(*(renew(client, token) for _ in range(2)))

    assert [response.status_code for response in responses] == [200, 200]


async def test_an_exchanged_token_expires_and_reuse_does_not_extend_it(
    client, sessions
):
    token = await session_token(client)

    await renew(client, token)
    [first, new] = await expiries(sessions)
    await renew(client, token)
    [second, *_] = await expiries(sessions)

    left = first - datetime.now(UTC)
    assert timedelta(seconds=20) < left <= timedelta(seconds=30)
    assert second == first
    assert new > datetime.now(UTC) + timedelta(days=1)


async def test_an_exchanged_token_stops_working(client, sessions):
    token = await session_token(client)
    await renew(client, token)
    [expires_at, _] = await expiries(sessions)
    async with sessions() as session:
        await session.execute(
            update(RefreshToken)
            .where(RefreshToken.expires_at == expires_at)
            .values(expires_at=expires_at - timedelta(seconds=31))
        )
        await session.commit()

    assert (await renew(client, token)).status_code == 401


async def test_logout_ends_a_token_at_once(client):
    token = await session_token(client)

    assert (await send(client, "/auth/logout", token)).status_code == 204

    assert (await renew(client, token)).status_code == 401


async def test_a_block_applies_to_an_exchanged_token(client, sessions):
    token = await session_token(client)
    await renew(client, token)
    await change(sessions, User, is_active=False)

    assert (await renew(client, token)).status_code == 403


# --- blocked accounts ----------------------------------------------------------


async def block(sessions, how: str) -> None:
    if how == "deactivated":
        await change(sessions, User, is_active=False)
        return
    async with sessions() as session:
        user_id = (await session.execute(select(User.id))).scalar_one()
        session.add(Ban(user_id=user_id, reason="spam"))
        await session.commit()


@pytest.mark.parametrize("contact", ["support@example.com", None])
async def test_deactivated_users_are_told_whom_to_ask(
    client, sessions, monkeypatch, contact
):
    monkeypatch.setattr(settings, "support_email", contact)
    await block(sessions, "deactivated")

    response = await login(client)

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert "blocked" in detail
    assert ("write to" in detail) == (contact is not None)
    assert (contact or "") in detail


@pytest.mark.parametrize("how", ["deactivated", "banned"])
async def test_a_wrong_password_does_not_reveal_a_block(client, sessions, how):
    before = await login(client, "wrong")
    await block(sessions, how)
    after = await login(client, "wrong")

    assert before.status_code == after.status_code == 401
    assert before.json() == after.json()
    assert (await login(client)).status_code == 403


async def test_a_wrong_password_does_not_enable_an_account(client, sessions):
    await change(sessions, User, disabled_at=NOW)

    async def disabled_at():
        async with sessions() as session:
            return (await session.execute(select(User.disabled_at))).scalar_one()

    assert (await login(client, "wrong")).status_code == 401
    assert await disabled_at() is not None
    assert (await login(client)).status_code == 200
    assert await disabled_at() is None
