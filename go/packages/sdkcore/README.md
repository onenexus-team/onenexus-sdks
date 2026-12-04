# `sdkcore` (Go)

Minimal, standard-library-only Layer 1 SDK primitives for Go services talking to OneNexus CAS and platform services.

## Included primitives

- **`SDK` & `ServiceCatalog`**: shared `*http.Client` (no automatic redirects, bounded dial timeout), immutable case-insensitive endpoint catalog with strict HTTPS/loopback defaults and explicit `AllowInsecureHTTP` opt-in for trusted in-cluster endpoints, and server clock-skew tracking (`Clock` / `SystemClock`).
- **`TokenCache`**: single-flight bearer token cache honoring individual caller context cancellation, proactive refresh leeway (clamped to half lifetime for short-lived tokens), and never falling back to expired tokens on mint failure.
- **Credentials**:
  - `TokenGrantCredentials` (`NewStaticTokenCredentials` / `SDK.NewTokenGrantCredentials`)
  - `PrivateKeyJwtCredentials` (RS256, PS256, and ES256 `client_credentials` + `private_key_jwt`, with optional `SigningKeyProvider` rotation and `ParsePEMPrivateKey`)
  - `WorkloadIdentityCredentials` (pluggable `SubjectTokenProvider`, e.g. SPIRE JWT-SVID) and `WorkloadIdentityFileCredentials` (file-backed projection re-read on every refresh)

## Local check

```sh
bash scripts/check-go-sdkcore.sh
```
