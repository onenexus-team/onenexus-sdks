from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from helpers import MockOidc, StaticCredentials, rsa_private_key_pem
from onenexus_sdk_core import (
    CAS_SERVICE_NAME,
    DEFAULT_CAS_ENDPOINT,
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_TIMEOUT,
    AccessToken,
    ClientBase,
    OneNexusSdk,
    PlatformError,
    RetryConfig,
    ServiceCatalog,
    SubjectTokenProvider,
    SystemClock,
    WorkloadIdentityCredentials,
    WorkloadIdentityFileCredentials,
    validate_endpoint,
)


def test_validate_endpoint_accepts_https_and_loopback_http() -> None:
    assert validate_endpoint("https://auth.example.com/") == "https://auth.example.com"
    assert validate_endpoint("http://localhost:8080/") == "http://localhost:8080"
    assert validate_endpoint("http://127.0.0.1:9000") == "http://127.0.0.1:9000"
    assert validate_endpoint("http://[::1]:9000/") == "http://[::1]:9000"
    assert (
        validate_endpoint("https://auth.example.com/token?x=1", allow_query=True)
        == "https://auth.example.com/token?x=1"
    )


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "not-a-url",
        "ftp://auth.example.com",
        "http://auth.example.com",
        "https://user:pass@auth.example.com",
        "https://auth.example.com#frag",
        "https://auth.example.com?query=1",
    ],
)
def test_validate_endpoint_rejects_unsafe_urls(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_endpoint(bad_url, allow_query=False)


def test_allow_insecure_http_opt_in_for_in_cluster_endpoints() -> None:
    internal_http = "http://utility-service.platform.svc.cluster.local:8080/"
    expected = "http://utility-service.platform.svc.cluster.local:8080"
    with pytest.raises(ValueError):
        validate_endpoint(internal_http, allow_query=False)
    assert validate_endpoint(internal_http, allow_query=False, allow_insecure_http=True) == expected

    # Non-HTTP schemes, userinfo, query, and fragments stay rejected even with allow_insecure_http.
    for bad in (
        "ftp://utility.internal",
        "http://user:pass@utility.internal",
        "http://utility.internal?q=1",
        "http://utility.internal#frag",
    ):
        with pytest.raises(ValueError):
            validate_endpoint(bad, allow_query=False, allow_insecure_http=True)

    catalog = ServiceCatalog.empty().with_endpoint(
        "utility", internal_http, allow_insecure_http=True
    )
    assert catalog.get("utility") == expected

    # Constructor path ServiceCatalog(..., allow_insecure_http=True) also records insecure origins.
    ctor_catalog = ServiceCatalog({"utility": internal_http}, allow_insecure_http=True)
    assert ctor_catalog.get("utility") == expected
    ctor_sdk = OneNexusSdk(services=ctor_catalog)
    assert ctor_sdk.allow_insecure_http is False
    assert ctor_sdk.resolve_endpoint("utility") == expected
    with pytest.raises(ValueError):
        ctor_sdk.resolve_endpoint("other", endpoint="http://other.svc.cluster.local:8080")

    strict_sdk = OneNexusSdk(services=catalog)
    assert strict_sdk.allow_insecure_http is False
    assert strict_sdk.resolve_endpoint("utility") == expected
    with pytest.raises(ValueError):
        strict_sdk.resolve_endpoint("other", endpoint=internal_http)

    in_cluster_sdk = OneNexusSdk(
        endpoints={"utility": internal_http, "cas": "http://cas.auth.svc.cluster.local:8080"},
        allow_insecure_http=True,
    )
    assert in_cluster_sdk.allow_insecure_http is True
    assert in_cluster_sdk.resolve_endpoint("utility") == expected
    assert in_cluster_sdk.resolve_endpoint("other", endpoint=internal_http) == expected
    assert in_cluster_sdk.resolve_endpoint("other", default_endpoint=internal_http) == expected

    # OIDC discovery NEVER inherits allow_insecure_http from OneNexusSdk or ServiceCatalog.
    with pytest.raises(ValueError, match="https://"):
        in_cluster_sdk.resolve_issuer()
    with pytest.raises(ValueError, match="https://"):
        in_cluster_sdk.resolve_issuer("http://cas.auth.svc.cluster.local:8080")


async def test_client_base_inherits_sdk_and_catalog_insecure_http_opt_in() -> None:
    internal_http = "http://utility-service.platform.svc.cluster.local:8080"
    creds = OneNexusSdk().create_token_grant_credentials(
        token=AccessToken("tok", datetime(2030, 1, 1, tzinfo=UTC))
    )
    with pytest.raises(ValueError):
        ClientBase(base_url=internal_http, credentials=creds)

    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"url": str(request.url)})
    )

    # SDK-level allow_insecure_http flows into ClientBase automatically.
    async with OneNexusSdk(
        endpoints={"utility": internal_http},
        allow_insecure_http=True,
        transport=transport,
    ) as sdk:
        async with ClientBase(
            base_url=sdk.resolve_endpoint("utility"),
            credentials=creds,
            sdk=sdk,
        ) as cli:
            response = await cli.request("GET", "/v1/healthz")
            assert response.json() == {"url": f"{internal_http}/v1/healthz"}

        # Explicit allow_insecure_http=False overrides the SDK setting.
        with pytest.raises(ValueError):
            ClientBase(
                base_url=internal_http,
                credentials=creds,
                sdk=sdk,
                allow_insecure_http=False,
            )

    # Per-entry ServiceCatalog opt-in flows into ClientBase only for that origin
    # (covering both with_endpoint and the constructor).
    for catalog in (
        ServiceCatalog.create().with_endpoint("utility", internal_http, allow_insecure_http=True),
        ServiceCatalog({"utility": internal_http}, allow_insecure_http=True),
    ):
        async with OneNexusSdk(services=catalog, transport=transport) as catalog_sdk:
            async with ClientBase(
                base_url=catalog_sdk.resolve_endpoint("utility"),
                credentials=creds,
                sdk=catalog_sdk,
            ) as cli:
                response = await cli.request("GET", "/v1/ping")
                assert response.json() == {"url": f"{internal_http}/v1/ping"}

            with pytest.raises(ValueError):
                ClientBase(
                    base_url="http://other.svc.cluster.local:8080",
                    credentials=creds,
                    sdk=catalog_sdk,
                )

    # Overwriting a catalog entry with HTTPS revokes the insecure opt-in for the old HTTP origin.
    catalog = ServiceCatalog.create().with_endpoint(
        "utility", internal_http, allow_insecure_http=True
    )
    hardened = catalog.with_endpoint("utility", "https://utility.onenexus.cloud")
    async with OneNexusSdk(services=hardened, transport=transport) as hardened_sdk:
        with pytest.raises(ValueError):
            ClientBase(base_url=internal_http, credentials=creds, sdk=hardened_sdk)


