#!/usr/bin/env bash
# Build, test, then stage the exact package bytes used by the SDK publisher.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
language="${1:?language required}"
version="${2:-$(cat VERSION)}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 1
export SDK_PACKAGE_VERSION="$version" PACKAGE_VERSION="$version"
out="$root/.artifacts/sdk/$language"
mkdir -p "$out"
# Callers use a fresh build directory; do not silently include old versions.
[[ -z "$(ls -A "$out")" ]] || { echo "Output already exists: $out" >&2; exit 1; }

smoke_check_nexusai_wheel() {
  local smoke_dir
  smoke_dir="$(mktemp -d)"
  trap "rm -rf -- $(printf '%q' "$smoke_dir")" EXIT
  uv venv --seed --python "$root/python/.venv/bin/python" "$smoke_dir/venv"
  # Install the freshly built sibling wheels first, then install nexusai with
  # --no-deps because its Requires-Dist URLs target the not-yet-published vX.Y.Z
  # GitHub Release, and install nexusai's public runtime dependencies explicitly.
  uv pip install --python "$smoke_dir/venv/bin/python" \
    "$out/onenexus_sdk_core-$version-py3-none-any.whl" \
    "$out/onenexus_cas_client-$version-py3-none-any.whl" \
    'boto3>=1.34' \
    'PyJWT[crypto]>=2.8'
  uv pip install --python "$smoke_dir/venv/bin/python" --no-deps \
    "$out/nexusai-$version-py3-none-any.whl"
  "$smoke_dir/venv/bin/python" -m pip check
  EXPECTED_VERSION="$version" "$smoke_dir/venv/bin/python" - <<'PY'
import importlib.metadata
import importlib.util
import os

import nexusai
from nexusai import NexusAIClient, OneNexusClient, RetryPolicy

expected_version = os.environ["EXPECTED_VERSION"]
assert "site-packages" in (nexusai.__file__ or "")
assert nexusai.__version__ == expected_version
assert NexusAIClient is OneNexusClient
assert RetryPolicy is not None
assert importlib.util.find_spec("nexusai.rpc_training") is None
assert importlib.util.find_spec("nexusai.storage") is None

reqs = importlib.metadata.requires("nexusai") or []
assert any(
    r.startswith("onenexus-sdk-core @ ") and f"/v{expected_version}/" in r and "#sha256=" in r
    for r in reqs
), reqs
assert any(
    r.startswith("onenexus-cas-client @ ") and f"/v{expected_version}/" in r and "#sha256=" in r
    for r in reqs
), reqs
PY
  "$smoke_dir/venv/bin/nexusai" --help >/dev/null
  [[ "$("$smoke_dir/venv/bin/nexusai" --version)" == "nexusai $version" ]]
  rm -rf -- "$smoke_dir"
  trap - EXIT
}

smoke_check_chronicle_wheel() {
  local smoke_dir
  smoke_dir="$(mktemp -d)"
  trap "rm -rf -- $(printf '%q' "$smoke_dir")" EXIT
  uv venv --seed --python "$root/python/.venv/bin/python" "$smoke_dir/venv"
  uv pip install --python "$smoke_dir/venv/bin/python" \
    "$out/onenexus_sdk_core-$version-py3-none-any.whl" \
    "$out/onenexus_chronicle_client-$version-py3-none-any.whl"
  "$smoke_dir/venv/bin/python" -m pip check
  EXPECTED_VERSION="$version" "$smoke_dir/venv/bin/python" - <<'PY'
import asyncio
from datetime import UTC, datetime
import importlib.metadata
import os
from pathlib import Path

import httpx
import onenexus_chronicle_client
from onenexus_chronicle_client import (
    AuditEventOutcome,
    ChronicleClient,
    GetAuditEventRequest,
    ListAuditEventsRequest,
)
from onenexus_sdk_core import AccessToken, OneNexusSdk, TokenGrantCredentials

expected_version = os.environ["EXPECTED_VERSION"]
pkg_file = onenexus_chronicle_client.__file__ or ""
assert "site-packages" in pkg_file, pkg_file
assert (Path(pkg_file).parent / "py.typed").is_file()
reqs = importlib.metadata.requires("onenexus-chronicle-client") or []
assert any(r.strip() == f"onenexus-sdk-core>={expected_version}" for r in reqs), reqs

async def exercise() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/ListAuditEvents":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "eventId": "01a29220-1a64-7018-bda1-956cff45d659",
                            "occurredAt": "2026-12-20T06:25:07.172421Z",
                            "service": "CAS",
                            "region": "global",
                            "action": "RemoveRoleAssignment",
                            "outcome": "success",
                        }
                    ],
                    "nextCursor": None,
                },
            )
        if request.url.path == "/api/GetAuditEvent":
            return httpx.Response(
                200,
                json={
                    "eventId": "01a29220-1a64-7018-bda1-956cff45d659",
                    "occurredAt": "2026-12-20T06:25:07.172421Z",
                    "receivedAt": "2026-12-20T07:03:11.004120Z",
                    "service": "CAS",
                    "region": "global",
                    "action": "RemoveRoleAssignment",
                    "outcome": "success",
                    "schemaVersion": 1,
                    "delegatedActors": [],
                    "payload": {"roleName": "AIOperator", "effectiveDate": "2026-12-20"},
                },
            )
        raise AssertionError(f"Unexpected path: {request.url.path}")

    creds = TokenGrantCredentials(
        token=AccessToken("at-smoke", datetime(2030, 1, 1, tzinfo=UTC))
    )
    async with OneNexusSdk(transport=httpx.MockTransport(handler)) as sdk:
        async with ChronicleClient(sdk=sdk, credentials=creds) as client:
            page = await client.list_audit_events(
                ListAuditEventsRequest(
                    from_="2026-12-20T00:00:00Z",
                    to="2026-12-21T00:00:00Z",
                )
            )
            assert len(page.items) == 1
            assert page.items[0].outcome is AuditEventOutcome.Success
            detail = await client.get_audit_event(
                GetAuditEventRequest(event_id=page.items[0].event_id)
            )
            assert detail.payload == {"roleName": "AIOperator", "effectiveDate": "2026-12-20"}

asyncio.run(exercise())
PY
  rm -rf -- "$smoke_dir"
  trap - EXIT
}

case "$language" in
  python)
    (
      cd python
      uv sync --all-extras --frozen
      uv run --frozen ruff check .
      uv run --frozen mypy packages
      uv run --frozen pytest -q
    )
    bash scripts/build-python-wheels.sh --version "$version" --out-dir "$out"
    # uv adds an output-directory marker; only package bytes belong in the release.
    rm -f "$out/.gitignore"
    smoke_check_nexusai_wheel
    smoke_check_chronicle_wheel
    ;;
  typescript)
    pnpm --dir ts install --frozen-lockfile
    pnpm --dir ts package
    for name in sdk-core cas-client chronicle-client; do
      cp "ts/.local-packages/onenexus-team-$name-$version.tgz" "$out/"
    done
    ;;
  dotnet)
    bash scripts/check-dotnet-clients.sh "$out"
    ;;
  go)
    bash scripts/check-go-sdkcore.sh
    cp ".artifacts/go-sdkcore/sdkcore-go-v$version.zip" "$out/"
    ;;
  *) echo 'Unknown SDK language' >&2; exit 1 ;;
esac
python3 scripts/verify-sdk-artifacts.py "$language" "$version" "$out"
