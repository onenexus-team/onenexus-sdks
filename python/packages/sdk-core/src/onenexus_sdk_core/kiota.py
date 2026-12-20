"""Kiota integration for OneNexus credentials and resilient platform transport.

:func:`create_kiota_request_adapter` returns a :class:`HttpxRequestAdapter`
subclass that routes every request through :func:`send_authorized_request`,
giving Kiota clients logical timeouts, bounded retries, ``Retry-After``
handling, single-flight 401 refresh, ``Date`` clock observation (without
mutating caller ``http_client.event_hooks``), and RFC 9457 :class:`PlatformError`
parsing.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

import httpx
from kiota_abstractions.authentication.access_token_provider import AccessTokenProvider
from kiota_abstractions.authentication.allowed_hosts_validator import AllowedHostsValidator
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from kiota_abstractions.request_information import RequestInformation
from kiota_abstractions.request_option import RequestOption
from kiota_abstractions.serialization import ParseNodeFactory
from kiota_http.httpx_request_adapter import HttpxRequestAdapter
from opentelemetry import trace

from .credentials.model import AccessToken, ClientContext, Credentials, default_client_context
from .http.transport import (
    DEFAULT_TIMEOUT,
    RetryConfig,
    default_httpx_timeout,
    send_authorized_request,
)


class OneNexusAccessTokenProvider(AccessTokenProvider):
    """Kiota access-token provider backed by OneNexus ``Credentials``."""

    def __init__(
        self,
        credentials: Credentials,
        context: ClientContext,
        *,
        allowed_hosts: list[str] | None = None,
    ) -> None:
        self._credentials = credentials
        self._context = context
        self._allowed_hosts_validator = AllowedHostsValidator(allowed_hosts or [])

    async def get_authorization_token(
        self, uri: str, additional_authentication_context: dict[str, object] | None = None
    ) -> str:
        if not self._allowed_hosts_validator.is_url_host_valid(uri):
            return ""
        token = await self._credentials.resolve(self._context)
        return token.access_token

    def get_allowed_hosts_validator(self) -> AllowedHostsValidator:
        return self._allowed_hosts_validator


class PinnedTokenOption(RequestOption):
    """Kiota request option pinning a pre-resolved access token to a routed request.

    Prevents 401 re-resolve/retry so routed calls never mix a token with the wrong region.
    """

    _KEY = "onenexus.pinned_token"

    def __init__(self, token: AccessToken) -> None:
        self.token = token

    @staticmethod
    def get_key() -> str:
        return PinnedTokenOption._KEY


class _PlatformKiotaAdapter(HttpxRequestAdapter):
    """``HttpxRequestAdapter`` routed through OneNexus's resilient HTTP transport."""

    def __init__(
        self,
        *,
        credentials: Credentials,
        context: ClientContext,
        http_client: httpx.AsyncClient,
        retry: RetryConfig,
        timeout: float | None,
        allowed_hosts: list[str] | None = None,
        parse_node_factory: ParseNodeFactory | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        super().__init__(
            AnonymousAuthenticationProvider(),
            parse_node_factory=parse_node_factory,
            http_client=http_client,
        )
        self._credentials = credentials
        self._context = context
        self._retry = retry
        self._timeout = timeout
        self._allowed_hosts = AllowedHostsValidator(allowed_hosts or [])
        self._sleep = sleep

    async def get_http_response_message(
        self,
        request_info: RequestInformation,
        parent_span: trace.Span,
        claims: str = "",
    ) -> httpx.Response:
        span = self._start_local_tracing_span("get_http_response_message", parent_span)
        try:
            self.set_base_url_for_request_information(request_info)
            base_request = self.get_request_from_request_information(
                request_info, span, parent_span
            )
            base_headers = dict(base_request.headers.items())
            base_extensions = dict(base_request.extensions)
            body_bytes = base_request.content

            pinned_option = request_info.request_options.get(PinnedTokenOption.get_key())
            pinned_token: AccessToken | None = (
                pinned_option.token if isinstance(pinned_option, PinnedTokenOption) else None
            )
            has_explicit_auth = request_info.headers.contains("authorization")
            allow_host = self._allowed_hosts.is_url_host_valid(str(base_request.url))
            if pinned_token is not None and not allow_host:
                raise ValueError(
                    f"Host {base_request.url.host!r} is not in allowed_hosts for routed request."
                )
            use_token = allow_host and (pinned_token is not None or not has_explicit_auth)

            def build_request(token: AccessToken) -> httpx.Request:
                headers = {
                    key: value
                    for key, value in base_headers.items()
                    if not (
                        (use_token or not has_explicit_auth) and key.lower() == "authorization"
                    )
                }
                if use_token:
                    headers["Authorization"] = f"{token.token_type} {token.access_token}"
                request = self._http_client.build_request(
                    base_request.method,
                    base_request.url,
                    headers=headers,
                    content=body_bytes,
                    extensions=dict(base_extensions),
                )
                if not use_token and not has_explicit_auth:
                    request.headers.pop("authorization", None)
                return request

            effective_pinned = pinned_token
            if not use_token:
                # Sentinel skips credential resolution and disables 401 refresh.
                effective_pinned = AccessToken("", self._context.clock.server_now())

            resp = await send_authorized_request(
                self._http_client,
                self._credentials,
                self._context,
                self._retry,
                method=base_request.method,
                build_request=build_request,
                headers=base_headers,
                timeout=self._timeout,
                pinned_token=effective_pinned,
                allow_401_retry=use_token and pinned_token is None,
                sleep=self._sleep,
            )

            parent_span.set_attribute("http.response.status_code", resp.status_code)
            if resp.http_version:
                parent_span.set_attribute("network.protocol.name", resp.http_version)
            if content_length := resp.headers.get("Content-Length"):
                parent_span.set_attribute("http.response.body.size", content_length)
            if content_type := resp.headers.get("Content-Type"):
                parent_span.set_attribute("http.response.header.content-type", content_type)
            return resp
        finally:
            span.end()


def create_kiota_request_adapter(
    *,
    base_url: str,
    credentials: Credentials,
    context: ClientContext | None = None,
    http_client: httpx.AsyncClient | None = None,
    allowed_hosts: list[str] | None = None,
    retry: RetryConfig | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    parse_node_factory: ParseNodeFactory | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> HttpxRequestAdapter:
    """Build a Kiota ``HttpxRequestAdapter`` wired to OneNexus credentials and transport."""
    resolved_context = context or default_client_context()
    resolved_retry = retry if retry is not None else RetryConfig()
    client = (
        http_client
        if http_client is not None
        else httpx.AsyncClient(
            base_url=base_url,
            timeout=default_httpx_timeout(timeout),
            follow_redirects=False,
        )
    )
    adapter = _PlatformKiotaAdapter(
        credentials=credentials,
        context=resolved_context,
        http_client=client,
        retry=resolved_retry,
        timeout=timeout,
        allowed_hosts=allowed_hosts,
        parse_node_factory=parse_node_factory,
        sleep=sleep,
    )
    adapter.base_url = base_url
    return adapter


__all__ = [
    "OneNexusAccessTokenProvider",
    "PinnedTokenOption",
    "create_kiota_request_adapter",
]
