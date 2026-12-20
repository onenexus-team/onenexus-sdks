import base64
import json
import os
import sys
import webbrowser
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from onenexus_sdk_core import PrivateKeyJwtCredentials, default_client_context

from ._internal import oauth
from ._internal.session import (
    HTTP_TIMEOUT_SECONDS,
    SavedSession,
    SessionCredentials,
    SessionFile,
)
from .config import CAS_BASE_URL, PLATFORM_BASE_URL

URL_ENV_NAME = "NEXUSAI_API_URL"
CAS_URL_ENV_NAME = "NEXUSAI_CAS_URL"
LEGACY_URL_ENV_NAME = "ONENEXUS_API_URL"
LEGACY_CAS_URL_ENV_NAME = "ONENEXUS_CAS_URL"
CONFIG_DIR = Path.home() / ".nexusai"
LEGACY_CONFIG_DIR = Path.home() / ".onenexus"
# Written by nexusai before 1.7.0, which could save a static access token.
# Never read now; a new login and logout delete it.
TOKEN_FILE = CONFIG_DIR / "token"
API_URL_FILE = CONFIG_DIR / "api_url"
CAS_URL_FILE = CONFIG_DIR / "cas_url"
CREDENTIAL_LOGIN_FILE = CONFIG_DIR / "credential_login.json"
SESSION_FILE = CONFIG_DIR / "session.json"
LEGACY_TOKEN_FILE = LEGACY_CONFIG_DIR / "token"
LEGACY_API_URL_FILE = LEGACY_CONFIG_DIR / "api_url"
LEGACY_CAS_URL_FILE = LEGACY_CONFIG_DIR / "cas_url"


@dataclass(frozen=True, slots=True)
class CredentialLogin:
    client_id: str
    key_id: str
    credential_file: str


