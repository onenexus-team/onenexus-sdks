"""Internal OIDC/OAuth helpers shared by the active credential implementations.

Not part of the public API.
"""

from __future__ import annotations

import asyncio
import math
import secrets
import threading
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import jwt

from ..http.transport import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_TIMEOUT,
    default_httpx_timeout,
    observe_server_date,
    validate_endpoint,
)
from .errors import AuthenticationError
from .model import AccessToken, Clock

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk

#: OAuth error codes that indicate the credential source itself was rejected.
_AUTH_FAILURE_ERRORS = frozenset(
    {"invalid_client", "invalid_grant", "unauthorized_client", "access_denied", "invalid_scope"}
)

#: Fallback access-token lifetime when the server omits ``expires_in``
#: (the OAuth 2.0 default per RFC 6749 §5.1).
_DEFAULT_EXPIRES_IN = timedelta(hours=1)

#: A usable cached token this close to expiry is renewed early (clamped to half its lifetime).
_RENEWAL_WINDOW = timedelta(minutes=5)

#: No renewal starts this soon after a failed refresh, and a cached token younger than this
#: is not invalidated: at most one token request per interval when a new token does not help.
_MIN_REFRESH_INTERVAL = timedelta(seconds=10)

JWT_BEARER_ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
CLIENT_ASSERTION_JWT_TYPE = "client-authentication+jwt"


@dataclass(frozen=True, slots=True)
class ServerMetadata:
    """The subset of an OIDC discovery document the SDK needs."""

    issuer: str
    token_endpoint: str

    @classmethod
    def from_document(
        cls,
        document: dict[str, Any],
        *,
        expected_issuer: str | None = None,
    ) -> ServerMetadata:
        if not isinstance(document, dict):
            raise AuthenticationError("OIDC discovery document must be a JSON object.")
        raw_issuer = document.get("issuer")
        raw_token_endpoint = document.get("token_endpoint")
        if not isinstance(raw_issuer, str) or not raw_issuer.strip():
            raise AuthenticationError("OIDC discovery document is missing a valid issuer.")
        if not isinstance(raw_token_endpoint, str) or not raw_token_endpoint.strip():
            raise AuthenticationError(
                "OIDC discovery document is missing a valid token_endpoint."
            )
        issuer = raw_issuer.strip().rstrip("/")
        if expected_issuer is not None and issuer != expected_issuer.strip().rstrip("/"):
            raise AuthenticationError(
                f"OIDC discovery issuer mismatch: expected {expected_issuer!r}, got {issuer!r}."
            )
        try:
            token_endpoint = validate_endpoint(
                raw_token_endpoint,
                "token_endpoint",
                allow_query=True,
                strip_trailing_slash=False,
            )
        except ValueError as exc:
            raise AuthenticationError(str(exc)) from exc
        return cls(issuer=issuer, token_endpoint=token_endpoint)


@dataclass(frozen=True, slots=True)
class ParsedTokenGrant:
    """Validated token endpoint response ready to commit to credential state."""

    access_token: AccessToken
    lifetime: timedelta
    refresh_token: str | None
    id_token: str | None
    scopes: tuple[str, ...]


class _AsyncWaiter:
    """Queued async refresh waiter handed ownership via ``loop.call_soon_threadsafe``."""

    __slots__ = ("future", "handed_off", "loop")

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.future: asyncio.Future[None] = loop.create_future()
        self.handed_off = False


