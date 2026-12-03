#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
# Share the pinned Kiota tool manifest with the Python and .NET SDKs.
cd "$root/python"
dotnet tool restore >/dev/null

services=(cas cas-support)
if (( $# )); then services=("$@"); fi

for service in "${services[@]}"; do
  spec="../specs/$service/openapi.json"
  case "$service" in
    cas)
      pkg="cas-client"
      client="CasGeneratedClient"
      ;;
    cas-support)
      pkg="cas-support-client"
      client="CasSupportGeneratedClient"
      ;;
    *)
      echo "Unknown TypeScript service: $service" >&2
      exit 1
      ;;
  esac

  out="../ts/packages/$pkg/src/generated"
  dotnet tool run kiota generate \
    --language typescript \
    --class-name "$client" \
    --openapi "$spec" \
    --output "$out" \
    --clean-output \
    --exclude-backward-compatible \
    --serializer none \
    --deserializer none \
    --structured-mime-types application/json \
    --log-level warning

  dotnet run "$root/scripts/strict-kiota-models.cs" -- \
    --language typescript \
    --spec "$root/specs/$service/openapi.json" \
    --output "$root/ts/packages/$pkg/src/generated"
done
