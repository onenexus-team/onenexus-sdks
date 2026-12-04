"""Web-identity file credentials — federated workload-to-platform tokens."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from . import _oidc
from .errors import AuthenticationError
from .model import AccessToken, ClientContext

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk

#: Custom OAuth grant type CAS recognises for the workload-identity file exchange.
WORKLOAD_IDENTITY_GRANT_TYPE = "urn:onenexus:params:oauth:grant-type:workload-identity"

#: Custom ``subject_token_type`` value for workload-identity file tokens.
WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"

#: Neutral default mount path for the runtime-projected workload-identity token.
DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH = "/var/run/secrets/onenexus/token"  # noqa: S105


class WorkloadIdentityFileCredentials:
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
        self._issuer = _oidc.resolve_required_issuer(
            issuer=issuer,
            sdk=sdk,
            server_metadata=server_metadata,
            owner="WorkloadIdentityFileCredentials",
        )
        self._token_path = Path(token_path)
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

    async def _mint(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        form = self._build_token_form(await asyncio.to_thread(self._read_identity_token))
        async with _oidc.async_oidc_http(self._sdk, self._transport) as http:
            metadata = await self._discovery.resolve(http, context.clock)
            payload = await _oidc.request_token(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _mint_sync(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        form = self._build_token_form(self._read_identity_token())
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
    "WorkloadIdentityFileCredentials",
]
