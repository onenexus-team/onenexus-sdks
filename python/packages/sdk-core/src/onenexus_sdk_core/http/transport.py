"""Async HTTP transport with credential injection, retry, and clock observation."""

from __future__ import annotations

import asyncio
import math
import random
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

from ..credentials.model import AccessToken, ClientContext, Clock, Credentials
from .errors import parse_platform_error

#: Default logical timeout (seconds) across credential resolution, retries, and body read.
DEFAULT_TIMEOUT: float = 30.0

#: Default TCP/TLS connect timeout (seconds) per attempt.
DEFAULT_CONNECT_TIMEOUT: float = 10.0

#: Default maximum retry count after the initial attempt.
DEFAULT_MAX_RETRIES: int = 2

#: Default upper cap on retry backoff and ``Retry-After`` waits.
DEFAULT_MAX_RETRY_DELAY: timedelta = timedelta(seconds=5)

#: Header carrying the per-operation idempotency key on mutating platform calls.
IDEMPOTENCY_KEY_HEADER = "X-Nx1-Idempotency-Key"

_IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{16,128}$")
_SAFE_RETRY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

#: HTTP statuses retried automatically by the platform transport on replayable
#: requests (safe methods or requests carrying ``X-Nx1-Idempotency-Key``).
#: ``401`` is handled separately: the transport invalidates the refused token, re-resolves
#: credentials once after observing the server ``Date`` header, and retries only if the
#: access token changed.
RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})


def validate_endpoint(
    value: str,
    name: str = "endpoint",
    *,
    allow_query: bool = True,
    strip_trailing_slash: bool = True,
    allow_insecure_http: bool = False,
) -> str:
    """Validate and canonicalize an SDK endpoint URL.

    Accepts ``https://`` URLs and loopback ``http://`` URLs (``localhost``,
    ``127.0.0.1``, ``::1``). Set ``allow_insecure_http=True`` only for trusted
    in-cluster HTTP endpoints. Always rejects embedded credentials, fragments,
    and (when ``allow_query=False``) query strings.
    """
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty URL.")
    trimmed = value.strip()
    parsed = urlsplit(trimmed)
    try:
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{name} has an invalid port: {value!r}") from exc

    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if scheme not in {"https", "http"} or not host:
        raise ValueError(f"{name} must be an absolute https:// URL (or loopback http://).")
    if scheme == "http" and not allow_insecure_http and host not in _LOOPBACK_HOSTS:
        raise ValueError(f"{name} must use https:// unless targeting a loopback host.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{name} must not contain userinfo credentials.")
    if parsed.fragment:
        raise ValueError(f"{name} must not contain a URL fragment.")
    if not allow_query and parsed.query:
        raise ValueError(f"{name} must not contain a query string.")
    return trimmed.rstrip("/") if strip_trailing_slash else trimmed


def validate_idempotency_key(key: str | None = None) -> str:
    """Return a validated idempotency key, generating a fresh UUID hex when ``None``."""
    if key is None:
        return uuid4().hex
    if not isinstance(key, str) or _IDEMPOTENCY_KEY_PATTERN.fullmatch(key) is None:
        raise ValueError(
            f"{IDEMPOTENCY_KEY_HEADER} must match ^[A-Za-z0-9_.-]{{16,128}}$."
        )
    return key


def default_httpx_timeout(
    timeout: float | None = DEFAULT_TIMEOUT,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
) -> httpx.Timeout:
    """Build a finite :class:`httpx.Timeout` with a bounded connect timeout."""
    _validate_timeout(timeout, "timeout")
    _validate_timeout(connect_timeout, "connect_timeout")
    if timeout is None:
        return httpx.Timeout(None, connect=connect_timeout)
    return httpx.Timeout(timeout, connect=min(timeout, connect_timeout))


def _validate_timeout(value: float | None, name: str) -> None:
    if value is None:
        return
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError(f"{name} must be a positive finite number or None.")


