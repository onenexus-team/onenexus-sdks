"""Workload-identity credentials — federated workload-to-platform tokens."""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

import httpx

from . import _oidc
from .errors import AuthenticationError
from .model import AccessToken, ClientContext

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk

#: Custom OAuth grant type CAS recognises for the workload-identity exchange.
WORKLOAD_IDENTITY_GRANT_TYPE = "urn:onenexus:params:oauth:grant-type:workload-identity"

#: Standard RFC 8693 ``subject_token_type`` value for JWT workload-identity tokens.
WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:jwt"


@dataclass(frozen=True, slots=True)
class SubjectTokenRequest:
    """Context passed to a :data:`SubjectTokenProvider` on each credential mint."""

    #: Remaining timeout budget in seconds when the provider is invoked, or ``None`` if unbounded.
    timeout: float | None = None
    #: Absolute :func:`time.monotonic` deadline for the refresh, or ``None`` if unbounded.
    deadline: float | None = None


#: Callable returning a fresh workload subject token for a single mint attempt.
#:
#: Receives a :class:`SubjectTokenRequest` carrying the remaining refresh timeout
#: and monotonic deadline. An ``async def`` function or an object with an
#: ``async def __call__`` method is awaited directly on the running event loop;
#: any other callable is offloaded to a worker thread via :func:`asyncio.to_thread`
#: during ``resolve()`` and should return ``str`` (or a bare coroutine that does
#: not require a running event loop at creation time).
SubjectTokenProvider = (
    Callable[[SubjectTokenRequest], str] | Callable[[SubjectTokenRequest], Awaitable[str]]
)


def _is_async_callable(fn: object) -> bool:
    """Return True for async functions, partials, and instances with ``async def __call__``."""
    return inspect.iscoroutinefunction(fn) or (
        callable(fn)
        and not inspect.isfunction(fn)
        and not inspect.ismethod(fn)
        and inspect.iscoroutinefunction(type(fn).__call__)
    )


def _start_deadline(sdk: OneNexusSdk | None) -> float | None:
    total = _oidc.refresh_timeout(sdk)
    return None if total is None else time.monotonic() + total


def _build_subject_token_request(deadline: float | None) -> SubjectTokenRequest:
    if deadline is None:
        return SubjectTokenRequest(timeout=None, deadline=None)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(
            "Workload identity credential refresh timed out before invoking subject_token_provider."
        )
    return SubjectTokenRequest(timeout=remaining, deadline=deadline)


def _check_subject_token(raw: object) -> str:
    if not isinstance(raw, str):
        raise TypeError(
            f"Workload identity subject token provider must return str, got {type(raw).__name__}."
        )
    token = raw.strip()
    if not token:
        raise AuthenticationError(
            "Workload identity subject token provider returned an empty token."
        )
    return token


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

    def invalidate(self, token: AccessToken) -> None:
        """Report that a service refused ``token``, so the next resolve mints a new one.

        Takes effect only if ``token`` is the cached access token and was obtained at
        least 10 seconds ago; otherwise does nothing. Never raises, blocks, or mints.
        """
        self._cache.invalidate(token)

    async def _get_subject_token_async(self, request: SubjectTokenRequest) -> str:
        provider = self._subject_token_provider
        if _is_async_callable(provider):
            result = provider(request)
            raw: object = await result if inspect.isawaitable(result) else result
        else:
            # Offload synchronous providers (e.g. file reads or blocking SPIRE gRPC calls)
            # so they do not stall the event loop or defeat refresh_timeout.
            raw = await asyncio.to_thread(provider, request)
            if inspect.isawaitable(raw):
                raw = await raw
        return _check_subject_token(raw)

    def _get_subject_token_sync(self, request: SubjectTokenRequest) -> str:
        provider = self._subject_token_provider
        if _is_async_callable(provider):
            raise TypeError(
                "WorkloadIdentityCredentials.resolve_sync() requires a "
                "synchronous subject_token_provider."
            )
        raw = provider(request)
        if inspect.isawaitable(raw):
            if inspect.iscoroutine(raw):
                raw.close()
            raise TypeError(
                "WorkloadIdentityCredentials.resolve_sync() requires a "
                "synchronous subject_token_provider."
            )
        return _check_subject_token(raw)

    async def _mint(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        deadline = _start_deadline(self._sdk)
        async with _oidc.async_oidc_http(self._sdk, self._transport) as http:
            # Resolve discovery first so issuer validation fails fast without minting
            # unused subject tokens.
            metadata = await self._discovery.resolve(http, context.clock)
            request = _build_subject_token_request(deadline)
            form = self._build_token_form(await self._get_subject_token_async(request))
            payload = await _oidc.request_token(
                http, metadata.token_endpoint, form, clock=context.clock
            )
        return _oidc.to_access_token(payload, context.clock)

    def _mint_sync(self, context: ClientContext) -> tuple[AccessToken, timedelta]:
        deadline = _start_deadline(self._sdk)
        with _oidc.sync_oidc_http(self._sdk, self._sync_transport) as http:
            # Resolve discovery first so issuer validation fails fast without minting
            # unused subject tokens.
            metadata = self._discovery.resolve_sync(http, context.clock)
            request = _build_subject_token_request(deadline)
            form = self._build_token_form(self._get_subject_token_sync(request))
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


__all__ = [
    "WORKLOAD_IDENTITY_GRANT_TYPE",
    "WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE",
    "SubjectTokenProvider",
    "SubjectTokenRequest",
    "WorkloadIdentityCredentials",
]
