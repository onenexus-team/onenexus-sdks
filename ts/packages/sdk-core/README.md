# `@onenexus-team/sdk-core`

Shared credentials, `ClientContext`, and Kiota HTTP middleware for the OneNexus
TypeScript service clients. See [`ts/README.md`](https://github.com/onenexus-team/onenexus-sdks/blob/main/ts/README.md) for the
architecture and the repository [`README.md`](https://github.com/onenexus-team/onenexus-sdks/blob/main/README.md) for the
language-agnostic design.

## Token renewal and rejected tokens

Built-in credentials renew their token in the background. In the last 5 minutes
before expiry, down to `refreshLeewayMs`, `resolve()` returns the cached token at
once and starts one refresh that no caller waits for; a failed renewal reaches no
caller and is tried again by the next caller at least 10 seconds later. Both
windows are clamped to half the token's lifetime.

`Credentials.invalidate?(token)` tells a credential that a service refused the
token before it expired. Every built-in credential implements it: if the token is
still the cached one, was obtained at least 10 seconds ago, and the credential can
get another, the next `resolve()` waits for a new token (a refresh token is
kept). Otherwise it does nothing. `PlatformTransportMiddleware` invalidates the
token of every `401` before its one re-resolve-and-retry; code that sends the
token itself, for example over gRPC, calls it on its own `401`.

The full rules are in
[Renewal and rejected tokens](https://github.com/onenexus-team/onenexus-sdks/blob/main/README.md#renewal-and-rejected-tokens).
