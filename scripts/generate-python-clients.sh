#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/python"
dotnet tool restore >/dev/null

services=(cas chronicle)
if (( $# )); then services=("$@"); fi

for service in "${services[@]}"; do
  additional_data="false"
  case "$service" in
    cas)
      pkg="cas-client"
      ns="onenexus_cas_client.generated"
      client="CasGeneratedClient"
      out_rel="packages/$pkg/src/onenexus_cas_client/generated"
      ;;
    chronicle)
      pkg="chronicle-client"
      ns="onenexus_chronicle_client.generated"
      client="ChronicleGeneratedClient"
      out_rel="packages/$pkg/src/onenexus_chronicle_client/generated"
      additional_data="true"
      ;;
    *)
      echo "Unknown Python service: $service" >&2
      exit 1
      ;;
  esac

  dotnet tool run kiota generate \
    --language python \
    --class-name "$client" \
    --namespace-name "$ns" \
    --openapi "../specs/$service/openapi.json" \
    --output "$out_rel" \
    --clean-output \
    --exclude-backward-compatible \
    --additional-data "$additional_data" \
    --structured-mime-types application/json \
    --log-level none

  dotnet run "$root/scripts/strict-kiota-models.cs" -- \
    --language python \
    --spec "$root/specs/$service/openapi.json" \
    --output "$root/python/$out_rel"
done
