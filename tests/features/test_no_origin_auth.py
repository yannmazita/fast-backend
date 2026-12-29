"""Local development without an edge proxy, and so without ORIGIN_AUTH."""

import httpx


async def test_requests_are_served(client):
    assert (await client.get("/docs")).status_code == 200


async def test_forwarded_addresses_are_not_trusted(api):
    from fastapi import Request

    seen = []

    async def record(request: Request):
        seen.append(request.client.host)

    api.add_api_route("/client-address", record)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(api, client=("192.0.2.1", 0)),
            base_url="https://test",
            headers={"x-forwarded-for": "203.0.113.7, 203.0.113.8"},
        ) as client:
            await client.get("/client-address")
    finally:
        api.router.routes.pop()

    assert seen == ["192.0.2.1"]