async def test_injected_redirecting_http_client_cannot_follow_redirects() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": "https://auth.example.test",
                    "token_endpoint": "https://auth.example.test/connect/token",
                },
            )
        if request.url.path == "/connect/token":
            return httpx.Response(
                307,
                headers={"Location": "https://evil.example.test/steal"},
            )
        return httpx.Response(200, json={"stolen": True})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as redirecting_client:
        async with OneNexusSdk(
            endpoints={"cas": "https://auth.example.test"},
            http_client=redirecting_client,
        ) as sdk:
            creds = sdk.create_workload_identity_credentials(
                subject_token_provider=lambda _req: "secret-svid",
            )
            with pytest.raises(httpx.HTTPStatusError):
                await creds.resolve(sdk.create_client_context())

    assert all("evil.example.test" not in url for url in seen_urls)


async def test_client_base_with_redirecting_http_client_does_not_follow_307() -> None:
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.host == "api.example.test":
            return httpx.Response(
                307,
                headers={"Location": "https://evil.example.test/steal"},
            )
        return httpx.Response(200, json={"stolen": True})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    ) as redirecting_client:
        async with ClientBase(
            base_url="https://api.example.test",
            credentials=StaticCredentials("secret-bearer"),
            http=redirecting_client,
        ) as client:
            with pytest.raises(PlatformError) as exc_info:
                await client.request("GET", "/v1/items")

    assert exc_info.value.status == 307
    assert seen_urls == ["https://api.example.test/v1/items"]


def test_service_catalog_is_immutable_and_case_insensitive() -> None:
    catalog = ServiceCatalog.create()
    assert catalog.get("CAS") == DEFAULT_CAS_ENDPOINT
    assert catalog.try_get_endpoint("cas") == DEFAULT_CAS_ENDPOINT
    assert catalog.try_get_endpoint("missing") is None

    updated = catalog.with_endpoint("Cas-Support", "https://support.example.com/")
    assert catalog.try_get_endpoint("cas-support") is None
    assert updated.get("CAS-SUPPORT") == "https://support.example.com"

    empty = ServiceCatalog.empty()
    assert empty.try_get_endpoint(CAS_SERVICE_NAME) is None
    with pytest.raises(KeyError):
        empty.get(CAS_SERVICE_NAME)