@dataclass(frozen=True, slots=True)
class RetryConfig:
    """Retry policy: exponential backoff with full jitter, capped per attempt."""

    limit: int = DEFAULT_MAX_RETRIES
    base_delay: timedelta = timedelta(milliseconds=300)
    backoff_limit: timedelta = DEFAULT_MAX_RETRY_DELAY

    def __post_init__(self) -> None:
        if isinstance(self.limit, bool) or self.limit < 0:
            raise ValueError("RetryConfig.limit must be >= 0.")
        if self.base_delay < timedelta(0):
            raise ValueError("RetryConfig.base_delay must be >= 0.")
        if self.backoff_limit < timedelta(0):
            raise ValueError("RetryConfig.backoff_limit must be >= 0.")


@runtime_checkable
class Transport(Protocol):
    """The request surface generated client code depends on."""

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        ...


async def send_authorized_request(
    http: httpx.AsyncClient,
    credentials: Credentials,
    context: ClientContext,
    retry: RetryConfig,
    *,
    method: str,
    build_request: Callable[[AccessToken], httpx.Request],
    headers: Mapping[str, str] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,  # noqa: ASYNC109
    pinned_token: AccessToken | None = None,
    allow_401_retry: bool = True,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> httpx.Response:
    """Execute one logical authorized request with deadline, retries, and clock observation.

    Credential errors raised by :meth:`Credentials.resolve` (``StaleCredentialsError``
    / ``AuthenticationError``) propagate immediately without consuming retries.
    Every ``401`` to a request that carried a token invalidates that token on
    credentials exposing ``invalidate(token)``, even when the 401 is not retried.
    """
    _validate_timeout(timeout, "timeout")
    has_idempotency_key = _validate_request_idempotency_header(headers)
    is_safe_method = method.upper() in _SAFE_RETRY_METHODS
    deadline = time.monotonic() + timeout if timeout is not None else None

    token: AccessToken | None = pinned_token
    refreshed_401 = False
    attempt = 0

    async with asyncio.timeout(timeout):
        while True:
            if token is None:
                token = await credentials.resolve(context)

            request = build_request(token)
            if not has_idempotency_key:
                has_idempotency_key = _validate_request_idempotency_header(request.headers)

            try:
                response = await http.send(request, auth=None, follow_redirects=False)
            except httpx.TransportError as exc:
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("OneNexus HTTP request timed out.") from exc
                can_retry_transport = (
                    isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                    or is_safe_method
                    or has_idempotency_key
                )
                if not can_retry_transport or attempt >= retry.limit:
                    raise
                attempt += 1
                delay = _retry_delay(attempt, retry)
                if deadline is not None and time.monotonic() + delay >= deadline:
                    raise TimeoutError("OneNexus HTTP request timed out.") from exc
                await sleep(delay)
                token = pinned_token
                continue

            observe_server_date(context.clock, response)

            if response.is_success:
                return response

            # Tell the credential its token was refused, so the re-resolve below (or the
            # next request) gets a new one. An empty token is the Kiota no-token sentinel.
            if response.status_code == 401 and token.access_token:
                _invalidate(credentials, token)

            if (
                response.status_code == 401
                and allow_401_retry
                and pinned_token is None
                and not refreshed_401
                and attempt < retry.limit
            ):
                refreshed_401 = True
                try:
                    # After invalidating, this can mint a new token, which can fail. send()
                    # without stream=True has already read and closed the response; closing
                    # it here keeps that true if streaming is ever enabled.
                    replacement = await credentials.resolve(context)
                except BaseException:
                    await response.aclose()
                    raise
                if replacement.access_token != token.access_token:
                    await response.aclose()
                    token = replacement
                    attempt += 1
                    continue

            can_retry_status = is_safe_method or has_idempotency_key
            if (
                can_retry_status
                and response.status_code in RETRYABLE_STATUS
                and attempt < retry.limit
            ):
                retry_after = parse_retry_after(
                    response.headers.get("retry-after"),
                    context.clock.server_now(),
                )
                if retry_after is not None:
                    if retry_after > retry.backoff_limit.total_seconds():
                        await response.aread()
                        raise parse_platform_error(response)
                    delay = retry_after
                else:
                    delay = _retry_delay(attempt + 1, retry)

                if deadline is not None and time.monotonic() + delay >= deadline:
                    await response.aclose()
                    raise TimeoutError("OneNexus HTTP request timed out.")
                await response.aclose()
                attempt += 1
                token = pinned_token
                await sleep(delay)
                continue

            await response.aread()
            raise parse_platform_error(response)


async def send_authorized(
    http: httpx.AsyncClient,
    credentials: Credentials,
    context: ClientContext,
    retry: RetryConfig,
    *,
    method: str,
    url: str,
    json: Any = None,
    params: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,  # noqa: ASYNC109
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> httpx.Response:
    """Resolve credentials, send the request, and retry retryable failures."""
    base_headers = dict(headers or {})
    query_params = dict(params) if params is not None else None

    def build_request(token: AccessToken) -> httpx.Request:
        request_headers = dict(base_headers)
        request_headers["Authorization"] = f"{token.token_type} {token.access_token}"
        return http.build_request(
            method,
            url,
            json=json,
            params=query_params,
            headers=request_headers,
        )

    return await send_authorized_request(
        http,
        credentials,
        context,
        retry,
        method=method,
        build_request=build_request,
        headers=base_headers,
        timeout=timeout,
        sleep=sleep,
    )


def _invalidate(credentials: Credentials, token: AccessToken) -> None:
    """Call ``credentials.invalidate(token)`` when the credential supports it.

    ``invalidate`` is optional and not part of the runtime-checkable ``Credentials``
    protocol, so custom credentials without it keep working.
    """
    invalidate = getattr(credentials, "invalidate", None)
    if callable(invalidate):
        invalidate(token)


def _validate_request_idempotency_header(headers: Mapping[str, str] | None) -> bool:
    if not headers:
        return False
    for name, value in headers.items():
        if name.lower() == IDEMPOTENCY_KEY_HEADER.lower():
            validate_idempotency_key(value)
            return True
    return False


def _retry_delay(attempt: int, retry: RetryConfig) -> float:
    """Full-jitter exponential backoff in seconds, clamped before jittering."""
    base_seconds = retry.base_delay.total_seconds()
    ceiling = min(base_seconds * (2 ** (attempt - 1)), retry.backoff_limit.total_seconds())
    return float(random.random() * ceiling)


def parse_retry_after(header_value: str | None, now: datetime) -> float | None:
    """Parse an HTTP ``Retry-After`` header (delta-seconds or HTTP-date) into seconds."""
    if not header_value:
        return None
    stripped = header_value.strip()
    if not stripped:
        return None
    try:
        numeric = float(stripped)
    except ValueError:
        pass
    else:
        return numeric if math.isfinite(numeric) and numeric >= 0 else None
    try:
        retry_at = parsedate_to_datetime(stripped)
    except (TypeError, ValueError):
        return None
    retry_at = retry_at.replace(tzinfo=UTC) if retry_at.tzinfo is None else retry_at.astimezone(UTC)
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    return max(0.0, (retry_at - now_utc).total_seconds())


def observe_server_date(clock: Clock, response: httpx.Response) -> None:
    """Observe the HTTP ``Date`` header from ``response`` into ``clock``, if valid."""
    header = response.headers.get("date")
    if header is None:
        return
    try:
        server_date: datetime = parsedate_to_datetime(header)
    except (TypeError, ValueError):
        return
    if server_date.tzinfo is None:
        server_date = server_date.replace(tzinfo=UTC)
    clock.observe_server_time(server_date)


__all__ = [
    "DEFAULT_CONNECT_TIMEOUT",
    "DEFAULT_MAX_RETRIES",
    "DEFAULT_MAX_RETRY_DELAY",
    "DEFAULT_TIMEOUT",
    "IDEMPOTENCY_KEY_HEADER",
    "RETRYABLE_STATUS",
    "RetryConfig",
    "Transport",
    "default_httpx_timeout",
    "observe_server_date",
    "parse_retry_after",
    "send_authorized",
    "send_authorized_request",
    "validate_endpoint",
    "validate_idempotency_key",
]
