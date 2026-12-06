"""Base class for generated OneNexus service clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit

import httpx

from .credentials.model import ClientContext, Credentials, default_client_context
from .http.transport import (
    DEFAULT_TIMEOUT,
    RetryConfig,
    default_httpx_timeout,
    send_authorized,
    validate_endpoint,
)
from .sdk import OneNexusSdk, _extract_origin


class ClientBase:
    """Owns the credential context and async HTTP transport for a service client.

    Concrete clients (generated or hand-written) subclass this and bind generated
    operation functions to :meth:`request`. Construction is cheap and performs no
    network I/O.

    Satisfies the :class:`onenexus_sdk_core.http.Transport` protocol, so generated
    operations accept an instance as their transport argument.
    """

    def __init__(
        self,
        *,
        base_url: str,
        credentials: Credentials,
        sdk: OneNexusSdk | None = None,
        context: ClientContext | None = None,
        refresh_leeway: timedelta | None = None,
        retry: RetryConfig | None = None,
        timeout: float | None = DEFAULT_TIMEOUT,
        http: httpx.AsyncClient | None = None,
        allow_insecure_http: bool | None = None,
    ) -> None:
        effective_allow_insecure = (
            allow_insecure_http
            if allow_insecure_http is not None
            else (
                sdk.allow_insecure_http or sdk.services._allows_insecure(base_url)
                if sdk is not None
                else False
            )
        )
        self._allow_insecure_http = effective_allow_insecure
        self._base_url = validate_endpoint(
            base_url,
            "base_url",
            allow_query=False,
            allow_insecure_http=effective_allow_insecure,
        )
        self._base_origin = _extract_origin(self._base_url)
        self._credentials = credentials
        if context is not None:
            ctx = context
        elif sdk is not None:
            ctx = sdk.create_client_context(refresh_leeway=refresh_leeway)
        else:
            ctx = default_client_context()
        if refresh_leeway is not None:
            ctx = replace(ctx, refresh_leeway=refresh_leeway)
        self._context = ctx
        self._retry = (
            retry
            if retry is not None
            else (sdk.retry if sdk is not None else RetryConfig())
        )
        self._timeout = timeout if timeout is not DEFAULT_TIMEOUT or sdk is None else sdk.timeout

        if http is not None:
            self._owns_http = False
            self._http = http
        elif sdk is not None:
            self._owns_http = False
            self._http = sdk.http_client
        else:
            self._owns_http = True
            self._http = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=default_httpx_timeout(self._timeout),
                follow_redirects=False,
            )

    def _resolve_request_url(self, path: str) -> str:
        parsed = urlsplit(path)
        if parsed.scheme.lower() in {"http", "https"} or parsed.netloc:
            validated = validate_endpoint(
                path,
                "request path",
                allow_query=True,
                strip_trailing_slash=False,
                allow_insecure_http=self._allow_insecure_http,
            )
            if _extract_origin(validated) != self._base_origin:
                raise ValueError(
                    "Refusing to send bearer credentials to an origin different from base_url."
                )
            return validated
        return f"{self._base_url}/{path.lstrip('/')}"

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Send an authorized request through the platform transport."""
        url = self._resolve_request_url(path)
        return await send_authorized(
            self._http,
            self._credentials,
            self._context,
            self._retry,
            method=method,
            url=url,
            json=json,
            params=params,
            headers=headers,
            timeout=self._timeout,
        )

    async def aclose(self) -> None:
        """Close the owned HTTP client, if this instance created it."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> ClientBase:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()


__all__ = ["ClientBase"]
