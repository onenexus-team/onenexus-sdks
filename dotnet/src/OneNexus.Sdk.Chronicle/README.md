# OneNexus.Sdk.Chronicle

A .NET 10 client for the OneNexus Chronicle Customer Audit History API (`/api/ListAuditEvents` and `/api/GetAuditEvent`). Create `ChronicleClient` instances from a shared `OneNexusSdk` root. Request and response models come from the committed Chronicle OpenAPI contract.

```csharp
using OneNexus.Sdk.Chronicle;
using OneNexus.Sdk.Chronicle.Models;
using OneNexus.Sdk.Core;

static async Task ListRecentAsync(OneNexusSdk sdk, IAccessTokenCredential credentials, CancellationToken cancellationToken)
{
    ChronicleClient chronicle = sdk.CreateChronicleClient(credentials);
    DateTimeOffset to = DateTimeOffset.UtcNow;
    DateTimeOffset from = to.AddDays(-7);

    var request = new ListAuditEventsRequest
    {
        From = from.ToString("O"),
        To = to.ToString("O"),
        Service = "CAS",
    };

    await foreach (AuditEventSummaryResponse item in chronicle.ListAllAuditEventsAsync(request, cancellationToken))
    {
        Console.WriteLine($"{item.OccurredAt} {item.Service}.{item.Action} ({item.Outcome})");
    }
}
```

Share one `OneNexusSdk` across calls and services; `ChronicleClient` is a lightweight facade and does not need to be disposed. When `baseUrl` is omitted, `CreateChronicleClient` resolves `ChronicleClient.ServiceName` (`"chronicle"`) from `OneNexusSdk.Endpoints` and falls back to `ChronicleClient.DefaultEndpoint` (`https://chronicle.onenexus.cloud`). To query a regional Chronicle deployment (such as `https://chronicle.ric1.onenexus.cloud`), pass its origin as `baseUrl`.

`ListAllAuditEventsAsync` follows `NextCursor` across every page without modifying the caller's request. When `PageSize` is omitted on the request, each page requests up to 100 items (the server maximum). Any `Cursor` on the initial request is ignored on the first page. A repeated cursor raises `InvalidDataException`.

Event payloads on `AuditEventDetailResponse` use the generated `JsonElement.AdditionalData` dictionary for arbitrary JSON members.
