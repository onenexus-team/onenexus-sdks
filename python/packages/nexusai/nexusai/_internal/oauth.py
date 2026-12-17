"""OAuth exchanges between the NexusAI CLI and CAS.

Sign-in works the way a native app should (RFC 8252): the system browser shows
the CAS sign-in page and returns a one-time code to a listener on 127.0.0.1,
and PKCE (RFC 7636) makes that code useless to any other process. Hosts without
a browser use the device authorization grant (RFC 8628). Every request goes to
an endpoint on the issuer's own origin.
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from onenexus_sdk_core import AuthenticationError

CLIENT_ID = "nexusai-cli"
SCOPE = "openid offline_access"
SIGN_IN_TIMEOUT_SECONDS = 300
DEVICE_POLL_INTERVAL_SECONDS = 5
DEVICE_SLOW_DOWN_SECONDS = 5

# RFC 6750 b64token: a token outside this set would fail at the header, not at the API.
_BEARER_TOKEN = re.compile(r"^[A-Za-z0-9\-._~+/]+=*$")


class SignInError(AuthenticationError):
    """Sign-in did not produce a session."""


@dataclass(frozen=True, slots=True)
class ServerMetadata:
    """The parts of the CAS discovery document the CLI uses, all on the issuer's origin."""

    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    device_authorization_endpoint: str | None
    revocation_endpoint: str | None
    userinfo_endpoint: str | None
    code_challenge_methods: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TokenSet:
    access_token: str
    expires_at: datetime
    lifetime: timedelta
    refresh_token: str | None
    scope: str | None


@dataclass(frozen=True, slots=True)
class DeviceAuthorization:
    """What the person needs to approve a device sign-in. The device code stays out of repr."""

    user_code: str
    verification_uri: str
    expires_in: int
    interval: int
    device_code: str = field(repr=False)

    @property
    def display_code(self) -> str:
        digits = self.user_code.replace("-", "").replace(" ", "")
        if digits.isdigit() and len(digits) == 12:
            return "-".join(digits[i : i + 4] for i in range(0, 12, 4))
        return self.user_code


def same_origin(url: str, issuer: str) -> bool:
    endpoint = urlsplit(url)
    origin = urlsplit(issuer)
    return (
        endpoint.scheme == origin.scheme
        and endpoint.scheme in {"https", "http"}
        and endpoint.netloc == origin.netloc
        and "@" not in endpoint.netloc
        and not endpoint.fragment
    )


def discover(http: httpx.Client, issuer: str) -> ServerMetadata:
    issuer = issuer.rstrip("/")
    response = http.get(f"{issuer}/.well-known/openid-configuration")
    document = _json_or_fail(response, "CAS discovery failed")
    if _text(document, "issuer") is None or str(document["issuer"]).rstrip("/") != issuer:
        raise SignInError(f"CAS discovery names a different issuer than {issuer}.")

    def endpoint(name: str, *, required: bool) -> str | None:
        value = _text(document, name)
        if value is None or not same_origin(value, issuer):
            if required:
                raise SignInError(f"CAS discovery has no {name} on {issuer}.")
            return None
        return value

    methods = document.get("code_challenge_methods_supported")
    return ServerMetadata(
        issuer=str(document["issuer"]),
        authorization_endpoint=str(endpoint("authorization_endpoint", required=True)),
        token_endpoint=str(endpoint("token_endpoint", required=True)),
        device_authorization_endpoint=endpoint("device_authorization_endpoint", required=False),
        revocation_endpoint=endpoint("revocation_endpoint", required=False),
        userinfo_endpoint=endpoint("userinfo_endpoint", required=False),
        code_challenge_methods=tuple(m for m in methods if isinstance(m, str))
        if isinstance(methods, list)
        else (),
    )


# --------------------------------------------------------------------------
# Browser sign-in (authorization code + PKCE + loopback)
# --------------------------------------------------------------------------


