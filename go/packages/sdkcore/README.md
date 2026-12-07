# `sdkcore` (Go)

Minimal, standard-library-only Layer 1 SDK primitives for Go services talking to OneNexus CAS and platform services.

## Included primitives

- **`SDK` & `ServiceCatalog`**: shared `*http.Client` (no automatic redirects, bounded dial timeout), origin-bound `Transport` & `SDK.AuthorizedClient(baseURL, creds)` bearer-token middleware with per-origin plain-HTTP opt-in and redirects/cookies disabled, immutable case-insensitive endpoint catalog (`With` / `WithInsecureHTTP` / `Lookup`), strict endpoint validation, and server clock-skew tracking (`Clock` / `SystemClock`).
- **`TokenCache`**: single-flight bearer token cache implementing `Credentials` and `Invalidator`, honoring individual caller context cancellation while propagating context values via `context.WithoutCancel`, background renewal in the last 5 minutes before expiry, proactive refresh leeway (both clamped to half lifetime for short-lived tokens), and never falling back to expired tokens on mint failure.
- **Credentials & Errors**:
  - `TokenGrantCredentials` (`NewStaticTokenCredentials` / `SDK.NewTokenGrantCredentials` with optional `OnRefresh` rotation hook)
  - `PrivateKeyJWTCredentials` (RS256, PS256, and ES256 `client_credentials` + `private_key_jwt`, >=2048-bit RSA enforcement, optional `SigningKeyProvider` rotation, and `ParsePEMPrivateKey`)
  - `WorkloadIdentityCredentials` (pluggable `SubjectTokenProvider`, e.g. SPIRE JWT-SVID, plus `SubjectTokenFromFile` / `SDK.NewWorkloadIdentityFileCredentials`)
  - `AuthenticationError`, `OIDCError`, `ErrStaleCredentials`, and `ErrIssuerMismatch`, with automatic secret redaction in `fmt` and `log/slog` on `AccessToken` and `TokenGrant`.

## Renewal and rejected tokens

In the last 5 minutes before a cached token expires, `Token` still returns it at once and starts one refresh in the background; a failed renewal fails no request and is retried by the next caller at least 10 seconds later. Callers wait for a refresh only once the token is inside the refresh leeway (30 seconds by default).

When a service answers `401`, `Transport` calls `Invalidate` on credentials that implement the optional `Invalidator` interface (all built-in credentials do), so the next request carries a new token; it does not retry the request. Code that sends the token itself, for example over gRPC, calls `Invalidate` on its own `401` or `UNAUTHENTICATED`. Invalidating is ignored for a token younger than 10 seconds and for credentials that cannot get another token, such as `NewStaticTokenCredentials`; a refresh token is kept. The full rules shared by every language are in [Renewal and rejected tokens](../../../README.md#renewal-and-rejected-tokens).

## Local check

```sh
bash scripts/check-go-sdkcore.sh
```
