"""Workload-identity credentials — federated workload-to-platform tokens."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from . import _oidc
from .errors import AuthenticationError
from .model import AccessToken, ClientContext

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk

#: Custom OAuth grant type CAS recognises for the workload-identity exchange.
WORKLOAD_IDENTITY_GRANT_TYPE = "urn:onenexus:params:oauth:grant-type:workload-identity"

#: Custom ``subject_token_type`` value for workload-identity JWT tokens.
WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"

#: Neutral default mount path for the runtime-projected workload-identity token.
DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH = "/var/run/secrets/onenexus/token"  # noqa: S105

#: Callable returning a fresh workload subject token (sync ``str`` or awaitable ``str``).
SubjectTokenProvider = Callable[[], str | Awaitable[str]]


class WorkloadIdentityCredentials:
    """Exchange a dynamically supplied workload subject token for a CAS access token.

    Invokes :attr:`subject_token_provider` on every mint so rotated runtime
    identities (such as SPIRE JWT-SVIDs or custom assertions) are picked up
    automatically, and caches the resulting CAS access token.
    """

    def __init__(
        self,
        *,
        subject_token_provider: SubjectTokenProvider,
        issuer: str | None = None,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: _oidc.ServerMetadata | None = None,
        sdk: OneNexusSdk | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not callable(subject_token_provider):
            raise TypeError("subject_token_provider must be callable.")
        self._issuer = _oidc.resolve_required_issuer(
            issuer=issuer,
            sdk=sdk,
            server_metadata=server_metadata,
            owner=type(self).__name__,
        )
        self._subject_token_provider = subject_token_provider
        self._client_id = client_id or None
        self._audience = audience
        self._scopes = scopes
        self._discovery = _oidc.DiscoveryCache(self._issuer, server_metadata)
        self._sdk = sdk
        self._transport = transport
        self._sync_transport = sync_transport
        self._cache = _oidc.TokenCache()

    async def resolve(self, context: ClientContext) -> AccessToken:
        return await self._cache.get_or_refresh(
            context.clock,
            context.refresh_leeway,
            lambda: self._mint(context),
            timeout=_oidc.refresh_timeout(self._sdk),
        )

    def resolve_sync(self, context: ClientContext) -> AccessToken:
        return self._cache.get_or_refresh_sync(
            context.clock, context.refresh_leeway, lambda: self._mint_sync(context)
        )

    async def _get_subject_token_async(self) -> str:
        raw = self._subject_token_provider()
        if inspect.isawaitable(raw):
            raw = await raw
        token = raw.strip() if isinstance(raw, str) else ""
        if not token:
            raise AuthenticationError(
                "Workload identity subject token provider returned an empty token."
            )
        return token

    def _get_subject_token_sync(self) -> str:
        raw = self._subject_token_provider()
        if inspect.isawaitable(raw):
            if inspect.iscoroutine(raw):
                raw.close()
            raise TypeError(
                "WorkloadIdentityCredentials.resolve_sync() requires a "
                "synchronous subject_token_provider."
            )
        token = raw.strip() if isinstance(raw, str) else ""
        if not token:
            raise AuthenticationError(
                "Workload identity subject token provider returned an empty token."
            )
        return token

    async def _mint(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        form = self._build_token_form(await self._get_subject_token_async())
        async with _oidc.async_oidc_http(self._sdk, self._transport) as http:
            metadata = await self._discovery.resolve(http, context.clock)
            payload = await _oidc.request_token(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _mint_sync(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        form = self._build_token_form(self._get_subject_token_sync())
        with _oidc.sync_oidc_http(self._sdk, self._sync_transport) as http:
            metadata = self._discovery.resolve_sync(http, context.clock)
            payload = _oidc.request_token_sync(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _build_token_form(self, identity_token: str) -> dict[str, str]:
        form = {
            "grant_type": WORKLOAD_IDENTITY_GRANT_TYPE,
            "subject_token": identity_token,
            "subject_token_type": WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
        }
        if self._client_id is not None:
            form["client_id"] = self._client_id
        if self._audience is not None:
            form["audience"] = self._audience
        if self._scopes:
            form["scope"] = " ".join(self._scopes)
        return form


class WorkloadIdentityFileCredentials(WorkloadIdentityCredentials):
    """Exchange a file-mounted identity token for a CAS access token.

    Re-reads :attr:`token_path` on each mint so rotated runtime projections are
    picked up automatically, and caches the resulting CAS access token.
    """

    def __init__(
        self,
        *,
        issuer: str | None = None,
        token_path: str = DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: _oidc.ServerMetadata | None = None,
        sdk: OneNexusSdk | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token_path = Path(token_path)
        super().__init__(
            subject_token_provider=self._read_identity_token,
            issuer=issuer,
            client_id=client_id,
            audience=audience,
            scopes=scopes,
            server_metadata=server_metadata,
            sdk=sdk,
            transport=transport,
            sync_transport=sync_transport,
        )

    async def _get_subject_token_async(self) -> str:
        return await asyncio.to_thread(self._read_identity_token)

    def _get_subject_token_sync(self) -> str:
        return self._read_identity_token()

    def _read_identity_token(self) -> str:
        token = self._token_path.read_text(encoding="utf-8").strip()
        if not token:
            raise AuthenticationError(
                f"Workload identity token file {self._token_path} is empty."
            )
        return token


__all__ = [
    "DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH",
    "WORKLOAD_IDENTITY_GRANT_TYPE",
    "WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE",
    "SubjectTokenProvider",
    "WorkloadIdentityCredentials",
    "WorkloadIdentityFileCredentials",
]