def _first_env(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value:
            return value.strip()
    return None


def _first_file(*paths: Path) -> str | None:
    for path in paths:
        if path.is_file():
            value = path.read_text().strip()
            if value:
                return value
    return None


def load_api_url(explicit_url: str | None = None) -> str:
    if explicit_url:
        return explicit_url
    return (
        _first_env(URL_ENV_NAME, LEGACY_URL_ENV_NAME)
        or _first_file(API_URL_FILE, LEGACY_API_URL_FILE)
        or PLATFORM_BASE_URL
    )


def load_cas_url(explicit_url: str | None = None) -> str:
    if explicit_url:
        return explicit_url
    return (
        _first_env(CAS_URL_ENV_NAME, LEGACY_CAS_URL_ENV_NAME)
        or _first_file(CAS_URL_FILE, LEGACY_CAS_URL_FILE)
        or CAS_BASE_URL
    )


def save_api_url(url: str) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    API_URL_FILE.write_text(url.strip())
    API_URL_FILE.chmod(0o600)


def save_cas_url(url: str) -> None:
    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    CAS_URL_FILE.write_text(url.strip())
    CAS_URL_FILE.chmod(0o600)


def delete_token() -> bool:
    deleted = False
    for path in (
        TOKEN_FILE,
        API_URL_FILE,
        CAS_URL_FILE,
        CREDENTIAL_LOGIN_FILE,
        SESSION_FILE,
        LEGACY_TOKEN_FILE,
        LEGACY_API_URL_FILE,
        LEGACY_CAS_URL_FILE,
    ):
        if path.exists():
            path.unlink()
            deleted = True
    return deleted


def save_credential_login(
    *,
    client_id: str,
    key_id: str,
    credential_file: str,
    api_url: str,
    cas_url: str,
) -> CredentialLogin:
    private_key_path = _private_key_path(credential_file)
    login = CredentialLogin(
        client_id=client_id.strip(),
        key_id=key_id.strip(),
        credential_file=str(private_key_path),
    )
    if not login.client_id or not login.key_id:
        raise ValueError("client ID and key ID are required")

    CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    CREDENTIAL_LOGIN_FILE.write_text(json.dumps(asdict(login), indent=2) + "\n")
    CREDENTIAL_LOGIN_FILE.chmod(0o600)
    TOKEN_FILE.unlink(missing_ok=True)
    LEGACY_TOKEN_FILE.unlink(missing_ok=True)
    SESSION_FILE.unlink(missing_ok=True)
    save_api_url(api_url)
    save_cas_url(cas_url)
    return login


def load_credential_login() -> CredentialLogin | None:
    if not CREDENTIAL_LOGIN_FILE.is_file():
        return None
    try:
        value = json.loads(CREDENTIAL_LOGIN_FILE.read_text())
        return CredentialLogin(
            client_id=str(value["client_id"]),
            key_id=str(value["key_id"]),
            credential_file=str(value["credential_file"]),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise ValueError("saved NexusAI credential login is invalid") from error


def create_private_key_jwt_credentials(
    login: CredentialLogin,
    *,
    cas_url: str,
) -> PrivateKeyJwtCredentials:
    private_key_path = _private_key_path(login.credential_file)
    signing_key = private_key_path.read_text()
    return PrivateKeyJwtCredentials(
        issuer=cas_url,
        client_id=login.client_id,
        signing_key=signing_key,
        signing_key_id=login.key_id,
        signing_algorithm=_signing_algorithm(signing_key),
    )


# CAS registers EC (P-256) and RSA service-client keys; the assertion must be
# signed with the algorithm that matches the key, or PyJWT refuses to sign.
_EC_ALGORITHMS = {"secp256r1": "ES256", "secp384r1": "ES384", "secp521r1": "ES512"}


def _signing_algorithm(signing_key: str) -> str:
    try:
        key = serialization.load_pem_private_key(signing_key.encode(), password=None)
    except (TypeError, ValueError) as error:
        raise ValueError(
            "credential file is not an unencrypted PEM private key"
        ) from error
    if isinstance(key, rsa.RSAPrivateKey):
        return "RS256"
    if isinstance(key, ec.EllipticCurvePrivateKey) and key.curve.name in _EC_ALGORITHMS:
        return _EC_ALGORITHMS[key.curve.name]
    raise ValueError("credential file must hold an RSA or EC (P-256) private key")


def _private_key_path(value: str) -> Path:
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"credential file does not exist: {path}")
    if os.name != "nt" and path.stat().st_mode & 0o077:
        raise ValueError(
            "credential file must only be readable by its owner; run chmod 600"
        )
    return path


def session_file() -> SessionFile:
    return SessionFile(SESSION_FILE)


def _http_client() -> httpx.Client:
    return httpx.Client(timeout=HTTP_TIMEOUT_SECONDS)


def _show_sign_in_page(open_browser: bool, stream: Any) -> Callable[[str], None]:
    def show(url: str) -> None:
        opened = open_browser and webbrowser.open(url)
        lead = "Opened the CAS sign-in page in your browser." if opened else "Open this address in a browser on this machine to sign in:"
        print(f"{lead}\n\n  {url}\n", file=stream, flush=True)
        if not opened:
            print(
                "On a remote host, forward the port first (ssh -L <port>:127.0.0.1:<port>) and pass --port <port>, "
                "or use --use-device-code.",
                file=stream,
                flush=True,
            )

    return show


def login_with_browser(
    *,
    cas_url: str = CAS_BASE_URL,
    api_url: str = PLATFORM_BASE_URL,
    port: int = 0,
    tenant: str | None = None,
    open_browser: bool = True,
    stream: Any = None,
) -> SavedSession:
    """Sign a person in through the system browser and save the session under ``~/.nexusai``."""
    out = stream if stream is not None else sys.stderr
    with _http_client() as http:
        metadata = oauth.discover(http, cas_url)
        tokens = oauth.browser_login(
            metadata,
            http,
            show_sign_in_page=_show_sign_in_page(open_browser, out),
            port=port,
            tenant=tenant,
        )
    return _save_session(SavedSession.from_tokens(metadata, tokens, method="browser"), api_url=api_url, cas_url=cas_url)


def login_with_device_code(
    *,
    cas_url: str = CAS_BASE_URL,
    api_url: str = PLATFORM_BASE_URL,
    on_code: Callable[[oauth.DeviceAuthorization], None] | None = None,
    stream: Any = None,
) -> SavedSession:
    """Sign a person in with a code approved on another device and save the session."""
    out = stream if stream is not None else sys.stderr

    def show(authorization: oauth.DeviceAuthorization) -> None:
        print(
            f"To sign in, open {authorization.verification_uri} on any device and enter the code\n\n"
            f"  {authorization.display_code}\n\n"
            f"The code expires in {max(1, authorization.expires_in // 60)} minutes. Enter it only if you started "
            "this sign-in yourself; if a person or a message asked you to enter a code, cancel.",
            file=out,
            flush=True,
        )

    with _http_client() as http:
        metadata = oauth.discover(http, cas_url)
        authorization = oauth.start_device_login(metadata, http)
        (on_code or show)(authorization)
        tokens = oauth.poll_device_login(metadata, http, authorization)
    return _save_session(SavedSession.from_tokens(metadata, tokens, method="device_code"), api_url=api_url, cas_url=cas_url)


def _save_session(session: SavedSession, *, api_url: str, cas_url: str) -> SavedSession:
    store = session_file()
    with store.lock():
        store.write(session)
    TOKEN_FILE.unlink(missing_ok=True)
    LEGACY_TOKEN_FILE.unlink(missing_ok=True)
    CREDENTIAL_LOGIN_FILE.unlink(missing_ok=True)
    save_api_url(api_url)
    save_cas_url(cas_url)
    return session


def load_session_credentials(cas_url: str | None = None) -> SessionCredentials | None:
    """Credentials for the saved browser or device session, or None when there is none.

    Raises:
        ValueError: when the session was saved for a different CAS than ``cas_url``.
    """
    store = session_file()
    session = store.read()
    if session is None:
        return None
    if cas_url is not None and session.issuer.rstrip("/") != cas_url.rstrip("/"):
        raise ValueError(
            f"the saved session belongs to {session.issuer}, not {cas_url}; run nexusai login --cas-url {cas_url}"
        )
    return SessionCredentials(store)


def end_session() -> str | None:
    """Revoke the saved session's refresh token at CAS and delete it. Returns a warning when revocation failed."""
    store = session_file()
    with store.lock():
        try:
            session = store.read()
        except ValueError:
            store.delete()
            return "The saved session was damaged and could not be revoked at CAS."
        if session is None:
            return None
        warning = revoke_session(session)
        store.delete()
        return warning


def saved_session() -> SavedSession | None:
    """The saved browser or device session, or None when there is none or it is damaged."""
    try:
        return session_file().read()
    except ValueError:
        return None


def revoke_session(session: SavedSession) -> str | None:
    """Revoke ``session``'s refresh token at CAS. Returns a warning when revocation failed."""
    if session.revocation_endpoint is None:
        return "CAS offers no revocation endpoint; the refresh token stays valid until it expires."
    try:
        with _http_client() as http:
            oauth.revoke(http, session.revocation_endpoint, session.refresh_token)
    except (httpx.HTTPError, oauth.SignInError) as error:
        return f"Could not revoke the session at CAS ({error}); it stays valid until it expires."
    return None


def session_profile(credentials: SessionCredentials) -> dict[str, Any]:
    """Who CAS says is signed in with the saved session (claims verified by CAS)."""
    token = credentials.resolve_sync(default_client_context())
    session = session_file().read()
    if session is None or session.userinfo_endpoint is None:
        return {"claims_verified": False, "expires_at": token.expires_at.isoformat()}
    with _http_client() as http:
        claims = oauth.userinfo(http, session.userinfo_endpoint, token.access_token)
    return {
        "claims_verified": True,
        "issuer": session.issuer,
        "subject": claims.get("sub"),
        "name": claims.get("name"),
        "email": claims.get("email"),
        "tenant_id": claims.get("tid"),
        "tenant_name": claims.get("tenant_name"),
        "client_id": session.client_id,
        "expires_at": token.expires_at.isoformat(),
    }


def decode_jwt_payload(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        raw = base64.urlsafe_b64decode(f"{payload}{padding}".encode("ascii"))
        decoded = json.loads(raw.decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return None
    return decoded if isinstance(decoded, dict) else None


def token_expires_at(token: str) -> datetime | None:
    payload = decode_jwt_payload(token)
    if not payload:
        return None
    exp = payload.get("exp")
    if isinstance(exp, int | float):
        return datetime.fromtimestamp(exp, UTC)
    return None


def token_profile(token: str) -> dict[str, Any]:
    payload = decode_jwt_payload(token) or {}
    expires_at = token_expires_at(token)
    return {
        "claims_verified": False,
        "claims_notice": "JWT claims are decoded locally and are not authorization proof.",
        "token_type": "jwt" if payload else "opaque",
        "issuer": payload.get("iss"),
        "subject": payload.get("sub"),
        "tenant_id": payload.get("tid"),
        "email": payload.get("email"),
        "preferred_username": payload.get("preferred_username"),
        "client_id": payload.get("client_id"),
        "scopes": payload.get("scope"),
        "expires_at": expires_at.isoformat() if expires_at else None,
        "is_expired": expires_at <= datetime.now(UTC) if expires_at else None,
    }