class TokenCache:
    """Thread-safe, event-loop-agnostic single-flight cache for :class:`AccessToken`.

    - Never binds an ``asyncio.Lock`` in ``__init__`` so one credential works across
      multiple ``asyncio.run(...)`` event loops.
    - Coalesces concurrent async refreshes per loop behind a shared future and
      per-caller waiter futures so cancelling one caller never cancels another,
      abandoned failures never log warnings, and ``asyncio.eager_task_factory``
      cannot re-enter ``_state_lock``.
    - Serializes concurrent sync and async refreshes without blocking executor
      threads on async waits, and fails fast if ``get_or_refresh_sync`` is called
      on the event loop that owns an in-flight async refresh.
    - Renews a usable token inside the renewal window while no refresh runs and none
      failed recently. An async caller starts the renewal as a background task and
      returns the current token; a sync caller, with nothing to run it in, runs the
      renewal itself and keeps the current token if it fails. Other callers do not
      wait. See "Renewal and rejected tokens" in the repository README.
    """

    def __init__(
        self,
        initial: AccessToken | None = None,
        initial_lifetime: timedelta | None = None,
        can_refresh: Callable[[], bool] = lambda: True,
    ) -> None:
        self._state_lock = threading.Lock()
        self._refresh_cond = threading.Condition(self._state_lock)
        self._refresh_busy = False
        self._async_waiters: deque[_AsyncWaiter] = deque()
        self._cached: AccessToken | None = initial
        self._cached_lifetime: timedelta | None = initial_lifetime
        self._in_flight: dict[asyncio.AbstractEventLoop, asyncio.Future[AccessToken]] = {}
        self._refresh_owner_loop: asyncio.AbstractEventLoop | None = None
        # Strong references to running refresh tasks: the loop keeps only weak ones, and
        # a background renewal has no caller awaiting it.
        self._refresh_tasks: set[asyncio.Task[AccessToken]] = set()
        self._can_refresh = can_refresh
        # Ages are read on the clock that stamped them, since invalidate() gets none.
        # An initial token has no stamp and counts as old.
        self._stored_at: tuple[Clock, datetime] | None = None
        self._failed_at: tuple[Clock, datetime] | None = None
        self._rejected = False

    @property
    def cached(self) -> AccessToken | None:
        with self._state_lock:
            return self._cached

    def _usable_locked(self, clock: Clock, leeway: timedelta) -> tuple[AccessToken | None, bool]:
        """Return the cached token if usable (else ``None``) and whether it is due for renewal."""
        token = self._cached
        if token is None or self._rejected:
            return None, False
        renewal = _RENEWAL_WINDOW
        if self._cached_lifetime is not None:
            half = self._cached_lifetime / 2
            leeway, renewal = min(leeway, half), min(renewal, half)
        remaining = token.expires_at - clock.server_now()
        if remaining <= leeway:
            return None, False
        return token, remaining <= renewal

    def _renewal_eligible_locked(self) -> bool:
        """Whether a caller holding a token due for renewal should run the refresh itself."""
        return (
            not self._refresh_busy
            and not self._in_flight
            and (self._failed_at is None or not _recent(self._failed_at))
            and self._can_refresh()
        )

    def _store_locked(self, clock: Clock, token: AccessToken, lifetime: timedelta | None) -> None:
        self._cached = token
        self._cached_lifetime = lifetime
        self._stored_at = (clock, clock.server_now())
        self._failed_at = None
        self._rejected = False

    def invalidate(self, token: AccessToken) -> None:
        """Stop using ``token`` if it is the cached one, old enough, and can be replaced.

        Never raises, blocks, or starts a refresh; the next caller waits for one.
        """
        with self._state_lock:
            cached = self._cached
            if (
                cached is None
                or cached.access_token != token.access_token
                or (self._stored_at is not None and _recent(self._stored_at))
                or not self._can_refresh()
            ):
                return
            self._rejected = True

    async def get_or_refresh(
        self,
        clock: Clock,
        leeway: timedelta,
        refresher: Callable[[], Awaitable[tuple[AccessToken, timedelta | None]]],
        *,
        timeout: float | None = None,  # noqa: ASYNC109
    ) -> AccessToken:
        loop = asyncio.get_running_loop()
        leader = False
        with self._state_lock:
            current, due = self._usable_locked(clock, leeway)
            # A usable token is returned at once, unless it is due for renewal and this
            # caller is eligible to start the renewal. Eligibility means no future is in
            # flight, so the renewing caller always leads a new one below.
            if current is not None and not (due and self._renewal_eligible_locked()):
                return current
            shared = self._in_flight.get(loop)
            if shared is None or shared.done():
                shared = loop.create_future()
                self._in_flight[loop] = shared
                leader = True

        if leader:
            # Start the refresh task outside _state_lock so eager_task_factory
            # cannot re-enter _state_lock synchronously on the current thread.
            shared.add_done_callback(_consume_future_exception)
            try:
                task = loop.create_task(
                    self._run_async_refresh(
                        loop,
                        clock,
                        leeway,
                        refresher,
                        renewal=current is not None,
                        timeout=timeout,
                    )
                )
            except BaseException as exc:
                with self._state_lock:
                    if self._in_flight.get(loop) is shared:
                        del self._in_flight[loop]
                if not shared.done():
                    shared.set_exception(exc)
                raise

            with self._state_lock:
                self._refresh_tasks.add(task)

            def _finish(done_task: asyncio.Task[AccessToken]) -> None:
                with self._state_lock:
                    self._refresh_tasks.discard(done_task)
                    if self._in_flight.get(loop) is shared:
                        del self._in_flight[loop]
                if not shared.done():
                    if done_task.cancelled():
                        shared.cancel()
                    elif (exc := done_task.exception()) is not None:
                        shared.set_exception(exc)
                    else:
                        shared.set_result(done_task.result())
                elif not done_task.cancelled():
                    _ = done_task.exception()

            if task.done():
                _finish(task)
            else:
                task.add_done_callback(_finish)

        if current is not None:
            # The renewal runs in the background: this caller keeps the current token,
            # and a failed renewal reaches no caller.
            return current
        return await _await_shared_future(loop, shared)

    async def _acquire_refresh_async(self, loop: asyncio.AbstractEventLoop) -> None:
        with self._state_lock:
            if not self._refresh_busy:
                self._refresh_busy = True
                self._refresh_owner_loop = loop
                return
            waiter = _AsyncWaiter(loop)
            self._async_waiters.append(waiter)

        try:
            await waiter.future
        except BaseException:
            with self._state_lock:
                if waiter.handed_off:
                    waiter.handed_off = False
                    self._release_refresh_locked()
                else:
                    try:
                        self._async_waiters.remove(waiter)
                    except ValueError:
                        pass
            raise

    def _complete_async_waiter(self, waiter: _AsyncWaiter) -> None:
        with self._state_lock:
            if not waiter.handed_off:
                return
            if waiter.future.done():
                waiter.handed_off = False
                self._release_refresh_locked()
                return
            waiter.future.set_result(None)

    def _release_refresh_locked(self) -> None:
        while self._async_waiters:
            waiter = self._async_waiters.popleft()
            if waiter.loop.is_closed():
                continue
            waiter.handed_off = True
            self._refresh_busy = True
            self._refresh_owner_loop = waiter.loop
            try:
                waiter.loop.call_soon_threadsafe(self._complete_async_waiter, waiter)
                return
            except RuntimeError:
                waiter.handed_off = False
                continue
        self._refresh_busy = False
        self._refresh_owner_loop = None
        self._refresh_cond.notify_all()

    async def _run_async_refresh(
        self,
        loop: asyncio.AbstractEventLoop,
        clock: Clock,
        leeway: timedelta,
        refresher: Callable[[], Awaitable[tuple[AccessToken, timedelta | None]]],
        *,
        renewal: bool,
        timeout: float | None = None,  # noqa: ASYNC109
    ) -> AccessToken:
        acquired = False
        try:
            async with asyncio.timeout(timeout):
                await self._acquire_refresh_async(loop)
                acquired = True
                with self._state_lock:
                    # Another refresh may have finished meanwhile. Waiters take any usable
                    # token; a renewal still replaces one that is due.
                    fresh, due = self._usable_locked(clock, leeway)
                    if fresh is not None and not (renewal and due):
                        return fresh
                token, lifetime = await refresher()
                with self._state_lock:
                    self._store_locked(clock, token, lifetime)
                return token
        except Exception:
            with self._state_lock:
                self._failed_at = (clock, clock.server_now())
            raise
        finally:
            if acquired:
                with self._state_lock:
                    self._release_refresh_locked()

    def get_or_refresh_sync(
        self,
        clock: Clock,
        leeway: timedelta,
        refresher: Callable[[], tuple[AccessToken, timedelta | None]],
    ) -> AccessToken:
        try:
            running_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        with self._refresh_cond:
            current, due = self._usable_locked(clock, leeway)
            if current is not None and not (due and self._renewal_eligible_locked()):
                return current
            if running_loop is not None and (
                running_loop is self._refresh_owner_loop or running_loop in self._in_flight
            ):
                raise RuntimeError(
                    "Cannot call resolve_sync() on the event loop that owns an in-flight "
                    "async credential refresh; await resolve() instead."
                )
            # A renewing caller found no refresh busy and kept the lock, so only
            # waiters need to wait and re-check.
            while self._refresh_busy:
                self._refresh_cond.wait()
            if current is None:
                fresh, _ = self._usable_locked(clock, leeway)
                if fresh is not None:
                    return fresh
            self._refresh_busy = True
            self._refresh_owner_loop = None

        try:
            token, lifetime = refresher()
            with self._state_lock:
                self._store_locked(clock, token, lifetime)
            return token
        except Exception:
            with self._state_lock:
                self._failed_at = (clock, clock.server_now())
            # A failed renewal reaches no caller: the current token stays in use.
            if current is None:
                raise
            return current
        finally:
            with self._state_lock:
                self._release_refresh_locked()


