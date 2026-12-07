"""Credentials backed by an externally obtained token grant."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx

from ..http.transport import validate_endpoint
from . import _oidc
from .errors import StaleCredentialsError
from .model import AccessToken, ClientContext

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk


class TokenGrantCredentials:
    """Credentials seeded with a token grant obtained out-of-band.

    When refresh-token grant settings (``refresh_token`` plus ``client_id`` and
    an ``issuer``, ``sdk``, or ``server_metadata``) are supplied, refreshes
    transparently near expiry; otherwise an expired token raises
    :class:`StaleCredentialsError`.
    """

    def __init__(
        self,
        *,
        token: AccessToken,
        refresh_token: str | None = None,
        id_token: str | None = None,
        scopes: tuple[str, ...] = (),
        issuer: str | None = None,
        client_id: str | None = None,
        server_metadata: _oidc.ServerMetadata | None = None,
        refresh_leeway: timedelta | None = None,
        sdk: OneNexusSdk | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        resolved_issuer: str | None = None
        if issuer is not None:
            resolved_issuer = validate_endpoint(issuer, "issuer", allow_query=False)
        elif sdk is not None and server_metadata is None and refresh_token is not None:
            resolved_issuer = sdk.resolve_issuer()

        self._cache = _oidc.TokenCache(initial=token, can_refresh=self._can_refresh)
        self._discovery = _oidc.DiscoveryCache(resolved_issuer, server_metadata)
        self._refresh_token = refresh_token
        self._id_token = id_token
        self._scopes = scopes
        self._issuer = resolved_issuer
        self._client_id = client_id
        self._refresh_leeway = refresh_leeway
        self._sdk = sdk
        self._transport = transport
        self._sync_transport = sync_transport

    @property
    def _cached(self) -> AccessToken:
        cached = self._cache.cached
        assert cached is not None
        return cached

    @property
    def id_token(self) -> str | None:
        return self._id_token

    @property
    def scopes(self) -> tuple[str, ...]:
        return self._scopes

    async def resolve(self, context: ClientContext) -> AccessToken:
        leeway = (
            self._refresh_leeway if self._refresh_leeway is not None else context.refresh_leeway
        )
        return await self._cache.get_or_refresh(
            context.clock,
            leeway,
            lambda: self._refresh(context),
            timeout=_oidc.refresh_timeout(self._sdk),
        )

    def resolve_sync(self, context: ClientContext) -> AccessToken:
        leeway = (
            self._refresh_leeway if self._refresh_leeway is not None else context.refresh_leeway
        )
        return self._cache.get_or_refresh_sync(
            context.clock, leeway, lambda: self._refresh_sync(context)
        )

    def invalidate(self, token: AccessToken) -> None:
        """Report that a service refused ``token``, so the next resolve gets a new one.

        Takes effect only if ``token`` is the cached access token, was obtained at least
        10 seconds ago, and a refresh-token grant is configured; the refresh token is
        kept. Otherwise does nothing. Never raises, blocks, or starts a refresh.
        """
        self._cache.invalidate(token)

    def _can_refresh(self) -> bool:
        return (
            self._refresh_token is not None
            and self._client_id is not None
            and (self._issuer is not None or self._discovery.metadata is not None)
        )

    def _build_refresh_form(self) -> dict[str, str]:
        if not self._can_refresh():
            raise StaleCredentialsError(
                "TokenGrantCredentials: access token is stale and no "
                "refresh-token grant is configured."
            )
        assert self._refresh_token is not None and self._client_id is not None
        return {
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
            "client_id": self._client_id,
        }

    async def _refresh(self, context: ClientContext) -> tuple[AccessToken, timedelta | None]:
        form = self._build_refresh_form()
        async with _oidc.async_oidc_http(self._sdk, self._transport) as http:
            metadata = await self._discovery.resolve(http, context.clock)
            payload = await _oidc.request_token(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return self._apply_token_payload(payload, context)

    def _refresh_sync(self, context: ClientContext) -> tuple[AccessToken, timedelta | None]:
        form = self._build_refresh_form()
        with _oidc.sync_oidc_http(self._sdk, self._sync_transport) as http:
            metadata = self._discovery.resolve_sync(http, context.clock)
            payload = _oidc.request_token_sync(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return self._apply_token_payload(payload, context)

    def _apply_token_payload(
        self, payload: dict[str, Any], context: ClientContext
    ) -> tuple[AccessToken, timedelta]:
        grant = _oidc.to_token_grant(
            payload,
            context.clock,
            prior_refresh_token=self._refresh_token,
            prior_id_token=self._id_token,
            prior_scopes=self._scopes,
        )
        self._refresh_token = grant.refresh_token
        self._id_token = grant.id_token
        self._scopes = grant.scopes
        return grant.access_token, grant.lifetime


__all__ = ["TokenGrantCredentials"]
