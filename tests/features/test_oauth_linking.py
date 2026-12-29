"""Which account a Google login opens. Google's answer is simulated."""

from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from src.common.utils.settings import settings
from src.features.auth.models import OAuthAccount
from src.features.auth.oauth_clients import google_client
from src.features.auth.utils.oauth import get_verified_email
from src.features.auth.utils.password import get_password_hash
from src.features.users.models import User

EMAIL = "person@example.com"


@pytest.fixture
def google_login(client, monkeypatch):
    """Log in with Google; returns the values passed to the frontend."""
    monkeypatch.setattr(settings, "google_client_id", "client-id")

    async def login(user_id: str = "google-id", **claims) -> dict[str, str]:
        answer = {"sub": user_id, "email": EMAIL, "email_verified": True, **claims}

        async def exchange(**_kwargs) -> dict:
            return answer

        monkeypatch.setattr(
            google_client, "exchange_google_code_for_token_and_userinfo", exchange
        )
        client.cookies.clear()
        response = await client.get(
            "/auth/oauth/google/callback",
            params={"code": "code", "state": "state"},
            headers={"Cookie": f"{settings.oauth_state_cookie_name}=state"},
        )
        assert response.is_redirect, response.text
        fragment = urlsplit(response.headers["location"]).fragment
        return {name: values[0] for name, values in parse_qs(fragment).items()}

    return login


async def add_user(sessions, name: str, *accounts: OAuthAccount, **fields) -> None:
    async with sessions() as session:
        user = User(username=name, roles="REGULAR", **fields)
        user.oauth_accounts = list(accounts)
        session.add(user)
        await session.commit()


def apple_account(user_id: str = "apple-id") -> OAuthAccount:
    return OAuthAccount(
        oauth_name="apple", provider_user_id=user_id, provider_email=EMAIL
    )


async def username(client, token: str) -> str:
    response = await client.get(
        "/users/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200, response.text
    return response.json()["username"]


async def register(client, answer: dict[str, str], name: str):
    return await client.post(
        "/auth/oauth/complete-registration",
        json={"pending_token": answer["pending_token"], "username": name},
    )


async def test_an_address_entered_by_a_user_does_not_attract_logins(
    client, sessions, google_login
):
    await add_user(sessions, "attacker", hashed_password=get_password_hash("secret"))
    login = await client.post(
        "/auth/login", data={"username": "attacker", "password": "secret"}
    )
    response = await client.patch(
        "/users/me",
        json={"email": EMAIL},
        headers={"Authorization": f"Bearer {login.json()['access_token']}"},
    )
    assert response.status_code == 200, response.text

    answer = await google_login()

    assert "access_token" not in answer
    # The owner of the address still gets an account of their own.
    response = await register(client, answer, "owner")
    assert response.status_code == 201, response.text
    assert await username(client, response.json()["access_token"]) == "owner"
    async with sessions() as session:
        emails = dict(
            (await session.execute(select(User.username, User.email))).tuples().all()
        )
    assert emails == {"attacker": EMAIL, "owner": None}
    # And the same account the next time.
    answer = await google_login()
    assert await username(client, answer["access_token"]) == "owner"


async def test_a_second_provider_with_the_same_address_opens_the_same_account(
    client, sessions, google_login
):
    await add_user(sessions, "member", apple_account(), email=EMAIL)

    answer = await google_login()

    assert await username(client, answer["access_token"]) == "member"
    async with sessions() as session:
        names = set((await session.scalars(select(OAuthAccount.oauth_name))).all())
    assert names == {"apple", "google"}


async def test_an_address_that_google_did_not_verify_is_not_used(
    client, sessions, google_login
):
    await add_user(sessions, "member", apple_account(), email=EMAIL)

    answer = await google_login(email_verified=False)

    assert "access_token" not in answer
    response = await register(client, answer, "other")
    assert response.status_code == 201, response.text
    async with sessions() as session:
        query = select(OAuthAccount.provider_email).where(
            OAuthAccount.oauth_name == "google"
        )
        # Not stored either: a later login would trust it.
        assert (await session.scalars(query)).all() == [None]


async def test_an_address_of_two_accounts_opens_neither(sessions, google_login):
    await add_user(sessions, "first", apple_account("1"))
    await add_user(sessions, "second", apple_account("2"))

    assert "access_token" not in await google_login()


async def test_a_new_user_keeps_the_verified_address(client, sessions, google_login):
    response = await register(client, await google_login(), "newcomer")

    assert response.status_code == 201, response.text
    async with sessions() as session:
        assert (await session.scalars(select(User.email))).all() == [EMAIL]


async def test_a_taken_username_is_reported(client, sessions, google_login):
    await add_user(sessions, "taken")

    response = await register(client, await google_login(), "taken")

    assert response.status_code == 400
    assert "already taken" in response.json()["detail"]


@pytest.mark.parametrize(
    ("verified", "expected"),
    [(True, EMAIL), ("true", EMAIL), (False, None), ("false", None), (None, None)],
)
def test_verified_email(verified, expected):
    # Apple sends a string or a boolean.
    assert get_verified_email({"email": EMAIL, "email_verified": verified}) == expected
    assert get_verified_email({"email_verified": verified}) is None


def test_an_address_without_a_statement_is_not_verified():
    assert get_verified_email({"email": EMAIL}) is None
