# OneNexus.Sdk.Cas.Support

A .NET 10 client for the CAS Support API. Create `CasSupportClient` instances from a shared `OneNexusSdk` root using credentials authorized for the corresponding administrative operation.

```csharp
using OneNexus.Sdk.Cas.Support;
using OneNexus.Sdk.Cas.Support.Models;
using OneNexus.Sdk.Core;

static async Task<CreateTenantResponse> CreateTenantAsync(OneNexusSdk sdk, IAccessTokenCredential credentials, CancellationToken cancellationToken)
{
    CasSupportClient support = sdk.CreateCasSupportClient(credentials);
    return await support.CreateTenantAsync(
        new CreateTenantRequest { DisplayName = "Example", RootEmail = "admin@example.com", RootDisplayName = "Admin" },
        cancellationToken);
}
```

Share one `OneNexusSdk` across calls and services; `CasSupportClient` is a lightweight facade and does not need to be disposed. When `baseUrl` is omitted, `CreateCasSupportClient` resolves `CasSupportClient.ServiceName` (`"cas-support"`), then falls back to `"cas"` in `OneNexusSdk.Endpoints`, and finally to `CasSupportClient.DefaultEndpoint` (`https://auth.onenexus.cloud`).

Keyed operations such as `CreateTenantAsync` accept an explicit `idempotencyKey` to reuse with the same request after a timeout. Omit it for a new automatically generated key. The SDK sets required mutation headers, sends an empty JSON object for argumentless S3 administration operations, and returns a plain `Task` for operations with a 204 response.
