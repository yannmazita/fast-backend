import hmac
from contextlib import asynccontextmanager

import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect
from structlog.testing import capture_logs

from src.common.origin_auth import OriginAuthMiddleware

SECRET = "0123456789abcdef0123456789abcdef"
FORBIDDEN = {"detail": "Forbidden"}
# Starlette's TestClient connects from this pseudo address.
PEER = "testclient"


def make_app(
    trusted_hops: int = 2, previous_secret: str | None = None
) -> tuple[Starlette, dict]:
    state = {"calls": 0, "lifespan": False}

    async def echo(request: Request):
        state["calls"] += 1
        return JSONResponse(
            {
                "client": request.client.host if request.client else None,
                "scheme": request.url.scheme,
                "has_origin_auth": "x-origin-auth" in request.headers,
            }
        )

    async def ws(websocket: WebSocket):
        await websocket.accept()
        await websocket.send_text("ok")
        await websocket.close()

    @asynccontextmanager
    async def lifespan(app):
        state["lifespan"] = True
        yield

    app = Starlette(
        routes=[
            Route("/echo", echo, methods=["GET", "POST"]),
            WebSocketRoute("/ws", ws),
        ],
        lifespan=lifespan,
    )
    app.add_middleware(
        OriginAuthMiddleware,
        secret=SECRET,
        trusted_hops=trusted_hops,
        previous_secret=previous_secret,
    )
    return app, state


@pytest.fixture
def app_state():
    return make_app()


@pytest.fixture
def client(app_state):
    app, _ = app_state
    with TestClient(app) as c:
        yield c


def auth(**extra: str) -> dict[str, str]:
    return {"x-origin-auth": SECRET, **extra}


# --- Rejection -----------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/echo"),
        ("POST", "/echo"),
        ("GET", "/does-not-exist"),
        ("GET", "/docs"),
        ("GET", "/openapi.json"),
    ],
)
def test_missing_header_is_forbidden_on_every_path(client, app_state, method, path):
    response = client.request(method, path)

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert app_state[1]["calls"] == 0


def test_cors_preflight_without_header_is_forbidden(client):
    response = client.options(
        "/echo",
        headers={
            "origin": "https://evil.example",
            "access-control-request-method": "POST",
        },
    )

    assert response.status_code == 403
    assert response.json() == FORBIDDEN


@pytest.mark.parametrize(
    "value",
    [
        "",
        "wrong",
        SECRET[:-1],
        SECRET + "0",
        SECRET.upper(),
        f" {SECRET}",
    ],
)
def test_wrong_header_is_forbidden(client, app_state, value):
    response = client.get("/echo", headers={"x-origin-auth": value})

    assert response.status_code == 403
    assert response.json() == FORBIDDEN
    assert app_state[1]["calls"] == 0


def test_duplicate_header_is_forbidden(client, app_state):
    response = client.get(
        "/echo",
        headers=[("x-origin-auth", SECRET), ("x-origin-auth", SECRET)],
    )

    assert response.status_code == 403
    assert app_state[1]["calls"] == 0


def test_forwarded_headers_are_ignored_on_rejected_requests(client, app_state):
    response = client.get(
        "/echo",
        headers={
            "x-forwarded-for": "203.0.113.7, 172.70.0.1",
            "x-forwarded-proto": "https",
        },
    )

    assert response.status_code == 403
    assert app_state[1]["calls"] == 0


def test_websocket_without_header_is_rejected(client):
    with (
        pytest.raises(WebSocketDisconnect) as exc_info,
        client.websocket_connect("/ws"),
    ):
        pass

    assert exc_info.value.code == 1008


def test_comparison_is_constant_time(client, mocker):
    spy = mocker.spy(hmac, "compare_digest")

    client.get("/echo", headers={"x-origin-auth": "wrong"})
    client.get("/echo", headers=auth())

    assert spy.call_count == 2
    for call in spy.call_args_list:
        provided, expected = call.args
        # Digests of equal length, so the comparison never leaks the secret length.
        assert len(provided) == len(expected) == 32


# --- Rotation ------------------------------------------------------------

PREVIOUS = "fedcba9876543210fedcba9876543210"


@pytest.fixture
def rotating_client():
    app, state = make_app(previous_secret=PREVIOUS)
    with TestClient(app) as c:
        yield c, state


@pytest.mark.parametrize("value", [SECRET, PREVIOUS])
def test_current_and_previous_secrets_are_accepted(rotating_client, value):
    client, state = rotating_client

    response = client.get("/echo", headers={"x-origin-auth": value})

    assert response.status_code == 200
    assert response.json()["has_origin_auth"] is False
    assert state["calls"] == 1


def test_other_values_are_rejected_during_rotation(rotating_client):
    client, state = rotating_client

    response = client.get("/echo", headers={"x-origin-auth": "wrong"})

    assert response.status_code == 403
    assert state["calls"] == 0


def test_previous_secret_is_rejected_without_rotation(client, app_state):
    _, state = app_state

    response = client.get("/echo", headers={"x-origin-auth": PREVIOUS})

    assert response.status_code == 403
    assert state["calls"] == 0


def test_rotation_compares_every_secret(rotating_client, mocker):
    client, _ = rotating_client
    spy = mocker.spy(hmac, "compare_digest")

    # A match on the first secret must not skip the second comparison.
    client.get("/echo", headers=auth())

    assert spy.call_count == 2


