"""The saved CAS session of `nexusai login` and the credentials that keep it fresh.

CAS rotates the refresh token on every refresh and treats a replayed one as theft:
it revokes every token of the sign-in. Concurrent `nexusai` processes therefore
take turns through a lock file, and each one reads the session again under the
lock before refreshing, so the next process always sees the newest token.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO

import httpx
from onenexus_sdk_core import AccessToken, AuthenticationError, ClientContext

from . import oauth

SESSION_VERSION = 1
# Longer than one refresh can take with the default HTTP timeout.
LOCK_TIMEOUT_SECONDS = 35.0
HTTP_TIMEOUT_SECONDS = 30.0
# A refused token younger than this is kept, as in the sdk-core credentials.
INVALIDATE_MIN_AGE = timedelta(seconds=10)


class SessionEndedError(AuthenticationError):
    """CAS no longer accepts the saved session; the person must sign in again."""


@dataclass(frozen=True, slots=True)
class SavedSession:
    issuer: str
    method: str
    token_endpoint: str
    revocation_endpoint: str | None
    userinfo_endpoint: str | None
    access_token: str
    expires_at: datetime
    lifetime_seconds: int
    refresh_token: str
    client_id: str = oauth.CLIENT_ID
    version: int = SESSION_VERSION

    @classmethod
    def from_tokens(cls, metadata: oauth.ServerMetadata, tokens: oauth.TokenSet, *, method: str) -> SavedSession:
        assert tokens.refresh_token is not None
        return cls(
            issuer=metadata.issuer,
            method=method,
            token_endpoint=metadata.token_endpoint,
            revocation_endpoint=metadata.revocation_endpoint,
            userinfo_endpoint=metadata.userinfo_endpoint,
            access_token=tokens.access_token,
            expires_at=tokens.expires_at,
            lifetime_seconds=int(tokens.lifetime.total_seconds()),
            refresh_token=tokens.refresh_token,
        )

    def refreshed(self, tokens: oauth.TokenSet) -> SavedSession:
        return replace(
            self,
            access_token=tokens.access_token,
            expires_at=tokens.expires_at,
            lifetime_seconds=int(tokens.lifetime.total_seconds()),
            # CAS may leave the refresh token out; the old one then stays valid (RFC 6749 section 6).
            refresh_token=tokens.refresh_token or self.refresh_token,
        )

    def is_fresh(self, now: datetime, leeway: timedelta) -> bool:
        # Refresh once fewer than `leeway` remain, or once half the lifetime passed for a short-lived token.
        window = min(leeway, timedelta(seconds=self.lifetime_seconds) / 2)
        return self.expires_at - now > window

    def to_json(self) -> str:
        value: dict[str, Any] = asdict(self)
        value["expires_at"] = self.expires_at.astimezone(UTC).isoformat()
        return json.dumps(value, indent=2) + "\n"

    @classmethod
    def from_json(cls, text: str) -> SavedSession:
        try:
            value = json.loads(text)
            if value.get("version") != SESSION_VERSION:
                raise ValueError("unsupported session version")
            expires_at = datetime.fromisoformat(str(value["expires_at"]))
            if expires_at.tzinfo is None:
                raise ValueError("expires_at has no time zone")
            return cls(
                issuer=_required(value, "issuer"),
                method=_required(value, "method"),
                token_endpoint=_required(value, "token_endpoint"),
                revocation_endpoint=_optional(value, "revocation_endpoint"),
                userinfo_endpoint=_optional(value, "userinfo_endpoint"),
                access_token=_required(value, "access_token"),
                expires_at=expires_at,
                lifetime_seconds=int(value["lifetime_seconds"]),
                refresh_token=_required(value, "refresh_token"),
                client_id=_required(value, "client_id"),
            )
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            raise ValueError("saved NexusAI session is invalid; run nexusai logout, then nexusai login") from error


class SessionFile:
    """One session JSON file (mode 600, replaced atomically) and its lock file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock_path = path.with_name(path.name + ".lock")

    def exists(self) -> bool:
        return self.path.is_file()

    def read(self) -> SavedSession | None:
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            return None
        return SavedSession.from_json(text)

    def write(self, session: SavedSession) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=".session-", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w") as handle:
                os.chmod(temporary, 0o600)
                handle.write(session.to_json())
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise

    def delete(self) -> bool:
        try:
            self.path.unlink()
            return True
        except FileNotFoundError:
            return False

    @contextmanager
    def lock(self, timeout_seconds: float = LOCK_TIMEOUT_SECONDS) -> Iterator[None]:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(self.lock_path, "a+b") as handle:
            os.chmod(self.lock_path, 0o600)
            _acquire(handle, timeout_seconds)
            try:
                yield
            finally:
                _release(handle)


