#!/usr/bin/env bash
# Build, test, then stage the exact package bytes used by the SDK publisher.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
language="${1:?language required}"
version="${2:-$(cat VERSION)}"
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || exit 1
export SDK_PACKAGE_VERSION="$version" PACKAGE_VERSION="$version"
export ONENEXUS_LOGGING_SCENARIOS="$root/tests/logging/scenarios.json"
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
    SDK_CHECK_WHEEL="$out/onenexus_observability_python-$version-py3-none-any.whl" bash scripts/check-python-observability.sh
    smoke_check_nexusai_wheel
    ;;
  typescript)
    pnpm --dir ts install --frozen-lockfile
    pnpm --dir ts package
    bash scripts/check-typescript-observability.sh
    cp ".artifacts/typescript-observability/onenexus-team-observability-$version.tgz" "$out/"
    for name in sdk-core cas-client cas-support-client; do
      cp "ts/.local-packages/onenexus-team-$name-$version.tgz" "$out/"
    done
    ;;
  dotnet)
    bash scripts/check-dotnet-observability.sh
    bash scripts/check-dotnet-clients.sh "$out"
    cp ".artifacts/dotnet/$version/OneNexus.Observability.$version.nupkg" "$out/"
    ;;
  go)
    bash scripts/check-go-observability.sh
    bash scripts/check-go-sdkcore.sh
    cp ".artifacts/go-observability/observability-go-v$version.zip" "$out/"
    cp ".artifacts/go-sdkcore/sdkcore-go-v$version.zip" "$out/"
    ;;
  *) echo 'Unknown SDK language' >&2; exit 1 ;;
esac
python3 scripts/verify-sdk-artifacts.py "$language" "$version" "$out"
