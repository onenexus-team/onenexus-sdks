# OneNexus.Sdk.Core

Shared SDK root, credentials, endpoint catalog and HTTP behavior for OneNexus .NET 10 clients.

## Entry point and lifecycle

Create one `OneNexusSdk` instance per application or configuration, share it across all service clients (`CasClient`, `MLOpsClient`) and OIDC credentials, and dispose it on shutdown. Each `OneNexusSdk` owns its HTTP connection pool (or wraps a caller-owned `HttpClient`) and a shared `ClientContext` clock—there is no process-wide static `HttpClient`.

```csharp
using OneNexus.Sdk.Core;

using var sdk = new OneNexusSdk(new OneNexusSdkOptions
{
    Endpoints = ServiceCatalog.Create()
        .With("cas", new Uri("https://auth.staging.onenexus.cloud"))
        .With("mlops", new Uri("https://ai-api-v3.ric1.staging.onenexus.cloud")),
});

var credentials = sdk.CreateWorkloadIdentityCredentials();
```

Service clients created from `sdk` (such as `sdk.CreateCasClient(credentials)` and `sdk.CreateMLOpsClient(credentials)`) are lightweight, non-disposable facades that share `sdk`'s HTTP transport, server clock-skew state and endpoint catalog.

## Credentials

| Credential | Factory on `OneNexusSdk` | Use |
|---|---|---|
| `TokenGrantCredentials` | `CreateTokenGrantCredentials` | Wrap a CAS bearer token from your application's login flow. Supply a `TokenGrant` containing a refresh token and `OidcOptions` with a client ID to enable refresh. Read `Snapshot` to persist the latest grant after rotation. Static tokens can also be constructed directly with `new TokenGrantCredentials(accessToken)`. |
| `PrivateKeyJwtCredentials` | `CreatePrivateKeyJwtCredentials` | Pass `OidcOptions` with a client ID and Microsoft IdentityModel `SigningCredentials` for the registered key. Set the key's ID and use RS256, PS256 or ES256. |
| `WorkloadIdentityFileCredentials` | `CreateWorkloadIdentityCredentials` | Exchange a runtime-projected JWT. The default file is `/var/run/secrets/onenexus/token`. The credential reads it again for each refresh. |

When `OidcOptions.Issuer` is omitted, credentials resolve the `"cas"` endpoint from `OneNexusSdk.Endpoints` (falling back to `https://auth.onenexus.cloud`). Credentials discover the token endpoint or accept a trusted explicit endpoint. Await `GetTokenAsync` once per call. A fresh cached token completes its `ValueTask<AccessToken>` synchronously. All three credentials share refresh work across callers. Cancellation of one caller stops its wait. An expired token without a refresh grant raises `StaleCredentialsException`.

### Renewal and rejected tokens

When the cached token has 5 minutes or less left (at most half its lifetime), `GetTokenAsync` still returns it at once and starts one refresh in the background. If that refresh fails, no caller sees the error, and the next one starts at least 10 seconds later. Only inside the refresh leeway (30 seconds by default) do callers wait for the shared refresh and get its token or its error.

When a service refuses a token before it expires, call `Invalidate(token)` on the credential. If the token is still the cached one, was obtained at least 10 seconds ago, and the credential can get another, the next `GetTokenAsync` waits for a new token; the refresh token is kept. Otherwise it does nothing. It never blocks, throws or starts a refresh. Service clients do this for every 401 response. Code that sends the token itself, for example over gRPC, calls it on its own 401 or `UNAUTHENTICATED`. `IAccessTokenCredential.Invalidate` does nothing by default, and a credential that cannot refresh (a static token, or a grant without a refresh token) ignores it and never renews early. The same rules apply in every language; see [Renewal and rejected tokens](https://github.com/onenexus-team/onenexus-sdks/blob/main/README.md#renewal-and-rejected-tokens).

## Transport, retries and `IHttpClientFactory`

`OneNexusSdkOptions` accepts a caller-owned `HttpClient`, a `ServiceCatalog`, a `ClientContext`, a timeout and retry limits. Defaults allow two retries, cap retry delays at five seconds, and time out a logical service or OIDC call after 30 seconds. The credential clock uses `Date` headers from service and token responses, including rejected responses. Credentials refresh 30 seconds before expiry by default (capped at half the issued lifetime for CAS tokens). A 401 invalidates the refused token and can trigger an immediate retry if the credential then returns a different bearer token. A server-requested `Retry-After` longer than the configured maximum returns the original HTTP error immediately. Service URLs and token endpoints require HTTPS except for loopback HTTP.

To integrate with `IHttpClientFactory` in ASP.NET Core or Generic Host applications, register a Keyed Singleton `HttpClient` configured with `OneNexusSdkOptions.ConfigureHttpHandler` and infinite handler lifetime (so `SocketsHttpHandler.PooledConnectionLifetime` handles DNS rotation without captive-dependency issues):

```csharp
services.AddHttpClient("OneNexus")
    .AddAsKeyed(ServiceLifetime.Singleton)
    .UseSocketsHttpHandler((handler, _) => OneNexusSdkOptions.ConfigureHttpHandler(handler))
    .SetHandlerLifetime(Timeout.InfiniteTimeSpan);

services.AddSingleton(sp => new OneNexusSdk(new OneNexusSdkOptions
{
    HttpClient = sp.GetRequiredKeyedService<HttpClient>("OneNexus"),
}));
```

When using custom `DelegatingHandler` middleware outside DI, set the innermost handler to `OneNexusSdkOptions.CreateDefaultHttpHandler()`, pass the resulting `HttpClient` in `OneNexusSdkOptions.HttpClient`, reuse it across requests, and dispose it when finished (`OneNexusSdk.Dispose()` does not dispose an injected `HttpClient`). Keep redirects disabled so token grant bodies stay at the intended endpoint, configure no second retry policy on the injected `HttpClient`, and keep authorization headers and request/response bodies out of logs and traces.

Problem Details responses from every service client raise `PlatformException`, which is an `HttpRequestException`. Use `ProblemType` or `Code` to distinguish conflicts such as `failed_precondition` and `already_exists`. HTTP status, detail, and validation messages grouped by field are available when supplied. `RequestId` and `TraceId` come from the problem body, or else from the `X-Request-ID` and `X-Trace-Id` response headers. An error response without a problem body raises a plain `HttpRequestException` with its status.
