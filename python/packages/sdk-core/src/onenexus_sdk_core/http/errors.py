"""Typed error hierarchy mapped from RFC 9457 Problem Details responses.

Mirrors the ``PlatformError`` family in ``@onenexus/sdk-core``. Each non-2xx
response from a platform API carries an ``application/problem+json`` body with a
machine-readable ``code``; :func:`parse_platform_error` maps that code (falling
back to the HTTP status) to the matching :class:`PlatformError` subclass.
"""

from __future__ import annotations

from typing import Any

import httpx


class PlatformError(Exception):
    """Base class for typed platform API errors."""

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: str | None = None,
        detail: str | None = None,
        request_id: str | None = None,
        field_errors: dict[str, list[str]] | None = None,
        problem_type: str | None = None,
        title: str | None = None,
        instance: str | None = None,
        retry_after: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.detail = detail
        self.request_id = request_id
        self.field_errors = field_errors
        self.problem_type = problem_type
        self.title = title
        self.instance = instance
        self.retry_after = retry_after


class InvalidArgumentError(PlatformError):
    """The request was malformed or failed validation (HTTP 400)."""


class UnauthenticatedError(PlatformError):
    """The request lacked valid authentication (HTTP 401)."""


class ForbiddenError(PlatformError):
    """The caller is authenticated but not permitted (HTTP 403)."""


class NotFoundError(PlatformError):
    """The target resource does not exist (HTTP 404)."""


class AlreadyExistsError(PlatformError):
    """The resource already exists (HTTP 409)."""


class FailedPreconditionError(PlatformError):
    """A precondition for the operation was not met (HTTP 412/422)."""


class ResourceExhaustedError(PlatformError):
    """A quota or rate limit was exceeded (HTTP 429)."""


class UnavailableError(PlatformError):
    """The service is temporarily unavailable (HTTP 502/503/504)."""


class InternalError(PlatformError):
    """The service encountered an unexpected condition (HTTP 5xx)."""


_CODE_MAP: dict[str, type[PlatformError]] = {
    "invalid_argument": InvalidArgumentError,
    "unauthenticated": UnauthenticatedError,
    "permission_denied": ForbiddenError,
    "forbidden": ForbiddenError,
    "not_found": NotFoundError,
    "already_exists": AlreadyExistsError,
    "failed_precondition": FailedPreconditionError,
    "resource_exhausted": ResourceExhaustedError,
    "unavailable": UnavailableError,
    "internal": InternalError,
}

_STATUS_MAP: dict[int, type[PlatformError]] = {
    400: InvalidArgumentError,
    401: UnauthenticatedError,
    403: ForbiddenError,
    404: NotFoundError,
    409: AlreadyExistsError,
    412: FailedPreconditionError,
    422: FailedPreconditionError,
    429: ResourceExhaustedError,
    502: UnavailableError,
    503: UnavailableError,
    504: UnavailableError,
}


def parse_platform_error(response: httpx.Response) -> PlatformError:
    """Build the typed :class:`PlatformError` for a non-2xx ``response``."""
    body = _read_problem_body(response)
    status = response.status_code
    code = _opt_str(body.get("code"))
    detail = _opt_str(body.get("detail"))
    request_id = _opt_str(body.get("requestId"))
    title = _opt_str(body.get("title"))
    problem_type = _opt_str(body.get("type"))
    instance = _opt_str(body.get("instance"))
    retry_after = response.headers.get("retry-after")

    error_cls = _CODE_MAP.get((code or "").lower()) or _STATUS_MAP.get(status)
    if error_cls is None:
        error_cls = InternalError if status >= 500 else PlatformError

    field_errors = _read_field_errors(body)
    message = detail or title or f"platform request failed with status {status}"
    return error_cls(
        message,
        status=status,
        code=code,
        detail=detail,
        request_id=request_id,
        field_errors=field_errors,
        problem_type=problem_type,
        title=title,
        instance=instance,
        retry_after=retry_after,
    )


def _read_problem_body(response: httpx.Response) -> dict[str, Any]:
    content_type = response.headers.get("content-type")
    if content_type is not None:
        media_type = content_type.split(";", 1)[0].strip().lower()
        is_json = media_type in {"", "application/problem+json", "application/json"} or (
            media_type.endswith("+json")
        )
        if not is_json:
            return {}
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _read_field_errors(body: dict[str, Any]) -> dict[str, list[str]] | None:
    errors = body.get("errors")
    if not isinstance(errors, dict):
        return None
    result: dict[str, list[str]] = {}
    for key, value in errors.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, str):
            result[key] = [value]
        elif isinstance(value, list):
            messages = [item for item in value if isinstance(item, str)]
            if messages:
                result[key] = messages
    return result or None


def _opt_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


__all__ = [
    "AlreadyExistsError",
    "FailedPreconditionError",
    "ForbiddenError",
    "InternalError",
    "InvalidArgumentError",
    "NotFoundError",
    "PlatformError",
    "ResourceExhaustedError",
    "UnauthenticatedError",
    "UnavailableError",
    "parse_platform_error",
]
