"""Private-key JWT (client assertion) credentials — scenario 3.1b."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

import httpx

from . import _oidc
from .model import AccessToken, ClientContext

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk


class PrivateKeyJwtCredentials:
    """Client Credentials grant authenticated with a ``private_key_jwt`` assertion.

    Structurally satisfies the :class:`Credentials` protocol.
    """

    def __init__(
        self,
        *,
        client_id: str,
        signing_key: Any,
        signing_key_id: str,
        issuer: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        signing_algorithm: str = "RS256",
        server_metadata: _oidc.ServerMetadata | None = None,
        sdk: OneNexusSdk | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._issuer = _oidc.resolve_required_issuer(
            issuer=issuer,
            sdk=sdk,
            server_metadata=server_metadata,
            owner="PrivateKeyJwtCredentials",
        )
        self._client_id = client_id
        self._signing_key = signing_key
        self._signing_key_id = signing_key_id
        self._audience = audience
        self._scopes = scopes
        self._signing_algorithm = signing_algorithm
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

    def invalidate(self, token: AccessToken) -> None:
        """Report that a service refused ``token``, so the next resolve mints a new one.

        Takes effect only if ``token`` is the cached access token and was obtained at
        least 10 seconds ago; otherwise does nothing. Never raises, blocks, or mints.
        """
        self._cache.invalidate(token)

    async def _mint(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        async with _oidc.async_oidc_http(self._sdk, self._transport) as http:
            metadata = await self._discovery.resolve(http, context.clock)
            payload = await _oidc.request_token(
                http, metadata.token_endpoint, self._build_token_form(context), clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _mint_sync(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        with _oidc.sync_oidc_http(self._sdk, self._sync_transport) as http:
            metadata = self._discovery.resolve_sync(http, context.clock)
            payload = _oidc.request_token_sync(
                http, metadata.token_endpoint, self._build_token_form(context), clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _build_token_form(self, context: ClientContext) -> dict[str, str]:
        assertion = _oidc.build_client_assertion(
            issuer=self._issuer,
            client_id=self._client_id,
            signing_key=self._signing_key,
            signing_key_id=self._signing_key_id,
            algorithm=self._signing_algorithm,
            clock=context.clock,
        )
        form = {
            "grant_type": "client_credentials",
            "client_id": self._client_id,
            "client_assertion_type": _oidc.JWT_BEARER_ASSERTION_TYPE,
            "client_assertion": assertion,
        }
        if self._audience is not None:
            form["audience"] = self._audience
        if self._scopes:
            form["scope"] = " ".join(self._scopes)
        return form


__all__ = ["PrivateKeyJwtCredentials"]
