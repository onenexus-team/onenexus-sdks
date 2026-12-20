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
import json
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

import httpx
from kiota_abstractions.authentication.access_token_provider import AccessTokenProvider
from kiota_abstractions.authentication.allowed_hosts_validator import AllowedHostsValidator
from kiota_abstractions.authentication.anonymous_authentication_provider import (
    AnonymousAuthenticationProvider,
)
from kiota_abstractions.request_information import RequestInformation
from kiota_abstractions.request_option import RequestOption
from kiota_abstractions.serialization import Parsable, ParsableFactory, ParseNode, ParseNodeFactory
from kiota_http.httpx_request_adapter import HttpxRequestAdapter
from kiota_serialization_json.json_parse_node import JsonParseNode
from kiota_serialization_json.json_parse_node import T as _TPrimitive
from opentelemetry import trace

from .credentials.model import AccessToken, ClientContext, Credentials, default_client_context
from .http.transport import (
    DEFAULT_TIMEOUT,
    RetryConfig,
    default_httpx_timeout,
    send_authorized_request,
)

_TParsable = TypeVar("_TParsable", bound=Parsable)


class PlatformJsonParseNode(JsonParseNode):
    """Kiota ``JsonParseNode`` tailored for OneNexus JSON contracts.

    Preserves strings verbatim inside ``additional_data`` (avoiding upstream
    heuristic coercion of bare dates like ``"2026-12-20"`` into ``datetime``
    and UUID strings into ``UUID``) and rejects structural JSON mismatches
    instead of silently coercing non-arrays to ``[]`` or non-objects to ``{}``.
    """

    def _create_new_node(self, node: Any) -> JsonParseNode:
        child: JsonParseNode = PlatformJsonParseNode(node)
        if self.on_before_assign_field_values:
            child.on_before_assign_field_values = self.on_before_assign_field_values
        if self.on_after_assign_field_values:
            child.on_after_assign_field_values = self.on_after_assign_field_values
        return child

    def get_object_value(self, factory: ParsableFactory[_TParsable]) -> _TParsable:
        if not isinstance(self._json_node, dict):
            target = getattr(factory, "__name__", type(factory).__name__)
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON object for {target}, got {actual}.")
        return super().get_object_value(factory)

    def get_collection_of_object_values(
        self, factory: ParsableFactory[_TParsable]
    ) -> list[_TParsable] | None:
        if not isinstance(self._json_node, list):
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON array for collection, got {actual}.")
        return super().get_collection_of_object_values(factory)

    def get_collection_of_primitive_values(
        self, primitive_type: type[_TPrimitive]
    ) -> list[_TPrimitive] | None:
        if not isinstance(self._json_node, list):
            actual = type(self._json_node).__name__
            raise ValueError(f"Expected JSON array for collection, got {actual}.")
        return super().get_collection_of_primitive_values(primitive_type)

    def try_get_anything(self, value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        if isinstance(value, list):
            return [self.try_get_anything(item) for item in value]
        if isinstance(value, dict):
            return {str(key): self.try_get_anything(val) for key, val in value.items()}
        raise ValueError(
            f"Unexpected additional value type {type(value)} during deserialization."
        )


class PlatformJsonParseNodeFactory(ParseNodeFactory):
    """Per-adapter JSON parse-node factory producing :class:`PlatformJsonParseNode`."""

    def get_valid_content_type(self) -> str:
        return "application/json"

    def get_root_parse_node(self, content_type: str, content: bytes) -> ParseNode:
        if not content_type:
            raise TypeError("Content Type cannot be null")
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json" and not media_type.endswith("+json"):
            raise TypeError(f"Expected application/json content type, got {content_type!r}")
        if not content:
            raise TypeError("Content cannot be null")
        return PlatformJsonParseNode(json.loads(content.decode("utf-8")))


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
            parse_node_factory=parse_node_factory or PlatformJsonParseNodeFactory(),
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
    "PlatformJsonParseNode",
    "PlatformJsonParseNodeFactory",
    "create_kiota_request_adapter",
]
