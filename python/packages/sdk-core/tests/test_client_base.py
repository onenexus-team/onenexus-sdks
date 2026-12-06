from __future__ import annotations

from datetime import timedelta

import httpx
import pytest

from helpers import StaticCredentials
from onenexus_sdk_core import ClientBase
from onenexus_sdk_core.http import Transport


def test_client_base_satisfies_transport_protocol() -> None:
    client = ClientBase(
        base_url="https://api.test",
        credentials=StaticCredentials(),
        http=httpx.AsyncClient(base_url="https://api.test"),
    )
    assert isinstance(client, Transport)


async def test_request_returns_response_with_auth() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"value": 42})

    http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.test"
    )
    async with ClientBase(
        base_url="https://api.test", credentials=StaticCredentials("at-1"), http=http
    ) as client:
        response = await client.request("POST", "/api/Get", json={"q": 1})

    assert response.json() == {"value": 42}
    assert requests[0].headers["authorization"] == "Bearer at-1"


async def test_request_allows_same_origin_and_colon_paths_and_rejects_cross_origin() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="https://api.test"
    ) as http:
        async with ClientBase(
            base_url="https://api.test", credentials=StaticCredentials("secret-token"), http=http
        ) as client:
            ok = await client.request("GET", "https://api.test:443/v1/items/?cursor=abc")
            assert ok.json() == {"ok": True}

            colon_rel = await client.request("POST", "users:batchGet")
            assert colon_rel.json() == {"ok": True}

            colon_query = await client.request("GET", "items:search?q=1")
            assert colon_query.json() == {"ok": True}

            for bad_path in (
                "https://evil.test/v1/items",
                "HTTPS://evil.test/v1/items",
                "http://api.test/v1/items",
                "//evil.test/v1/items",
                "ftp://evil.test/v1/items",
                "https://api.test:8443/v1/items",
            ):
                with pytest.raises(ValueError):
                    await client.request("GET", bad_path)

    assert seen_urls == [
        "https://api.test/v1/items/?cursor=abc",
        "https://api.test/users:batchGet",
        "https://api.test/items:search?q=1",
    ]


async def test_client_level_refresh_leeway_threads_into_context() -> None:
    # A non-default refresh_leeway is accepted and applied to the client context.
    http = httpx.AsyncClient(base_url="https://api.test")
    client = ClientBase(
        base_url="https://api.test",
        credentials=StaticCredentials(),
        refresh_leeway=timedelta(seconds=90),
        http=http,
    )
    assert client._context.refresh_leeway == timedelta(seconds=90)
    await client.aclose()