class DiscoveryCache:
    """Caches OIDC :class:`ServerMetadata` once discovered; transient failures are not cached."""

    def __init__(
        self,
        issuer: str | None,
        metadata: ServerMetadata | None = None,
    ) -> None:
        self._issuer = issuer
        self._metadata = metadata

    @property
    def metadata(self) -> ServerMetadata | None:
        return self._metadata

    async def resolve(self, http: httpx.AsyncClient, clock: Clock) -> ServerMetadata:
        if self._metadata is None:
            assert self._issuer is not None
            self._metadata = await discover(http, self._issuer, clock=clock)
        return self._metadata

    def resolve_sync(self, http: httpx.Client, clock: Clock) -> ServerMetadata:
        if self._metadata is None:
            assert self._issuer is not None
            self._metadata = discover_sync(http, self._issuer, clock=clock)
        return self._metadata


def resolve_required_issuer(
    *,
    issuer: str | None,
    sdk: OneNexusSdk | None,
    server_metadata: ServerMetadata | None,
    owner: str,
) -> str:
    """Resolve and validate the required issuer from explicit override, SDK, or metadata."""
    if issuer is not None:
        return validate_endpoint(issuer, "issuer", allow_query=False)
    if sdk is not None:
        return sdk.resolve_issuer()
    if server_metadata is not None:
        return validate_endpoint(server_metadata.issuer, "issuer", allow_query=False)
    raise ValueError(f"{owner} requires issuer, sdk, or server_metadata.")


