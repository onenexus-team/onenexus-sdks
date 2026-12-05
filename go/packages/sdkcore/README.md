# `sdkcore` (Go)

Minimal, standard-library-only Layer 1 SDK primitives for Go services talking to OneNexus CAS and platform services.

## Included primitives

- **`SDK` & `ServiceCatalog`**: shared `*http.Client` (no automatic redirects, bounded dial timeout), origin-bound `Transport` & `SDK.AuthorizedClient(baseURL, creds)` bearer-token middleware with per-origin plain-HTTP opt-in and redirects/cookies disabled, immutable case-insensitive endpoint catalog (`With` / `WithInsecureHTTP` / `Lookup`), strict endpoint validation, and server clock-skew tracking (`Clock` / `SystemClock`).
- **`TokenCache`**: single-flight bearer token cache implementing `Credentials`, honoring individual caller context cancellation while propagating context values via `context.WithoutCancel`, proactive refresh leeway (clamped to half lifetime for short-lived tokens), and never falling back to expired tokens on mint failure.
- **Credentials & Errors**:
  - `TokenGrantCredentials` (`NewStaticTokenCredentials` / `SDK.NewTokenGrantCredentials` with optional `OnRefresh` rotation hook)
  - `PrivateKeyJWTCredentials` (RS256, PS256, and ES256 `client_credentials` + `private_key_jwt`, >=2048-bit RSA enforcement, optional `SigningKeyProvider` rotation, and `ParsePEMPrivateKey`)
  - `WorkloadIdentityCredentials` (pluggable `SubjectTokenProvider`, e.g. SPIRE JWT-SVID, plus `SubjectTokenFromFile` / `SDK.NewWorkloadIdentityFileCredentials`)
  - `AuthenticationError`, `OIDCError`, `ErrStaleCredentials`, and `ErrIssuerMismatch`, with automatic secret redaction in `fmt` and `log/slog` on `AccessToken` and `TokenGrant`.

## Local check

```sh
bash scripts/check-go-sdkcore.sh
```
