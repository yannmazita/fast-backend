"""Which guest account a browser gets, and how many a network can create."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID

import httpx
import jwt
import pytest
from sqlalchemy import func, select, update

from src.common.utils.settings import settings
from src.features.users.models import User

LIMIT = 3
HOME = "8.8.8.8"
ELSEWHERE = "8.8.4.4"


@pytest.fixture
async def app(api, sessions, monkeypatch):
    """The API on a real database, with a limit of three guests per network."""
    monkeypatch.setattr(settings, "max_guests_per_network", LIMIT)

    clients: list[httpx.AsyncClient] = []

    def browser(ip: str = HOME) -> httpx.AsyncClient:
        """A browser with its own cookies; all send the same browser name."""
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(api, client=(ip, 0)),
            base_url="https://test",
        )
        clients.append(client)
        return client

    yield SimpleNamespace(browser=browser, sessions=sessions)
    for client in clients:
        await client.aclose()


async def guest_login(browser: httpx.AsyncClient) -> dict[str, str]:
    """Log in as a guest and return the headers of the session."""
    response = await browser.post("/auth/guest-login")
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def guest_id(browser: httpx.AsyncClient) -> str:
    headers = await guest_login(browser)
    return (await browser.get("/users/me", headers=headers)).json()["id"]


def make_token(**claims) -> str:
    claims = {"exp": datetime.now(UTC) + timedelta(minutes=5), **claims}
    key = settings.secret_key.get_secret_value()
    return jwt.encode(claims, key, algorithm=settings.algorithm)


def set_guest_cookie(browser: httpx.AsyncClient, value: str) -> None:
    browser.cookies.clear()
    browser.cookies.set(settings.guest_cookie_name, value)


# --- one account per browser -------------------------------------------------


async def test_browsers_on_one_network_get_their_own_account(app):
    assert await guest_id(app.browser()) != await guest_id(app.browser())


async def test_a_browser_keeps_its_account_after_logout_and_on_other_networks(app):
    browser = app.browser()
    first = await guest_id(browser)
    assert (await browser.post("/auth/logout")).status_code == 204
    assert settings.refresh_token_cookie_name not in browser.cookies
    assert await guest_id(browser) == first

    moved = app.browser(ELSEWHERE)
    set_guest_cookie(moved, browser.cookies[settings.guest_cookie_name])
    assert await guest_id(moved) == first


async def test_guest_cookie_is_protected(app):
    response = await app.browser().post("/auth/guest-login")

    cookie = next(
        value
        for value in response.headers.get_list("set-cookie")
        if value.startswith(f"{settings.guest_cookie_name}=")
    )
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "samesite=lax", "path=/auth"} <= attributes


# --- cookies that do not name a guest account ---------------------------------


async def test_unusable_guest_cookies_lead_to_a_new_account(app, monkeypatch):
    monkeypatch.setattr(settings, "max_guests_per_network", 100)
    browser = app.browser()
    first = await guest_id(browser)
    refresh_token = browser.cookies[settings.refresh_token_cookie_name]
    async with app.sessions() as session:
        member = User(username="member", roles="REGULAR")
        session.add(member)
        await session.commit()

    past = datetime.now(UTC) - timedelta(minutes=1)
    forged = jwt.encode(
        {"uid": first, "purpose": "guest"}, "another-key", algorithm="HS256"
    )
    unusable = {
        "garbage": "garbage",
        "forged": forged,
        "refresh token": refresh_token,
        "access token": make_token(uid=first, sub="guest", purpose="access"),
        "expired": make_token(uid=first, purpose="guest", exp=past),
        "registered user": make_token(uid=str(member.id), purpose="guest"),
        "deleted": make_token(uid=str(UUID(int=0)), purpose="guest"),
    }
    seen = {first, str(member.id)}
    for name, token in unusable.items():
        set_guest_cookie(browser, token)
        account = await guest_id(browser)
        assert account not in seen, name
        seen.add(account)


async def test_guest_cookie_is_not_an_access_token(app):
    browser = app.browser()
    await guest_login(browser)
    token = browser.cookies[settings.guest_cookie_name]

    response = await browser.get(
        "/users/me", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 401


async def test_a_disabled_guest_does_not_get_a_new_account(app):
    browser = app.browser()
    await guest_login(browser)
    async with app.sessions() as session:
        await session.execute(update(User).values(is_active=False))
        await session.commit()

    response = await browser.post("/auth/guest-login")

    assert response.status_code == 403
    assert response.json()["error_code"] == "USER_DISABLED"


# --- limit per network ---------------------------------------------------------


@pytest.fixture
async def full(app):
    """The API after one network has created all its guest accounts."""
    app.known = app.browser()
    for browser in (app.known, *(app.browser() for _ in range(LIMIT - 1))):
        await guest_login(browser)
    return app


async def test_new_accounts_over_the_limit_are_refused(full):
    response = await full.browser().post("/auth/guest-login")

    assert response.status_code == 429
    assert response.json()["error_code"] == "TOO_MANY_REQUESTS"
    assert "set-cookie" not in response.headers
    async with full.sessions() as session:
        guests = await session.execute(select(func.count()).select_from(User))
    assert guests.scalar_one() == LIMIT


async def test_known_browsers_and_other_networks_are_not_refused(full):
    await guest_login(full.known)
    await guest_login(full.browser(ELSEWHERE))


async def test_accounts_older_than_a_day_do_not_count(full):
    async with full.sessions() as session:
        yesterday = datetime.now(UTC) - timedelta(hours=24, minutes=1)
        await session.execute(update(User).values(created_at=yesterday))
        await session.commit()

    await guest_login(full.browser())


async def test_ipv6_addresses_in_one_network_share_the_limit(app):
    for i in range(LIMIT):
        await guest_login(app.browser(f"2600:1901:0:1::{i + 1}"))

    same = await app.browser("2600:1901:0:1::ffff").post("/auth/guest-login")
    assert same.status_code == 429
    await guest_login(app.browser("2600:1901:0:2::1"))


async def test_unresolved_addresses_are_not_limited(app):
    for _ in range(LIMIT + 1):
        await guest_login(app.browser("169.254.1.1"))
