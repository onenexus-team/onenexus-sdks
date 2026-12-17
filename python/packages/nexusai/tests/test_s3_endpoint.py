from __future__ import annotations

import pytest

from nexusai import OneNexusClient
from nexusai.config import S3_ENDPOINT_URL, s3_endpoint_for


@pytest.fixture(autouse=True)
def no_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ONENEXUS_S3_ENDPOINT_URL", raising=False)


@pytest.mark.parametrize(
    ("cas_url", "expected"),
    [
        ("https://auth.onenexus.cloud", "https://s3.onenexus.cloud"),
        ("https://auth.onenexus.cloud/", "https://s3.onenexus.cloud"),
        ("https://auth.onenexus-do.cloud", "https://s3.onenexus-do.cloud"),
        ("https://cas.example.test", S3_ENDPOINT_URL),
        ("http://auth.localhost", S3_ENDPOINT_URL),
        ("https://auth.example.test:8443", S3_ENDPOINT_URL),
    ],
)
def test_s3_endpoint_follows_the_cas_environment(cas_url: str, expected: str) -> None:
    assert s3_endpoint_for(cas_url) == expected


def test_environment_override_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONENEXUS_S3_ENDPOINT_URL", "https://s3.custom.test")

    assert s3_endpoint_for("https://auth.onenexus.cloud") == "https://s3.custom.test"


def test_prod_client_uses_prod_s3_unless_told_otherwise() -> None:
    prod = OneNexusClient(
        token="t",
        base_url="https://api-mlops.onenexus.cloud",
        cas_url="https://auth.onenexus.cloud",
    )
    explicit = OneNexusClient(
        token="t",
        cas_url="https://auth.onenexus.cloud",
        s3_endpoint_url="https://s3.other.test",
    )

    assert prod.s3_endpoint_url == "https://s3.onenexus.cloud"
    assert explicit.s3_endpoint_url == "https://s3.other.test"