def browser_login(
    metadata: ServerMetadata,
    http: httpx.Client,
    *,
    show_sign_in_page: Callable[[str], None],
    port: int = 0,
    tenant: str | None = None,
    timeout_seconds: float = SIGN_IN_TIMEOUT_SECONDS,
) -> TokenSet:
    if "S256" not in metadata.code_challenge_methods:
        raise SignInError("CAS does not offer S256 PKCE, so nexusai cannot sign in safely.")

    state = _random(32)
    verifier = _random(48)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    listener = _CallbackServer(port, issuer=metadata.issuer, state=state)
    try:
        redirect_uri = f"http://127.0.0.1:{listener.port}/callback"
        parameters = {
            "client_id": CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
        if tenant:
            parameters["tenant"] = tenant
        separator = "&" if urlsplit(metadata.authorization_endpoint).query else "?"
        show_sign_in_page(f"{metadata.authorization_endpoint}{separator}{urlencode(parameters)}")
        code = listener.wait(timeout_seconds)
    finally:
        listener.close()

    response = http.post(
        metadata.token_endpoint,
        data={
            "client_id": CLIENT_ID,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
            "code": code,
            "code_verifier": verifier,
        },
        headers={"Accept": "application/json"},
    )
    return _require_refresh(_read_tokens(response, "CAS rejected the sign-in"))


class _CallbackServer:
    """A one-shot listener on 127.0.0.1 that waits for the expected authorization response."""

    def __init__(self, port: int, *, issuer: str, state: str) -> None:
        self.code: str | None = None
        self.failure: str | None = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                status, page = owner._accept(self.path)
                body = page.encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    # A browser that hangs up early must not end the sign-in.
                    pass

            def log_message(self, format: str, *args: Any) -> None:
                # The query carries the authorization code; never echo it to stderr.
                return

        self._issuer = issuer
        self._state = state
        try:
            self._server = HTTPServer(("127.0.0.1", port), Handler)
        except OSError as error:
            raise SignInError(f"Cannot listen for the sign-in on 127.0.0.1:{port}: {error}") from error
        self._server.timeout = 0.5

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def _accept(self, path: str) -> tuple[int, str]:
        # A request that is not the expected callback is answered and ignored, so a stray
        # or forged request cannot end the sign-in.
        parts = urlsplit(path)
        if parts.path != "/callback":
            return 404, "Not found."
        query = parse_qs(parts.query, keep_blank_values=True)

        def single(name: str) -> str | None:
            values = query.get(name)
            return values[0] if values is not None and len(values) == 1 and values[0] else None

        # RFC 9207: the issuer proves the response came from this CAS.
        issuer = single("iss")
        if single("state") != self._state or issuer is None or issuer.rstrip("/") != self._issuer.rstrip("/"):
            return 400, "This response does not match the sign-in nexusai started."
        error = single("error")
        if error is not None:
            self.failure = _denial("Sign-in", error, single("error_description"))
            return 200, "Sign-in did not complete. Return to your terminal."
        code = single("code")
        if code is None:
            return 400, "The response has no authorization code."
        self.code = code
        return 200, "nexusai received the sign-in. Return to your terminal."

    def wait(self, timeout_seconds: float) -> str:
        deadline = time.monotonic() + timeout_seconds
        while self.code is None and self.failure is None:
            if time.monotonic() >= deadline:
                raise SignInError(f"Sign-in did not finish within {int(timeout_seconds // 60)} minutes.")
            self._server.handle_request()
        if self.failure is not None:
            raise SignInError(self.failure)
        assert self.code is not None
        return self.code

    def close(self) -> None:
        self._server.server_close()


# --------------------------------------------------------------------------
# Device sign-in (RFC 8628)
# --------------------------------------------------------------------------


def start_device_login(metadata: ServerMetadata, http: httpx.Client) -> DeviceAuthorization:
    if metadata.device_authorization_endpoint is None:
        raise SignInError("This CAS does not offer device sign-in. Run nexusai login without --use-device-code.")
    response = http.post(
        metadata.device_authorization_endpoint,
        data={"client_id": CLIENT_ID, "scope": SCOPE},
        headers={"Accept": "application/json"},
    )
    document = _json_or_fail(response, "CAS did not start the device sign-in")
    device_code = _text(document, "device_code")
    user_code = _text(document, "user_code")
    # verification_uri_complete is ignored on purpose: a one-click link is what a phisher would send.
    verification_uri = _text(document, "verification_uri")
    expires_in = document.get("expires_in")
    interval = document.get("interval", DEVICE_POLL_INTERVAL_SECONDS)
    if device_code is None or user_code is None or verification_uri is None:
        raise SignInError("CAS returned a device sign-in response nexusai cannot use.")
    if not same_origin(verification_uri, metadata.issuer):
        raise SignInError("CAS returned a device sign-in page that is not on its own address.")
    if not isinstance(expires_in, int) or expires_in <= 0:
        raise SignInError("CAS returned a device sign-in response without a valid expiry.")
    if not isinstance(interval, int) or interval <= 0:
        interval = DEVICE_POLL_INTERVAL_SECONDS
    return DeviceAuthorization(
        user_code=user_code,
        verification_uri=verification_uri,
        expires_in=expires_in,
        interval=interval,
        device_code=device_code,
    )


def poll_device_login(
    metadata: ServerMetadata,
    http: httpx.Client,
    authorization: DeviceAuthorization,
    *,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> TokenSet:
    deadline = monotonic() + authorization.expires_in
    interval = authorization.interval
    while True:
        sleep(interval)
        if monotonic() >= deadline:
            raise SignInError("The device code expired before it was approved. Run nexusai login --use-device-code again.")
        try:
            response = http.post(
                metadata.token_endpoint,
                data={
                    "client_id": CLIENT_ID,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "device_code": authorization.device_code,
                },
                headers={"Accept": "application/json"},
            )
        except httpx.TransportError:
            # RFC 8628 section 3.5: back off and keep polling until the code expires.
            interval += DEVICE_SLOW_DOWN_SECONDS
            continue
        if response.status_code == 429 or response.status_code >= 500:
            interval += DEVICE_SLOW_DOWN_SECONDS
            continue
        if response.status_code == 400:
            error, description = _oauth_error(response)
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += DEVICE_SLOW_DOWN_SECONDS
                continue
            if error == "access_denied":
                raise SignInError(_denial("Device sign-in", error, description))
            if error == "expired_token":
                raise SignInError("The device code expired before it was approved. Run nexusai login --use-device-code again.")
        return _require_refresh(_read_tokens(response, "CAS rejected the device sign-in"))


def _denial(what: str, error: str, description: str | None) -> str:
    """The message for a refused sign-in, with CAS's reason when it gave one.

    CAS explains each refusal in ``error_description`` (no access to the tenant, a suspended
    account, a cancelled request, or a tenant this client does not serve). The text arrives
    through the browser, so only printable characters are kept and it is shortened.
    """
    reason = "".join(char for char in description or "" if char.isprintable())[:200].strip()
    if error == "access_denied":
        return f"{what} was cancelled or denied: {reason}" if reason else f"{what} was cancelled or denied."
    return f"CAS could not complete the {what.lower()} ({error}: {reason})." if reason else f"CAS could not complete the {what.lower()} ({error})."


# --------------------------------------------------------------------------
# Session upkeep
# --------------------------------------------------------------------------


def refresh(http: httpx.Client, token_endpoint: str, refresh_token: str) -> TokenSet | None:
    """Exchange the refresh token. Returns None when CAS no longer accepts it."""
    response = http.post(
        token_endpoint,
        data={"client_id": CLIENT_ID, "grant_type": "refresh_token", "refresh_token": refresh_token},
        headers={"Accept": "application/json"},
    )
    # Only invalid_grant means the refresh token is done for; other failures leave the session usable.
    if response.status_code == 400 and _oauth_error(response)[0] == "invalid_grant":
        return None
    return _read_tokens(response, "CAS could not refresh the session")


def revoke(http: httpx.Client, revocation_endpoint: str, refresh_token: str) -> None:
    response = http.post(
        revocation_endpoint,
        data={"client_id": CLIENT_ID, "token": refresh_token, "token_type_hint": "refresh_token"},
    )
    if not response.is_success:
        error, description = _oauth_error(response)
        raise SignInError(_failure("CAS did not revoke the session", response, error, description))


def userinfo(http: httpx.Client, userinfo_endpoint: str, access_token: str) -> dict[str, Any]:
    response = http.get(userinfo_endpoint, headers={"Authorization": f"Bearer {access_token}"})
    if response.status_code == 401:
        raise SignInError("CAS no longer accepts the saved session. Run nexusai login.")
    if not response.is_success:
        # Only the status: an error body could quote the token it was sent.
        raise SignInError(f"CAS could not say who is signed in: HTTP {response.status_code}.")
    try:
        document = response.json()
    except ValueError as error:
        raise SignInError("CAS could not say who is signed in: the response is not JSON.") from error
    if not isinstance(document, dict) or _text(document, "sub") is None:
        raise SignInError("CAS could not say who is signed in: its answer names no user.")
    return document


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _read_tokens(response: httpx.Response, failure: str) -> TokenSet:
    grant = _json_or_fail(response, failure)
    access = _text(grant, "access_token")
    expires_in = grant.get("expires_in")
    token_type = _text(grant, "token_type")
    has_refresh = "refresh_token" in grant
    refresh_token = _text(grant, "refresh_token")
    # A refresh token that is present but unusable is an error: CAS has retired the old one.
    if (
        token_type is None
        or token_type.lower() != "bearer"
        or access is None
        or not _BEARER_TOKEN.match(access)
        or not isinstance(expires_in, int)
        or isinstance(expires_in, bool)
        or expires_in <= 0
        or (has_refresh and refresh_token is None)
    ):
        raise SignInError(f"{failure}: CAS returned a token response nexusai cannot use.")
    lifetime = timedelta(seconds=expires_in)
    return TokenSet(
        access_token=access,
        expires_at=datetime.now(UTC) + lifetime,
        lifetime=lifetime,
        refresh_token=refresh_token,
        scope=_text(grant, "scope"),
    )


def _require_refresh(tokens: TokenSet) -> TokenSet:
    if tokens.refresh_token is None:
        raise SignInError("CAS returned no refresh token, so the session would end with the first access token.")
    return tokens


def _json_or_fail(response: httpx.Response, failure: str) -> dict[str, Any]:
    if not response.is_success:
        error, description = _oauth_error(response)
        raise SignInError(_failure(failure, response, error, description))
    try:
        document = response.json()
    except ValueError as error:
        raise SignInError(f"{failure}: the response is not valid JSON.") from error
    if not isinstance(document, dict):
        raise SignInError(f"{failure}: the response is not a JSON object.")
    return document


def _oauth_error(response: httpx.Response) -> tuple[str | None, str | None]:
    try:
        document = response.json()
    except ValueError:
        return None, None
    if not isinstance(document, dict):
        return None, None
    return _text(document, "error"), _text(document, "error_description")


def _failure(prefix: str, response: httpx.Response, error: str | None, description: str | None) -> str:
    message = f"{prefix}: HTTP {response.status_code} {error or response.reason_phrase}"
    return f"{message}: {description}" if description else message


def _text(document: dict[str, Any], name: str) -> str | None:
    value = document.get(name)
    return value if isinstance(value, str) and value else None


def _random(size: int) -> str:
    return _b64url(secrets.token_bytes(size))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
