"""What users may change about their own account, and with which token."""

import pytest
from sqlalchemy import select

from src.common.utils.settings import settings
from src.features.auth.utils.password import get_password_hash
from src.features.users.models import User


@pytest.fixture
async def login(client, sessions):
    """Log in as a regular user; returns the login response."""
    async with sessions() as session:
        session.add(
            User(
                username="member",
                roles="REGULAR",
                hashed_password=get_password_hash("secret"),
            )
        )
        await session.commit()
    response = await client.post(
        "/auth/login", data={"username": "member", "password": "secret"}
    )
    assert response.status_code == 200, response.text
    return response


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def member(sessions) -> User:
    async with sessions() as session:
        return (await session.execute(select(User))).scalar_one()


@pytest.mark.parametrize(
    "change", [{"roles": "ADMINISTRATOR"}, {"is_active": True}, {"roles": None}]
)
async def test_users_cannot_change_their_roles_or_status(
    client, sessions, login, change
):
    headers = bearer(login.json()["access_token"])

    response = await client.patch(
        "/users/me", json={"username": "renamed", **change}, headers=headers
    )

    assert response.status_code == 403, response.text
    user = await member(sessions)
    assert (user.username, user.roles) == ("member", "REGULAR")


async def test_users_can_change_their_name_and_email(client, sessions, login):
    headers = bearer(login.json()["access_token"])

    response = await client.patch(
        "/users/me",
        json={"username": "renamed", "email": "new@example.com"},
        headers=headers,
    )

    assert response.status_code == 200, response.text
    user = await member(sessions)
    assert (user.username, user.email) == ("renamed", "new@example.com")


async def test_a_refresh_token_is_not_an_access_token(client, login):
    token = login.cookies[settings.refresh_token_cookie_name]

    response = await client.get("/users/me", headers=bearer(token))

    assert response.status_code == 401
