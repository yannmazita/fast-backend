# src.common.dependencies
import hashlib
import ipaddress

from fastapi import Request


def get_anonymous_fingerprint(request: Request) -> str:
    """Computes a weak anonymous deduplication hash."""
    raw = (
        f"{request.client.host if request.client else 'unknown'}"
        f"|{request.headers.get('user-agent', '')}"
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def get_client_network(request: Request) -> str | None:
    """Returns the public network a request comes from, for per-network limits.

    An IPv4 address counts by itself. IPv6 addresses count per /64, because a
    single device can use any address in its /64.

    Returns:
        The network, or None if the address is not public. That is the case in
        local development, and when the visitor's address could not be resolved
        (see OriginAuthMiddleware): a limit would then apply to all visitors
        together.
    """
    try:
        address = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return None

    if isinstance(address, ipaddress.IPv6Address):
        # Every IPv4-mapped address is in the same /64.
        address = address.ipv4_mapped or address
    if not address.is_global:
        return None

    prefix = 64 if address.version == 6 else 32
    return str(ipaddress.ip_network((address, prefix), strict=False))
