"""Shared SDK root configuration, service catalog, and credential/client factories."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from types import MappingProxyType, TracebackType
from typing import Any, overload
from urllib.parse import urlsplit

import httpx

from .credentials._oidc import ServerMetadata
from .credentials.model import (
    DEFAULT_REFRESH_LEEWAY,
    AccessToken,
    ClientContext,
    Clock,
    SystemClock,
)
from .credentials.private_key_jwt import PrivateKeyJwtCredentials
from .credentials.token_grant import TokenGrantCredentials
from .credentials.workload_identity import (
    SubjectTokenProvider,
    WorkloadIdentityCredentials,
)
from .credentials.workload_identity_file import (
    DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH,
    WorkloadIdentityFileCredentials,
)
from .http.transport import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_TIMEOUT,
    RetryConfig,
    default_httpx_timeout,
    validate_endpoint,
)

#: Canonical catalog key for the Central Auth Service.
CAS_SERVICE_NAME = "cas"

#: Default production endpoint for the Central Auth Service.
DEFAULT_CAS_ENDPOINT = "https://auth.onenexus.cloud"

_Origin = tuple[str, str, int | None]


def _extract_origin(url: str) -> _Origin | None:
    parsed = urlsplit(url)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    return (scheme, host, port)


class ServiceCatalog:
    """Immutable, case-insensitive registry mapping OneNexus service names to endpoints."""

    __slots__ = ("_endpoints", "_insecure_origins")

    def __init__(
        self,
        endpoints: Mapping[str, str] | None = None,
        *,
        allow_insecure_http: bool = False,
    ) -> None:
        normalized: dict[str, str] = {}
        insecure: dict[str, _Origin] = {}
        if endpoints is not None:
            for name, endpoint in endpoints.items():
                key = _normalize_service_name(name)
                validated = validate_endpoint(
                    endpoint,
                    f"service endpoint {name!r}",
                    allow_query=False,
                    allow_insecure_http=allow_insecure_http,
                )
                normalized[key] = validated
                if allow_insecure_http:
                    origin = _extract_origin(validated)
                    if origin is not None and origin[0] == "http":
                        insecure[key] = origin
        self._endpoints = normalized
        self._insecure_origins = insecure

    @classmethod
    def create(
        cls,
        endpoints: Mapping[str, str] | None = None,
        *,
        allow_insecure_http: bool = False,
    ) -> ServiceCatalog:
        """Create a catalog seeded with the default CAS endpoint plus optional overrides."""
        merged: dict[str, str] = {CAS_SERVICE_NAME: DEFAULT_CAS_ENDPOINT}
        if endpoints is not None:
            merged.update(endpoints)
        return cls(merged, allow_insecure_http=allow_insecure_http)

    @classmethod
    def empty(cls) -> ServiceCatalog:
        """Create an empty service catalog with no pre-registered endpoints."""
        return cls()

    @property
    def endpoints(self) -> Mapping[str, str]:
        """Read-only view of registered service endpoints (normalized lowercase keys)."""
        return MappingProxyType(self._endpoints)

    def with_endpoint(
        self,
        service_name: str,
        endpoint: str,
        *,
        allow_insecure_http: bool = False,
    ) -> ServiceCatalog:
        """Return a new :class:`ServiceCatalog` with ``service_name`` set to ``endpoint``."""
        key = _normalize_service_name(service_name)
        validated = validate_endpoint(
            endpoint,
            f"service endpoint {service_name!r}",
            allow_query=False,
            allow_insecure_http=allow_insecure_http,
        )
        updated = dict(self._endpoints)
        updated[key] = validated
        insecure = dict(self._insecure_origins)
        if allow_insecure_http:
            origin = _extract_origin(validated)
            if origin is not None and origin[0] == "http":
                insecure[key] = origin
            else:
                insecure.pop(key, None)
        else:
            insecure.pop(key, None)
        result = ServiceCatalog.__new__(ServiceCatalog)
        result._endpoints = updated
        result._insecure_origins = insecure
        return result

    def try_get_endpoint(self, service_name: str) -> str | None:
        """Look up ``service_name`` case-insensitively, returning ``None`` if absent."""
        if not isinstance(service_name, str) or not service_name.strip():
            return None
        return self._endpoints.get(service_name.strip().lower())

    def get(self, service_name: str) -> str:
        """Look up ``service_name`` case-insensitively, raising :class:`KeyError` if absent."""
        endpoint = self.try_get_endpoint(service_name)
        if endpoint is None:
            raise KeyError(f"Service {service_name!r} is not registered in the service catalog.")
        return endpoint

    def _allows_insecure(self, url: str) -> bool:
        if not self._insecure_origins:
            return False
        origin = _extract_origin(url)
        return origin is not None and origin in self._insecure_origins.values()


class OneNexusSdk:
    """Shared root configuration and HTTP client pool for OneNexus SDK clients and credentials.

    Owns lazily created ``httpx.AsyncClient`` and ``httpx.Client`` instances (with
    bounded connect/request timeouts and redirects disabled) unless the caller supplies
    their own. Caller-supplied HTTP clients are never closed by :meth:`aclose` / :meth:`close`.
    """

    def __init__(
        self,
        *,
        services: ServiceCatalog | None = None,
        endpoints: Mapping[str, str] | None = None,
        allow_insecure_http: bool = False,
        timeout: float | None = DEFAULT_TIMEOUT,
        connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
        retry: RetryConfig | None = None,
        refresh_leeway: timedelta = DEFAULT_REFRESH_LEEWAY,
        clock: Clock | None = None,
        http_client: httpx.AsyncClient | None = None,
        sync_http_client: httpx.Client | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        # Validate timeout settings eagerly even though clients are created lazily.
        self._httpx_timeout = default_httpx_timeout(timeout, connect_timeout)
        self._timeout = timeout
        self._connect_timeout = connect_timeout
        self._allow_insecure_http = bool(allow_insecure_http)

        catalog = services if services is not None else ServiceCatalog.create()
        if endpoints is not None:
            for name, endpoint in endpoints.items():
                catalog = catalog.with_endpoint(
                    name, endpoint, allow_insecure_http=self._allow_insecure_http
                )
        self._services = catalog
        self._retry = retry if retry is not None else RetryConfig()
        self._refresh_leeway = refresh_leeway
        self._clock: Clock = clock if clock is not None else SystemClock()

        self._http_client = http_client
        self._owns_http_client = http_client is None
        self._sync_http_client = sync_http_client
        self._owns_sync_http_client = sync_http_client is None
        self._transport = transport
        self._sync_transport = sync_transport

    @property
    def services(self) -> ServiceCatalog:
        return self._services

    @property
    def allow_insecure_http(self) -> bool:
        """Whether this SDK instance permits non-loopback ``http://`` service endpoints."""
        return self._allow_insecure_http

    @property
    def timeout(self) -> float | None:
        return self._timeout

    @property
    def connect_timeout(self) -> float:
        return self._connect_timeout

    @property
    def retry(self) -> RetryConfig:
        return self._retry

    @property
    def refresh_leeway(self) -> timedelta:
        return self._refresh_leeway

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def http_client(self) -> httpx.AsyncClient:
        """Shared async HTTP client, created lazily on first access."""
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(
                timeout=self._httpx_timeout,
                transport=self._transport,
                follow_redirects=False,
            )
        return self._http_client

    @property
    def sync_http_client(self) -> httpx.Client:
        """Shared sync HTTP client, created lazily on first access."""
        if self._sync_http_client is None:
            self._sync_http_client = httpx.Client(
                timeout=self._httpx_timeout,
                transport=self._sync_transport,
                follow_redirects=False,
            )
        return self._sync_http_client

    def create_client_context(
        self, *, refresh_leeway: timedelta | None = None
    ) -> ClientContext:
        """Build a :class:`ClientContext` sharing this SDK's clock and default leeway."""
        return ClientContext(
            clock=self._clock,
            refresh_leeway=(
                refresh_leeway if refresh_leeway is not None else self._refresh_leeway
            ),
        )

    def resolve_endpoint(
        self,
        service_name: str,
        *,
        endpoint: str | None = None,
        fallback_service_name: str | None = None,
        default_endpoint: str | None = None,
    ) -> str:
        """Resolve a service endpoint using standard precedence:

        1. Explicit ``endpoint``
        2. ``services`` entry for ``service_name``
        3. ``services`` entry for ``fallback_service_name``
        4. ``default_endpoint``
        5. Raises :class:`ValueError`
        """
        if endpoint is not None:
            return validate_endpoint(
                endpoint,
                f"{service_name} endpoint",
                allow_query=False,
                allow_insecure_http=self._allow_insecure_http,
            )
        resolved = self._services.try_get_endpoint(service_name)
        if resolved is not None:
            return resolved
        if fallback_service_name is not None:
            fallback = self._services.try_get_endpoint(fallback_service_name)
            if fallback is not None:
                return fallback
        if default_endpoint is not None:
            return validate_endpoint(
                default_endpoint,
                f"{service_name} default endpoint",
                allow_query=False,
                allow_insecure_http=self._allow_insecure_http,
            )
        raise ValueError(
            f"No endpoint configured for service {service_name!r}. "
            "Pass an explicit base_url/endpoint or register it in OneNexusSdk.services."
        )

    def resolve_issuer(self, issuer: str | None = None) -> str:
        """Resolve the OIDC issuer URL (explicit override or catalog CAS endpoint).

        OIDC discovery decides where credential secrets are posted, so plain-HTTP
        service-catalog or SDK opt-ins are never inherited here. Only ``https://``
        and loopback ``http://`` issuers are permitted.
        """
        candidate = (
            issuer
            if issuer is not None
            else (self._services.try_get_endpoint(CAS_SERVICE_NAME) or DEFAULT_CAS_ENDPOINT)
        )
        return validate_endpoint(
            candidate,
            "issuer",
            allow_query=False,
            allow_insecure_http=False,
        )

    def create_token_grant_credentials(
        self,
        *,
        token: AccessToken,
        refresh_token: str | None = None,
        id_token: str | None = None,
        scopes: tuple[str, ...] = (),
        issuer: str | None = None,
        client_id: str | None = None,
        server_metadata: ServerMetadata | None = None,
        refresh_leeway: timedelta | None = None,
    ) -> TokenGrantCredentials:
        """Create :class:`TokenGrantCredentials` backed by this SDK's HTTP clients and issuer."""
        return TokenGrantCredentials(
            token=token,
            refresh_token=refresh_token,
            id_token=id_token,
            scopes=scopes,
            issuer=issuer,
            client_id=client_id,
            server_metadata=server_metadata,
            refresh_leeway=refresh_leeway,
            sdk=self,
        )

    def create_private_key_jwt_credentials(
        self,
        *,
        client_id: str,
        signing_key: Any,
        signing_key_id: str,
        issuer: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        signing_algorithm: str = "RS256",
        server_metadata: ServerMetadata | None = None,
    ) -> PrivateKeyJwtCredentials:
        """Create :class:`PrivateKeyJwtCredentials` backed by this SDK's HTTP clients and issuer."""
        return PrivateKeyJwtCredentials(
            client_id=client_id,
            signing_key=signing_key,
            signing_key_id=signing_key_id,
            issuer=issuer,
            audience=audience,
            scopes=scopes,
            signing_algorithm=signing_algorithm,
            server_metadata=server_metadata,
            sdk=self,
        )

    @overload
    def create_workload_identity_credentials(
        self,
        *,
        subject_token_provider: SubjectTokenProvider,
        issuer: str | None = None,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: ServerMetadata | None = None,
    ) -> WorkloadIdentityCredentials: ...

    @overload
    def create_workload_identity_credentials(
        self,
        *,
        subject_token_provider: None = None,
        issuer: str | None = None,
        token_path: str = DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: ServerMetadata | None = None,
    ) -> WorkloadIdentityFileCredentials: ...

    def create_workload_identity_credentials(
        self,
        *,
        issuer: str | None = None,
        token_path: str | None = None,
        subject_token_provider: SubjectTokenProvider | None = None,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: ServerMetadata | None = None,
    ) -> WorkloadIdentityCredentials:
        """Create workload identity credentials backed by this SDK's HTTP clients.

        Supply ``subject_token_provider`` for custom runtime assertions (for example,
        a SPIRE JWT-SVID) or omit it to read the mounted token file at ``token_path``.
        """
        if subject_token_provider is not None:
            if token_path is not None:
                raise ValueError("Pass either subject_token_provider or token_path, not both.")
            return WorkloadIdentityCredentials(
                subject_token_provider=subject_token_provider,
                issuer=issuer,
                client_id=client_id,
                audience=audience,
                scopes=scopes,
                server_metadata=server_metadata,
                sdk=self,
            )
        return WorkloadIdentityFileCredentials(
            issuer=issuer,
            token_path=(
                token_path if token_path is not None else DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH
            ),
            client_id=client_id,
            audience=audience,
            scopes=scopes,
            server_metadata=server_metadata,
            sdk=self,
        )

    async def aclose(self) -> None:
        """Close owned async and sync HTTP clients (never closes caller-supplied clients)."""
        if self._owns_http_client and self._http_client is not None:
            await self._http_client.aclose()
        if self._owns_sync_http_client and self._sync_http_client is not None:
            self._sync_http_client.close()

    def close(self) -> None:
        """Close the owned sync HTTP client (never closes caller-supplied clients)."""
        if self._owns_sync_http_client and self._sync_http_client is not None:
            self._sync_http_client.close()

    async def __aenter__(self) -> OneNexusSdk:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    def __enter__(self) -> OneNexusSdk:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def _normalize_service_name(name: str) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Service name must be a non-empty string.")
    return name.strip().lower()


__all__ = [
    "CAS_SERVICE_NAME",
    "DEFAULT_CAS_ENDPOINT",
    "OneNexusSdk",
    "ServiceCatalog",
]