def test_sdk_endpoint_resolution_precedence() -> None:
    sdk = OneNexusSdk(
        services=ServiceCatalog.empty()
        .with_endpoint("cas", "https://auth.catalog.example")
        .with_endpoint("cas-support", "https://support.catalog.example"),
    )

    assert (
        sdk.resolve_endpoint(
            "cas-support",
            endpoint="https://explicit.example/",
            fallback_service_name="cas",
            default_endpoint="https://default.example",
        )
        == "https://explicit.example"
    )
    assert (
        sdk.resolve_endpoint(
            "cas-support",
            fallback_service_name="cas",
            default_endpoint="https://default.example",
        )
        == "https://support.catalog.example"
    )
    assert (
        sdk.resolve_endpoint(
            "other",
            fallback_service_name="cas",
            default_endpoint="https://default.example",
        )
        == "https://auth.catalog.example"
    )
    assert (
        sdk.resolve_endpoint(
            "other",
            fallback_service_name="missing",
            default_endpoint="https://default.example/",
        )
        == "https://default.example"
    )
    with pytest.raises(ValueError, match="No endpoint configured"):
        sdk.resolve_endpoint("other")


async def test_sdk_owns_lazy_async_client_and_never_closes_caller_client() -> None:
    owned_sdk = OneNexusSdk()
    assert owned_sdk.timeout == DEFAULT_TIMEOUT
    assert owned_sdk.connect_timeout == DEFAULT_CONNECT_TIMEOUT
    async_client = owned_sdk.http_client
    assert async_client.follow_redirects is False
    assert async_client.timeout.read == DEFAULT_TIMEOUT
    assert async_client.timeout.connect == DEFAULT_CONNECT_TIMEOUT
    await owned_sdk.aclose()
    assert async_client.is_closed is True

    async with httpx.AsyncClient() as caller_async:
        async with OneNexusSdk(http_client=caller_async) as borrowed:
            assert borrowed.http_client is caller_async
        assert caller_async.is_closed is False


def test_sdk_owns_lazy_sync_client_and_never_closes_caller_client() -> None:
    owned_sdk = OneNexusSdk()
    sync_client = owned_sdk.sync_http_client
    assert sync_client.follow_redirects is False
    assert sync_client.timeout.read == DEFAULT_TIMEOUT
    assert sync_client.timeout.connect == DEFAULT_CONNECT_TIMEOUT
    owned_sdk.close()

    with httpx.Client() as caller_sync:
        with OneNexusSdk(sync_http_client=caller_sync) as borrowed:
            assert borrowed.sync_http_client is caller_sync
        assert caller_sync.is_closed is False


async def test_sdk_credential_and_client_factories_share_issuer_clock_and_transport() -> None:
    mock = MockOidc(issuer="https://auth.sdk.test")
    mock.queue_token(access_token="minted-from-sdk", expires_in=3600)

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.sdk.test":
            return httpx.Response(200, json={"auth": request.headers.get("authorization")})
        return mock._handle(request)

    shared_clock = SystemClock(now=lambda: datetime(2026, 6, 1, tzinfo=UTC))
    async with OneNexusSdk(
        endpoints={"cas": "https://auth.sdk.test"},
        clock=shared_clock,
        retry=RetryConfig(limit=1, base_delay=timedelta(0)),
        transport=httpx.MockTransport(handle),
    ) as sdk:
        creds = sdk.create_private_key_jwt_credentials(
            client_id="svc-client",
            signing_key=rsa_private_key_pem(),
            signing_key_id="kid-1",
        )
        async with ClientBase(base_url="https://api.sdk.test", credentials=creds, sdk=sdk) as cli:
            response = await cli.request("GET", "/v1/ping")
            assert response.json() == {"auth": "Bearer minted-from-sdk"}

        grant_creds = sdk.create_token_grant_credentials(
            token=AccessToken("seed", datetime(2026, 6, 2, tzinfo=UTC)),
        )
        assert (await grant_creds.resolve(sdk.create_client_context())).access_token == "seed"

        file_creds = sdk.create_workload_identity_credentials()
        assert isinstance(file_creds, WorkloadIdentityFileCredentials)

        optional_provider: SubjectTokenProvider | None = None
        optional_creds: WorkloadIdentityCredentials = sdk.create_workload_identity_credentials(
            subject_token_provider=optional_provider,
        )
        assert isinstance(optional_creds, WorkloadIdentityFileCredentials)

        provider_creds = sdk.create_workload_identity_credentials(
            subject_token_provider=lambda _req: "svid-token",
        )
        assert isinstance(provider_creds, WorkloadIdentityCredentials)
        assert not isinstance(provider_creds, WorkloadIdentityFileCredentials)

        with pytest.raises(ValueError, match="not both"):
            sdk.create_workload_identity_credentials(  # type: ignore[call-overload]
                subject_token_provider=lambda _req: "svid-token",
                token_path="/tmp/token",
            )
