"""Workload-identity file credentials — file-mounted federated workload tokens."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from . import _oidc
from .errors import AuthenticationError
from .workload_identity import (
    WORKLOAD_IDENTITY_GRANT_TYPE,
    WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
    SubjectTokenProvider,
    SubjectTokenRequest,
    WorkloadIdentityCredentials,
)

if TYPE_CHECKING:
    from ..sdk import OneNexusSdk

#: Neutral default mount path for the runtime-projected workload-identity token.
DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH = "/var/run/secrets/onenexus/token"  # noqa: S105


class WorkloadIdentityFileCredentials(WorkloadIdentityCredentials):
    """Exchange a file-mounted identity token for a CAS access token.

    Re-reads :attr:`token_path` on each mint so rotated runtime projections are
    picked up automatically, and caches the resulting CAS access token.
    """

    def __init__(
        self,
        *,
        issuer: str | None = None,
        token_path: str = DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH,
        client_id: str | None = None,
        audience: str | None = None,
        scopes: tuple[str, ...] = (),
        server_metadata: _oidc.ServerMetadata | None = None,
        sdk: OneNexusSdk | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sync_transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._token_path = Path(token_path)
        super().__init__(
            subject_token_provider=lambda _request: self._read_identity_token(),
            issuer=issuer,
            client_id=client_id,
            audience=audience,
            scopes=scopes,
            server_metadata=server_metadata,
            sdk=sdk,
            transport=transport,
            sync_transport=sync_transport,
        )

    def _read_identity_token(self) -> str:
        token = self._token_path.read_text(encoding="utf-8").strip()
        if not token:
            raise AuthenticationError(
                f"Workload identity token file {self._token_path} is empty."
            )
        return token


__all__ = [
    "DEFAULT_WORKLOAD_IDENTITY_TOKEN_PATH",
    "WORKLOAD_IDENTITY_GRANT_TYPE",
    "WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE",
    "SubjectTokenProvider",
    "SubjectTokenRequest",
    "WorkloadIdentityCredentials",
    "WorkloadIdentityFileCredentials",
]
