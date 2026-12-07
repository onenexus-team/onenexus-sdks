"""boto3 ⇄ OneNexus credential bridge.

``WorkloadIdentityS3Credentials`` adapts any OneNexus :class:`Credentials`
implementation with ``resolve_sync()`` into botocore ``RefreshableCredentials``.
On each refresh it resolves a CAS access token,
calls ``AssumeS3Role``, and returns the temporary S3 credentials together with
the STS expiry, so botocore refreshes them automatically before they lapse.
"""

from __future__ import annotations

import datetime
from typing import Any

import boto3
import botocore.session
import httpx
from botocore.credentials import RefreshableCredentials
from onenexus_cas_client import AssumeS3RoleResponse, resolve_assume_s3_role_base_url
from onenexus_sdk_core import (
    CAS_SERVICE_NAME,
    DEFAULT_CAS_ENDPOINT,
    ClientContext,
    Credentials,
    OneNexusSdk,
    default_client_context,
    default_httpx_timeout,
    observe_server_date,
    parse_platform_error,
)

#: botocore refresh method label, surfaced in botocore debug logs.
_REFRESH_METHOD = "onenexus-workload-identity"

#: Default S3 region. RGW ignores it, but botocore's SigV4 signer requires one.
_DEFAULT_REGION = "us-east-1"

#: Already-expired sentinel metadata so botocore triggers the first AssumeS3Role
#: lazily on credential access rather than performing blocking I/O in ``__init__``.
_UNINITIALIZED_METADATA: dict[str, str] = {
    "access_key": "",
    "secret_key": "",
    "token": "",
    "expiry_time": "1970-01-01T00:00:00+00:00",
}


def _to_botocore_metadata(response: AssumeS3RoleResponse) -> dict[str, str]:
    """Map a CAS ``AssumeS3Role`` response to botocore credential metadata.

    Raises:
        RuntimeError: if CAS returned an incomplete credential set.
    """
    if (
        not response.access_key_id
        or not response.secret_access_key
        or not response.session_token
        or response.expiration is None
    ):
        raise RuntimeError("CAS AssumeS3Role returned an incomplete credential set.")

    return {
        "access_key": response.access_key_id,
        "secret_key": response.secret_access_key,
        "token": response.session_token,
        # botocore parses ISO 8601; the value is timezone-aware from CAS.
        "expiry_time": response.expiration.isoformat(),
    }


