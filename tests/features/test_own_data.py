"""What users can download, and what deleting their account leaves behind."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from src.features.auth.models import OAuthAccount, RefreshToken
from src.features.auth.utils.password import get_password_hash
from src.features.users.models import Ban, User

NOW = datetime.now(UTC)


@pytest.fixture
async def ids(sessions) -> dict:
    """One account per role, all with the password "secret"."""
    password = get_password_hash("secret")
    users = [
        User(username="creator", roles="REGULAR", hashed_password=password),
        User(username="other", roles="REGULAR", hashed_password=password),
        User(username="moderator", roles="MODERATOR", hashed_password=password),
        User(username="admin", roles="ADMINISTRATOR", hashed_password=password),
    ]
    await add(sessions, *users)
    return {user.username: user.id for user in users}


async def add(sessions, *records) -> None:
    async with sessions() as session:
        session.add_all(records)
        await session.commit()


async def values(sessions, column) -> set:
    async with sessions() as session:
        return set((await session.execute(select(column))).scalars())


async def login(client, user: str) -> dict[str, str]:
    response = await client.post(
        "/auth/login", data={"username": user, "password": "secret"}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def own_records(ids: dict) -> list:
    return [
        OAuthAccount(
            user_id=ids["creator"],
            oauth_name="google",
            provider_user_id="google-id",
            provider_email="creator@example.com",
        ),
        Ban(
            user_id=ids["creator"],
            reason="spam",
            banned_by_id=ids["moderator"],
            expires_at=NOW - timedelta(days=1),
        ),
    ]


# --- download ----------------------------------------------------------------


async def test_export_contains_the_users_data_and_nothing_about_others(
    client, sessions, ids
):
    await add(sessions, *own_records(ids))
    headers = await login(client, "creator")

    response = await client.get("/users/me/data-export", headers=headers)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["profile"]["username"] == "creator"
    assert data["oauth_accounts"][0]["provider_email"] == "creator@example.com"
    assert len(data["sessions"]) == 1
    assert [ban["reason"] for ban in data["ban_history"]] == ["spam"]
    for name in ("moderator", "other"):
        assert str(ids[name]) not in response.text


async def test_guests_can_download_the_address_stored_with_them(client, sessions):
    token = (await client.post("/auth/guest-login")).json()["access_token"]
    async with sessions() as session:
        (await session.scalar(select(User))).ip_address = "203.0.113.7/32"
        await session.commit()

    response = await client.get(
        "/users/me/data-export", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["profile"]["ip_address"] == "203.0.113.7/32"


# --- deletion ----------------------------------------------------------------


async def test_deleting_an_account_deletes_its_data(client, sessions, ids):
    await add(sessions, *own_records(ids))
    headers = await login(client, "creator")

    response = await client.delete("/users/me", headers=headers)

    assert response.status_code == 200, response.text
    assert "Max-Age=0" in response.headers["set-cookie"]
    assert ids["creator"] not in await values(sessions, User.id)
    for model in (OAuthAccount, RefreshToken, Ban):
        assert await values(sessions, model.id) == set()


async def test_bans_stay_when_the_moderator_is_deleted(client, sessions, ids):
    ban = Ban(
        user_id=ids["other"],
        banned_by_id=ids["moderator"],
        deactivated_by_id=ids["moderator"],
    )
    await add(sessions, ban)
    headers = await login(client, "admin")

    response = await client.delete(f"/users/{ids['moderator']}", headers=headers)

    assert response.status_code == 200, response.text
    assert await values(sessions, Ban.user_id) == {ids["other"]}
    assert await values(sessions, Ban.banned_by_id) == {None}
    assert await values(sessions, Ban.deactivated_by_id) == {None}


@pytest.mark.parametrize("expires_at", [None, NOW + timedelta(days=1)])
async def test_blocked_users_cannot_shed_their_ban(client, sessions, ids, expires_at):
    headers = await login(client, "other")
    await add(sessions, Ban(user_id=ids["other"], expires_at=expires_at))

    response = await client.delete("/users/me", headers=headers)

    assert response.status_code == 403
    assert "Blocked accounts" in response.text
    assert ids["other"] in await values(sessions, User.id)


async def test_deactivated_users_cannot_delete_their_account(client, sessions, ids):
    headers = await login(client, "other")
    async with sessions() as session:
        (await session.get(User, ids["other"])).is_active = False
        await session.commit()

    assert (await client.delete("/users/me", headers=headers)).status_code == 403


async def test_a_lifted_ban_does_not_prevent_deletion(client, sessions, ids):
    await add(sessions, Ban(user_id=ids["other"], is_currently_active=False))
    headers = await login(client, "other")

    assert (await client.delete("/users/me", headers=headers)).status_code == 200


async def test_administrators_cannot_delete_their_account(client, sessions, ids):
    headers = await login(client, "admin")

    response = await client.delete("/users/me", headers=headers)

    assert response.status_code == 403
    assert ids["admin"] in await values(sessions, User.id)
