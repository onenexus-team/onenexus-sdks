# OneNexus.Sdk.MLOps

A .NET 10 Native AOT compatible client for the OneNexus MLOps service. Create `MLOpsClient` instances from a shared `OneNexusSdk` root with an `IAccessTokenCredential` from `OneNexus.Sdk.Core`.

```csharp
using OneNexus.Sdk.Core;
using OneNexus.Sdk.MLOps;
using OneNexus.Sdk.MLOps.Models;

using var sdk = new OneNexusSdk(new OneNexusSdkOptions
{
    Endpoints = ServiceCatalog.Create().With(MLOpsClient.ServiceName, serviceUrl),
});
MLOpsClient client = sdk.CreateMLOpsClient(credentials);
var page = await client.ListDatasetsAsync(new RpcListDatasetsRequest { Page = 1 }, cancellationToken);
var created = await client.CreateDatasetAsync(new RpcCreateDatasetRequest { Name = "training" },
    idempotencyKey: batchId, cancellationToken: cancellationToken);
```

Share one `OneNexusSdk` across calls and services; `MLOpsClient` is a lightweight facade and does not need to be disposed. When `baseUrl` is omitted, `CreateMLOpsClient` resolves `MLOpsClient.ServiceName` (`"mlops"`) from `OneNexusSdk.Endpoints` and falls back to `MLOpsClient.DefaultEndpoint` (`https://api-mlops.onenexus.cloud`).

Methods mirror the public RPC operation names, and models preserve the service's response envelopes. A list returns `Items` and `TotalPages`. Each paged list also has a `ListAll…Async` method, such as `ListAllDatasetsAsync`, that yields every item across pages of up to 100. The request's filters apply to every page. Its `Page` and `Limit` are ignored, and the request itself is not modified. The service pages by offset, so items created or removed during a listing can repeat or be skipped. For a delete that can return either an asynchronous action (HTTP 202) or no content (HTTP 204), the result is nullable. Service failures raise `OneNexus.Sdk.Core.PlatformException`, as in the CAS clients. Validation errors appear in `FieldErrors`, and `RequestId` and `TraceId` identify the failed call.

A replayable mutation receives one MLOps `Idempotency-Key` per invocation. Pass an explicit key to repeat the same logical request across calls. To use only health, inference-key validation or platform-key operations, create the client without CAS credentials (`sdk.CreateMLOpsClient()`). Control-plane operations require CAS credentials. Model discovery, Composer configuration, and WebTools search/fetch accept an explicit platform API key. The invocation proxy and metered web retrieval send a single request, because the service excludes them from its replay cache.

The package uses the public API exported at `specs/mlops/openapi.json`. Regenerate with `bash scripts/generate-dotnet-clients.sh mlops` from the SDK repository root.
