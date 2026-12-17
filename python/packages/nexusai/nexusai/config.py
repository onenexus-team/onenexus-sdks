import os
from urllib.parse import urlsplit


PLATFORM_BASE_URL = "https://ai-api-v3.ric1.onenexus-do.cloud"
PLATFORM_API_BASE_URL = f"{PLATFORM_BASE_URL}/api"
CAS_BASE_URL = "https://auth.onenexus-do.cloud"
S3_ENDPOINT_URL = os.getenv("ONENEXUS_S3_ENDPOINT_URL", "https://s3.onenexus-do.cloud")
CAS_S3_ROLE_NAME = os.getenv("ONENEXUS_CAS_S3_ROLE_NAME", "S3ObjectFullAccess")
DEFAULT_REGION = "us-east-1"
DEFAULT_EXPIRES_IN = 3600


def normalize_api_base_url(base_url: str) -> str:
    clean_url = base_url.rstrip("/")
    if clean_url.endswith("/api"):
        return clean_url
    return f"{clean_url}/api"


def s3_endpoint_for(cas_url: str) -> str:
    """S3 endpoint of the environment ``cas_url`` belongs to.

    ``ONENEXUS_S3_ENDPOINT_URL`` wins. Otherwise ``https://auth.<domain>`` maps to
    ``https://s3.<domain>`` (prod ``auth.onenexus.cloud`` -> ``s3.onenexus.cloud``,
    dev ``auth.onenexus-do.cloud`` -> ``s3.onenexus-do.cloud``), so a login saved
    for one environment never sends that environment's S3 credentials to another.
    Any other CAS host keeps the default endpoint.
    """

    override = os.getenv("ONENEXUS_S3_ENDPOINT_URL")
    if override:
        return override
    parts = urlsplit(cas_url)
    host = parts.hostname or ""
    if host.startswith("auth.") and parts.scheme == "https" and parts.port is None:
        return f"https://s3.{host.removeprefix('auth.')}"
    return S3_ENDPOINT_URL