@pytest.mark.parametrize("previous", ["", "   "])
def test_rejects_blank_previous_secret(previous):
    with pytest.raises(ValueError):
        OriginAuthMiddleware(
            None, secret=SECRET, trusted_hops=2, previous_secret=previous
        )


# --- Acceptance ----------------------------------------------------------


def test_valid_header_is_accepted_and_stripped(client, app_state):
    response = client.get("/echo", headers=auth())

    assert response.status_code == 200
    assert response.json()["has_origin_auth"] is False
    assert app_state[1]["calls"] == 1


def test_websocket_with_header_is_accepted(client):
    with client.websocket_connect("/ws", headers=auth()) as websocket:
        assert websocket.receive_text() == "ok"


def test_lifespan_passes_through(app_state):
    app, state = app_state

    with TestClient(app):
        pass

    assert state["lifespan"] is True


# --- Forwarded headers (trusted only after the check passes) -------------


def test_without_forwarded_headers_peer_is_kept(client):
    body = client.get("/echo", headers=auth()).json()

    assert body["client"] == PEER
    assert body["scheme"] == "http"


@pytest.mark.parametrize(
    ("xff", "expected"),
    [
        # Cloudflare appends the visitor, Cloud Run appends Cloudflare.
        ("203.0.113.7, 172.70.0.1", "203.0.113.7"),
        # Caller-supplied entries on the left are ignored.
        ("198.51.100.9, 10.0.0.1, 203.0.113.7, 172.70.0.1", "203.0.113.7"),
        ("2001:db8::1, 172.70.0.1", "2001:db8::1"),
        # Too short for the configured hop count: keep the socket peer.
        ("172.70.0.1", PEER),
        # Not an IP address: keep the socket peer.
        ("198.51.100.9, not-an-ip, 172.70.0.1", PEER),
        ("198.51.100.9, , 172.70.0.1", PEER),
    ],
)
def test_client_ip_from_trusted_hop(client, xff, expected):
    body = client.get("/echo", headers=auth(**{"x-forwarded-for": xff})).json()

    assert body["client"] == expected


RESOLVED = "Resolved client IP from X-Forwarded-For"
UNRESOLVED = "Could not resolve client IP from X-Forwarded-For"


def test_resolved_client_ip_is_logged_at_debug(client):
    with capture_logs() as logs:
        client.get(
            "/echo", headers=auth(**{"x-forwarded-for": "203.0.113.7, 172.70.0.1"})
        )

    assert [e for e in logs if e["event"] == RESOLVED] == [
        {
            "event": RESOLVED,
            "log_level": "debug",
            "client_ip": "203.0.113.7",
            "forwarded_for_entries": 2,
            "trusted_hops": 2,
        }
    ]
    assert not [e for e in logs if e["event"] == UNRESOLVED]


@pytest.mark.parametrize(
    ("xff", "entries", "reason"),
    [
        ("172.70.0.1", 1, "too_few_entries"),
        ("198.51.100.9, not-an-ip, 172.70.0.1", 3, "invalid_address"),
    ],
)
def test_unresolvable_forwarded_for_is_logged_as_warning(client, xff, entries, reason):
    with capture_logs() as logs:
        client.get("/echo", headers=auth(**{"x-forwarded-for": xff}))

    warnings = [e for e in logs if e["event"] == UNRESOLVED]
    assert warnings == [
        {
            "event": UNRESOLVED,
            "log_level": "warning",
            "reason": reason,
            "forwarded_for_entries": entries,
            "trusted_hops": 2,
        }
    ]
    # The raw header may hold caller-supplied data; it is never logged.
    assert xff not in str(warnings)


def test_no_forwarded_for_logs_nothing(client):
    with capture_logs() as logs:
        client.get("/echo", headers=auth())

    assert not [e for e in logs if e["event"] in (RESOLVED, UNRESOLVED)]


def test_multiple_forwarded_for_headers_are_joined(client):
    body = client.get(
        "/echo",
        headers=[
            ("x-origin-auth", SECRET),
            ("x-forwarded-for", "198.51.100.9"),
            ("x-forwarded-for", "203.0.113.7, 172.70.0.1"),
        ],
    ).json()

    assert body["client"] == "203.0.113.7"


def test_single_trusted_hop_uses_rightmost_entry():
    app, _ = make_app(trusted_hops=1)

    with TestClient(app) as client:
        body = client.get(
            "/echo",
            headers=auth(**{"x-forwarded-for": "198.51.100.9, 203.0.113.7"}),
        ).json()

    assert body["client"] == "203.0.113.7"


@pytest.mark.parametrize(
    ("proto", "expected"),
    [
        ("https", "https"),
        ("http", "http"),
        ("http, https", "https"),
        ("javascript", "http"),
        ("", "http"),
    ],
)
def test_forwarded_proto(client, proto, expected):
    body = client.get("/echo", headers=auth(**{"x-forwarded-proto": proto})).json()

    assert body["scheme"] == expected


# --- Construction --------------------------------------------------------


@pytest.mark.parametrize("secret", ["", "   "])
def test_rejects_blank_secret(secret):
    with pytest.raises(ValueError):
        OriginAuthMiddleware(make_app()[0], secret=secret, trusted_hops=2)


def test_rejects_invalid_trusted_hops():
    with pytest.raises(ValueError):
        OriginAuthMiddleware(make_app()[0], secret=SECRET, trusted_hops=0)