def refresh_timeout(sdk: OneNexusSdk | None) -> float | None:
    """Return the logical deadline (seconds) for one shared credential refresh."""
    return sdk.timeout if sdk is not None else DEFAULT_TIMEOUT


@asynccontextmanager
async def async_oidc_http(
    sdk: OneNexusSdk | None,
    transport: httpx.AsyncBaseTransport | None,
) -> AsyncIterator[httpx.AsyncClient]:
    """Borrow the SDK's shared async client or open a bounded standalone client."""
    if sdk is not None and transport is None:
        yield sdk.http_client
        return
    timeout = refresh_timeout(sdk)
    connect_timeout = sdk.connect_timeout if sdk is not None else DEFAULT_CONNECT_TIMEOUT
    async with httpx.AsyncClient(
        transport=transport,
        timeout=default_httpx_timeout(timeout, connect_timeout),
        follow_redirects=False,
    ) as client:
        yield client


@contextmanager
def sync_oidc_http(
    sdk: OneNexusSdk | None,
    sync_transport: httpx.BaseTransport | None,
) -> Iterator[httpx.Client]:
    """Borrow the SDK's shared sync client or open a bounded standalone client."""
    if sdk is not None and sync_transport is None:
        yield sdk.sync_http_client
        return
    timeout = refresh_timeout(sdk)
    connect_timeout = sdk.connect_timeout if sdk is not None else DEFAULT_CONNECT_TIMEOUT
    with httpx.Client(
        transport=sync_transport,
        timeout=default_httpx_timeout(timeout, connect_timeout),
        follow_redirects=False,
    ) as client:
        yield client