class SessionCredentials:
    """Credentials backed by the saved session; refreshes and saves under the session lock.

    Structurally satisfies the ``onenexus_sdk_core.Credentials`` protocol.
    """

    def __init__(
        self,
        file: SessionFile,
        *,
        http_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self._file = file
        self._http_factory = http_factory or (lambda: httpx.Client(timeout=HTTP_TIMEOUT_SECONDS))
        self._cached: SavedSession | None = None
        self._refused: str | None = None
        self._thread_lock = threading.Lock()

    @property
    def issuer(self) -> str | None:
        session = self._cached or self._file.read()
        return session.issuer if session else None

    def invalidate(self, token: AccessToken) -> None:
        """Report that a service refused ``token``, so the next resolve refreshes the session.

        Takes effect only if ``token`` is the cached access token and was obtained at least
        10 seconds ago; the refresh token is kept. Never raises, blocks, or refreshes.
        """
        cached = self._cached
        if cached is None or cached.access_token != token.access_token:
            return
        obtained_at = cached.expires_at - timedelta(seconds=cached.lifetime_seconds)
        if datetime.now(UTC) - obtained_at < INVALIDATE_MIN_AGE:
            return
        self._refused = cached.access_token
        self._cached = None

    async def resolve(self, context: ClientContext) -> AccessToken:
        cached = self._cached
        if cached is not None and cached.is_fresh(context.clock.server_now(), context.refresh_leeway):
            return _access_token(cached)
        return await asyncio.to_thread(self.resolve_sync, context)

    def resolve_sync(self, context: ClientContext) -> AccessToken:
        cached = self._cached
        if cached is not None and cached.is_fresh(context.clock.server_now(), context.refresh_leeway):
            return _access_token(cached)
        with self._thread_lock:
            cached = self._cached
            if cached is not None and cached.is_fresh(context.clock.server_now(), context.refresh_leeway):
                return _access_token(cached)
            with self._file.lock():
                # Another process may have refreshed while this one waited for the lock.
                session = self._file.read()
                if session is None:
                    self._cached = None
                    raise SessionEndedError("No saved NexusAI session. Run nexusai login.")
                # A refused token is refreshed unless another process already replaced it.
                refused = session.access_token == self._refused
                if refused or not session.is_fresh(context.clock.server_now(), context.refresh_leeway):
                    session = self._refresh_locked(session)
                self._refused = None
                self._cached = session
                return _access_token(session)

    def _refresh_locked(self, session: SavedSession) -> SavedSession:
        with self._http_factory() as http:
            tokens = oauth.refresh(http, session.token_endpoint, session.refresh_token)
        if tokens is None:
            self._file.delete()
            raise SessionEndedError(
                "CAS no longer accepts the saved session (it expired, was revoked, or device sign-in was "
                "turned off for the tenant). Run nexusai login."
            )
        refreshed = session.refreshed(tokens)
        self._file.write(refreshed)
        return refreshed


def _access_token(session: SavedSession) -> AccessToken:
    return AccessToken(access_token=session.access_token, expires_at=session.expires_at)


def _required(value: dict[str, Any], name: str) -> str:
    item = value[name]
    if not isinstance(item, str) or not item:
        raise ValueError(f"{name} is missing")
    return item


def _optional(value: dict[str, Any], name: str) -> str | None:
    item = value.get(name)
    return item if isinstance(item, str) and item else None


if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(handle: BinaryIO) -> bool:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _release(handle: BinaryIO) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(handle: BinaryIO) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _release(handle: BinaryIO) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _acquire(handle: BinaryIO, timeout_seconds: float) -> None:
    deadline = time.monotonic() + timeout_seconds
    while not _try_lock(handle):
        if time.monotonic() >= deadline:
            raise TimeoutError("Another nexusai process is holding the session lock.")
        time.sleep(0.05)