class WorkloadIdentityS3Credentials:
    """Auto-refreshing boto3 credentials sourced from CAS ``AssumeS3Role``.

    Example:
        >>> from onenexus_sdk_core import WorkloadIdentityFileCredentials
        >>> creds = WorkloadIdentityFileCredentials(issuer="https://auth.example")
        >>> s3_creds = WorkloadIdentityS3Credentials(
        ...     cas_base_url="https://auth.example",
        ...     role_name="S3ObjectFullAccess",
        ...     credentials=creds,
        ...     s3_endpoint_url="https://s3.example",
        ... )
        >>> s3 = OneNexusBoto3Bridge.create_s3_client(s3_creds)
        >>> s3.list_buckets()

    ``cas_base_url`` must be the global ``https://auth.<domain>`` endpoint. The
    instance owns no background event loop and performs no network I/O during
    construction; botocore calls the synchronous refresh path lazily on first
    credential use and again before expiry.
    """

    def __init__(
        self,
        *,
        role_name: str,
        credentials: Credentials,
        cas_base_url: str | None = None,
        sdk: OneNexusSdk | None = None,
        s3_endpoint_url: str | None = None,
        s3_region_name: str = _DEFAULT_REGION,
        context: ClientContext | None = None,
        verify: bool | str = True,
        timeout: httpx.Timeout | float | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if cas_base_url is not None:
            resolved_cas_url = cas_base_url
        elif sdk is not None:
            resolved_cas_url = sdk.resolve_endpoint(
                CAS_SERVICE_NAME,
                default_endpoint=DEFAULT_CAS_ENDPOINT,
            )
        else:
            raise ValueError("WorkloadIdentityS3Credentials requires cas_base_url or sdk.")

        self._sdk = sdk
        self._cas_base_url = resolved_cas_url
        self._role_name = role_name
        self._credentials = credentials
        self._s3_endpoint_url = s3_endpoint_url
        self._s3_region_name = s3_region_name
        if context is not None:
            self._context = context
        elif sdk is not None:
            self._context = sdk.create_client_context()
        else:
            self._context = default_client_context()
        self._verify = verify
        self._explicit_timeout = timeout
        if timeout is not None:
            self._timeout: httpx.Timeout | float = timeout
        elif sdk is not None:
            self._timeout = default_httpx_timeout(sdk.timeout, sdk.connect_timeout)
        else:
            self._timeout = default_httpx_timeout()
        self._transport = transport
        # Start expired so __init__ never performs blocking network I/O; botocore
        # invokes _refresh lazily on the first get_frozen_credentials() / S3 call.
        self._refreshable = RefreshableCredentials.create_from_metadata(
            metadata=dict(_UNINITIALIZED_METADATA),
            refresh_using=self._refresh,
            method=_REFRESH_METHOD,
        )

    @property
    def refreshable_credentials(self) -> RefreshableCredentials:
        """The underlying botocore ``RefreshableCredentials``."""
        return self._refreshable

    def client(
        self,
        *,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Build a boto3 S3 client wired to the auto-refreshing credentials."""
        endpoint_url = endpoint_url or self._s3_endpoint_url
        if endpoint_url is None:
            raise ValueError("endpoint_url is required (pass it to the credentials or client()).")
        region_name = region_name or self._s3_region_name
        botocore_session = botocore.session.get_session()
        # Inject our refreshable credentials as the session's credential source.
        botocore_session._credentials = self._refreshable
        session = boto3.Session(botocore_session=botocore_session, region_name=region_name)
        return session.client("s3", endpoint_url=endpoint_url, **kwargs)

    def _refresh(self) -> dict[str, str]:
        response = self._assume_sync()
        return _to_botocore_metadata(response)

    def _assume_sync(self) -> AssumeS3RoleResponse:
        token = self._credentials.resolve_sync(self._context)
        cas_base_url = resolve_assume_s3_role_base_url(
            self._cas_base_url,
            token.access_token,
        )
        url = f"{cas_base_url.rstrip('/')}/api/AssumeS3Role"
        payload = {"roleName": self._role_name}
        headers = {
            "Accept": "application/json",
            "Authorization": f"{token.token_type} {token.access_token}",
        }
        if self._sdk is not None and self._transport is None and self._verify is True:
            request = (
                self._sdk.sync_http_client.build_request(
                    "POST",
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._explicit_timeout,
                )
                if self._explicit_timeout is not None
                else self._sdk.sync_http_client.build_request(
                    "POST",
                    url,
                    json=payload,
                    headers=headers,
                )
            )
            response = self._sdk.sync_http_client.send(request, auth=None)
        else:
            with httpx.Client(
                verify=self._verify,
                timeout=self._timeout,
                transport=self._transport,
                follow_redirects=False,
            ) as http:
                response = http.post(url, json=payload, headers=headers)
        observe_server_date(self._context.clock, response)
        if response.status_code == 401:
            # CAS refused the token: the next refresh gets a new one ("Renewal and rejected
            # tokens" in the repository README). Custom credentials need not support it.
            invalidate = getattr(self._credentials, "invalidate", None)
            if callable(invalidate):
                invalidate(token)
        if not response.is_success:
            raise parse_platform_error(response)

        body = response.json()
        if not isinstance(body, dict):
            raise RuntimeError("CAS AssumeS3Role returned a non-object response.")

        access_key_id = _optional_str(body.get("accessKeyId"))
        secret_access_key = _optional_str(body.get("secretAccessKey"))
        session_token = _optional_str(body.get("sessionToken"))
        expiration = _optional_datetime(body.get("expiration"))
        if (
            access_key_id is None
            or secret_access_key is None
            or session_token is None
            or expiration is None
        ):
            raise RuntimeError("CAS AssumeS3Role returned an incomplete credential set.")

        return AssumeS3RoleResponse(
            access_key_id=access_key_id,
            secret_access_key=secret_access_key,
            session_token=session_token,
            expiration=expiration,
        )

    def close(self) -> None:
        """Compatibility no-op; the bridge no longer owns background resources."""

    def __enter__(self) -> WorkloadIdentityS3Credentials:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class OneNexusBoto3Bridge:
    """Factory helpers for boto3 clients backed by OneNexus credentials."""

    @staticmethod
    def create_s3_client(
        credentials: WorkloadIdentityS3Credentials,
        *,
        endpoint_url: str | None = None,
        region_name: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Create a boto3 S3 client backed by auto-refreshing OneNexus creds."""
        return credentials.client(endpoint_url=endpoint_url, region_name=region_name, **kwargs)


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _optional_datetime(value: object) -> datetime.datetime | None:
    if not isinstance(value, str):
        return None
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


__all__ = ["OneNexusBoto3Bridge", "WorkloadIdentityS3Credentials"]