def _consume_future_exception(done: asyncio.Future[AccessToken]) -> None:
    if not done.cancelled():
        _ = done.exception()


async def _await_shared_future(
    loop: asyncio.AbstractEventLoop,
    shared: asyncio.Future[AccessToken],
) -> AccessToken:
    """Await ``shared`` without cancelling it if this caller is cancelled."""
    if shared.done():
        return shared.result()

    waiter: asyncio.Future[AccessToken] = loop.create_future()

    def _forward(done: asyncio.Future[AccessToken]) -> None:
        if waiter.done():
            return
        if done.cancelled():
            waiter.cancel()
        elif (exc := done.exception()) is not None:
            waiter.set_exception(exc)
        else:
            waiter.set_result(done.result())

    shared.add_done_callback(_forward)
    try:
        return await waiter
    finally:
        shared.remove_done_callback(_forward)


def _handle_discovery_response(
    response: httpx.Response,
    canonical_issuer: str,
    clock: Clock | None,
) -> ServerMetadata:
    if clock is not None:
        observe_server_date(clock, response)
    response.raise_for_status()
    return ServerMetadata.from_document(
        _parse_json_object(response, "discovery"),
        expected_issuer=canonical_issuer,
    )


async def discover(
    http: httpx.AsyncClient,
    issuer: str,
    *,
    clock: Clock | None = None,
) -> ServerMetadata:
    """Fetch and parse the OIDC discovery document for ``issuer``."""
    canonical = validate_endpoint(issuer, "issuer", allow_query=False)
    response = await http.get(
        canonical + "/.well-known/openid-configuration",
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    return _handle_discovery_response(response, canonical, clock)


def discover_sync(
    http: httpx.Client,
    issuer: str,
    *,
    clock: Clock | None = None,
) -> ServerMetadata:
    """Fetch and parse the OIDC discovery document for ``issuer`` synchronously."""
    canonical = validate_endpoint(issuer, "issuer", allow_query=False)
    response = http.get(
        canonical + "/.well-known/openid-configuration",
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    return _handle_discovery_response(response, canonical, clock)


async def request_token(
    http: httpx.AsyncClient,
    token_endpoint: str,
    form: dict[str, str],
    *,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """POST a token request, observing server ``Date`` and mapping rejections to errors."""
    response = await http.post(
        token_endpoint,
        data=form,
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    return _handle_token_response(response, clock=clock)


def request_token_sync(
    http: httpx.Client,
    token_endpoint: str,
    form: dict[str, str],
    *,
    clock: Clock | None = None,
) -> dict[str, Any]:
    """POST a token request synchronously, observing server ``Date`` and mapping rejections."""
    response = http.post(
        token_endpoint,
        data=form,
        headers={"Accept": "application/json"},
        follow_redirects=False,
    )
    return _handle_token_response(response, clock=clock)


def _handle_token_response(
    response: httpx.Response,
    *,
    clock: Clock | None = None,
) -> dict[str, Any]:
    if clock is not None:
        observe_server_date(clock, response)
    if response.is_success:
        return _parse_json_object(response, "token")

    error_code, error_description = _oauth_error(response)
    normalized_code = error_code.lower() if error_code is not None else None
    is_auth_rejection = response.status_code in {401, 403} or (
        response.status_code == 400
        and (normalized_code in _AUTH_FAILURE_ERRORS or normalized_code is None)
    )
    if is_auth_rejection:
        detail: str | int = error_code or response.status_code
        if error_description:
            detail = f"{detail}: {error_description}"
        raise AuthenticationError(
            f"token request rejected by the authentication authority: {detail}"
        )
    response.raise_for_status()
    return _parse_json_object(response, "token")


def to_token_grant(
    payload: dict[str, Any],
    clock: Clock,
    *,
    prior_refresh_token: str | None = None,
    prior_id_token: str | None = None,
    prior_scopes: tuple[str, ...] = (),
) -> ParsedTokenGrant:
    """Strictly validate a token-endpoint JSON object into a :class:`ParsedTokenGrant`."""
    if not isinstance(payload, dict):
        raise AuthenticationError("token endpoint returned a non-object response")

    raw_access_token = payload.get("access_token")
    if not isinstance(raw_access_token, str) or not raw_access_token.strip():
        raise AuthenticationError("token response is missing a valid access_token.")

    if "token_type" in payload:
        raw_token_type = payload["token_type"]
        if not isinstance(raw_token_type, str) or raw_token_type.lower() != "bearer":
            raise AuthenticationError(
                f"token response has unsupported token_type: {raw_token_type!r}."
            )

    if "expires_in" in payload:
        raw_expires_in = payload["expires_in"]
        if (
            isinstance(raw_expires_in, bool)
            or not isinstance(raw_expires_in, (int, float))
            or not math.isfinite(raw_expires_in)
            or raw_expires_in <= 0
        ):
            raise AuthenticationError(
                f"token response has invalid expires_in: {raw_expires_in!r}."
            )
        lifetime = timedelta(seconds=float(raw_expires_in))
    else:
        lifetime = _DEFAULT_EXPIRES_IN

    refresh_token = _optional_string_field(payload, "refresh_token", prior_refresh_token)
    id_token = _optional_string_field(payload, "id_token", prior_id_token)
    if "scope" in payload:
        raw_scope = payload["scope"]
        if raw_scope is None:
            scopes: tuple[str, ...] = ()
        elif isinstance(raw_scope, str):
            scopes = tuple(raw_scope.split())
        else:
            raise AuthenticationError("token response has non-string scope.")
    else:
        scopes = prior_scopes

    access_token = AccessToken(
        access_token=raw_access_token,
        token_type="Bearer",
        expires_at=clock.server_now() + lifetime,
    )
    return ParsedTokenGrant(
        access_token=access_token,
        lifetime=lifetime,
        refresh_token=refresh_token,
        id_token=id_token,
        scopes=scopes,
    )


def _optional_string_field(
    payload: dict[str, Any],
    field: str,
    prior: str | None,
) -> str | None:
    if field not in payload:
        return prior
    value = payload[field]
    if value is None:
        return None
    if not isinstance(value, str):
        raise AuthenticationError(f"token response has non-string {field}.")
    return value or None


def to_access_token(payload: dict[str, Any], clock: Clock) -> tuple[AccessToken, timedelta]:
    """Validate and convert a token-endpoint response into ``(AccessToken, lifetime)``."""
    grant = to_token_grant(payload, clock)
    return grant.access_token, grant.lifetime


def _recent(stamp: tuple[Clock, datetime]) -> bool:
    """Whether ``stamp`` is less than ``_MIN_REFRESH_INTERVAL`` from now, on the clock that took it.

    A stamp that far ahead of now (the server clock was corrected backwards) counts as long
    ago, so a correction cannot stall renewals or invalidation until the clock catches up.
    """
    clock, at = stamp
    return abs(clock.server_now() - at) < _MIN_REFRESH_INTERVAL


def build_client_assertion(
    *,
    issuer: str,
    client_id: str,
    signing_key: Any,
    signing_key_id: str,
    algorithm: str,
    clock: Clock,
) -> str:
    """Sign a ``private_key_jwt`` client assertion using server-corrected time."""
    now = clock.server_now()
    claims = {
        "iss": client_id,
        "sub": client_id,
        "aud": issuer,
        "jti": secrets.token_urlsafe(32),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=5),
    }
    return jwt.encode(
        claims,
        signing_key,
        algorithm=algorithm,
        headers={"kid": signing_key_id, "typ": CLIENT_ASSERTION_JWT_TYPE},
    )


def _oauth_error(response: httpx.Response) -> tuple[str | None, str | None]:
    try:
        body = response.json()
    except ValueError:
        return None, None
    if isinstance(body, dict):
        error = body.get("error")
        description = body.get("error_description")
        if isinstance(error, str):
            return error, description if isinstance(description, str) else None
    return None, None


def _parse_json_object(response: httpx.Response, label: str) -> dict[str, Any]:
    try:
        value = response.json()
    except ValueError as exc:
        raise AuthenticationError(f"{label} endpoint returned invalid JSON.") from exc
    if not isinstance(value, dict):
        raise AuthenticationError(f"{label} endpoint returned a non-object response.")
    return value
