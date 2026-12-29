# src.common.origin_auth
"""Origin authentication for requests arriving through the edge proxy.

The edge proxy (Cloudflare) injects a shared secret as the ``x-origin-auth``
header. Requests without a valid secret are rejected with 403 before any
routing, CORS or application code runs, on every path.

Only after the secret has been verified are ``X-Forwarded-*`` headers trusted,
so a caller bypassing the proxy cannot spoof its client IP or scheme. Uvicorn's
own proxy header handling must be disabled (``proxy_headers=False``), otherwise
it would apply those headers before this check.
"""

import hashlib
import hmac
import ipaddress

import structlog
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

logger = structlog.get_logger(__name__)

ORIGIN_AUTH_HEADER = b"x-origin-auth"
_FORWARDED_FOR_HEADER = b"x-forwarded-for"
_FORWARDED_PROTO_HEADER = b"x-forwarded-proto"
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_WS_POLICY_VIOLATION = 1008


class OriginAuthMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        secret: str,
        trusted_hops: int,
        previous_secret: str | None = None,
    ) -> None:
        """
        Args:
            secret: Current shared secret (ORIGIN_AUTH).
            trusted_hops: Proxies that append to X-Forwarded-For.
            previous_secret: Secret being rotated out (ORIGIN_AUTH_PREVIOUS),
                also accepted so the edge can switch values without 403s.
        """
        secrets = [secret] if previous_secret is None else [secret, previous_secret]
        if any(not value.strip() for value in secrets):
            raise ValueError("Origin authentication secrets must not be empty")
        if trusted_hops < 1:
            raise ValueError("trusted_hops must be at least 1")

        self.app = app
        self._trusted_hops = trusted_hops
        # Comparing fixed-length digests keeps the comparison constant-time
        # without leaking the secret's length.
        self._expected_digests = [
            hashlib.sha256(value.encode()).digest() for value in secrets
        ]

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        if not self._is_authorized(scope["headers"]):
            client = scope.get("client")
            logger.warning(
                "Rejected request without valid origin authentication",
                type=scope["type"],
                path=scope.get("path"),
                peer=client[0] if client else None,
            )
            await self._reject(scope, receive, send)
            return

        scope = dict(scope)
        scope["headers"] = [
            (name, value)
            for name, value in scope["headers"]
            if name != ORIGIN_AUTH_HEADER
        ]
        self._apply_forwarded_headers(scope)

        await self.app(scope, receive, send)

    def _is_authorized(self, headers: list[tuple[bytes, bytes]]) -> bool:
        values = [value for name, value in headers if name == ORIGIN_AUTH_HEADER]
        provided = values[0] if len(values) == 1 else b""

        provided_digest = hashlib.sha256(provided).digest()
        # Compare against every configured secret (a list, not a generator,
        # so a match on the first does not skip the others).
        matches = [
            hmac.compare_digest(provided_digest, expected)
            for expected in self._expected_digests
        ]
        return any(matches) and len(values) == 1

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            # Closing before accept makes the server answer the handshake with 403.
            await send({"type": "websocket.close", "code": _WS_POLICY_VIOLATION})
            return

        response = JSONResponse({"detail": "Forbidden"}, status_code=403)
        await response(scope, receive, send)

    def _apply_forwarded_headers(self, scope: Scope) -> None:
        forwarded_for: list[str] = []
        forwarded_proto: str | None = None

        for name, value in scope["headers"]:
            if name == _FORWARDED_FOR_HEADER:
                forwarded_for.append(value.decode("latin-1"))
            elif name == _FORWARDED_PROTO_HEADER:
                forwarded_proto = value.decode("latin-1")

        if forwarded_proto is not None:
            proto = forwarded_proto.split(",")[-1].strip().lower()
            if proto in _ALLOWED_SCHEMES:
                if scope["type"] == "websocket":
                    proto = proto.replace("http", "ws")
                scope["scheme"] = proto

        if forwarded_for:
            client_ip = self._client_ip(",".join(forwarded_for))
            if client_ip is not None:
                scope["client"] = (client_ip, 0)

    def _client_ip(self, forwarded_for: str) -> str | None:
        # Each trusted proxy appends the address it received the request from,
        # so the client is the entry `trusted_hops` positions from the right.
        # Anything further left was supplied by the caller and is ignored.
        entries = [entry.strip() for entry in forwarded_for.split(",")]
        if len(entries) < self._trusted_hops:
            self._log_unresolved("too_few_entries", len(entries))
            return None

        try:
            client_ip = str(ipaddress.ip_address(entries[-self._trusted_hops]))
        except ValueError:
            self._log_unresolved("invalid_address", len(entries))
            return None

        logger.debug(
            "Resolved client IP from X-Forwarded-For",
            client_ip=client_ip,
            forwarded_for_entries=len(entries),
            trusted_hops=self._trusted_hops,
        )
        return client_ip

    def _log_unresolved(self, reason: str, entries: int) -> None:
        # A steady stream of these means FORWARDED_TRUSTED_HOPS does not match
        # the proxy chain. The raw header is not logged: its left part is
        # caller-controlled.
        logger.warning(
            "Could not resolve client IP from X-Forwarded-For",
            reason=reason,
            forwarded_for_entries=entries,
            trusted_hops=self._trusted_hops,
        )
