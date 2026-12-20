using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Kiota.Abstractions.Serialization;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Chronicle;
using OneNexus.Sdk.Chronicle.Models;
using OneNexus.Sdk.Core;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Chronicle.Tests;

[TestClass]
public sealed class ChronicleBehaviorTests
{
    private const string EventId1 = "01a29220-1a64-7018-bda1-956cff45d659";
    private const string EventId2 = "01a29220-192f-766b-b50f-1a209e472468";
    private static readonly Uri RegionalOrigin = new Uri("https://chronicle.ric1.example.test");
    private static readonly string[] ExpectedEventIds = [EventId1, EventId2];
    private static readonly string[] ExpectedDelegatedActors = ["onenexus:workload/tenant/t-1/agent-1"];
    private static readonly string[] ExpectedInvalidatedTokens = ["stale-token"];
    private static readonly string[] ExpectedAuthHeaders = ["Bearer stale-token", "Bearer fresh-token"];

    private static ListAuditEventsRequest WindowRequest(string? service = null, int? pageSize = null, string? cursor = null) =>
        new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
            Service = service,
            PageSize = pageSize,
            Cursor = cursor,
        };

    private static JsonObject SummaryObj(string eventId = EventId1, string outcome = "success", string? actorUri = "onenexus:user/u-1", string? reasonCode = null) =>
        new JsonObject
        {
            ["eventId"] = eventId,
            ["occurredAt"] = "2026-12-20T06:25:07.172421Z",
            ["service"] = "CAS",
            ["region"] = "ric1",
            ["actorUri"] = actorUri,
            ["action"] = "RemoveRoleAssignment",
            ["resourceUri"] = actorUri is null ? null : "onenexus:cas:global:tenant/t-1:role/AIOperator",
            ["outcome"] = outcome,
            ["reasonCode"] = reasonCode,
        };

    private static string PageJson(string? nextCursor, params JsonObject[] items) =>
        new JsonObject
        {
            ["items"] = new JsonArray(items),
            ["nextCursor"] = nextCursor,
        }.ToJsonString();

    [TestMethod]
    public async Task ListAuditEventsSendsFiltersAndPreservesTimestampsAndNulls()
    {
        JsonNode? observedBody = null;
        string? observedAuth = null;
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            Assert.AreEqual(new Uri(RegionalOrigin, "/api/ListAuditEvents"), request.RequestUri);
            observedAuth = request.Headers.Authorization?.ToString();
            observedBody = JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct));
            return TestHandler.Json(PageJson(
                "opaque-cursor-1",
                SummaryObj(EventId1),
                SummaryObj(EventId2, outcome: "denied", actorUri: null, reasonCode: "permission_denied")));
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Endpoints = ServiceCatalog.Create().With(ChronicleClient.ServiceName, RegionalOrigin),
        });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token("list-tok"));

        ListAuditEventsResponse page = await client.ListAuditEventsAsync(new ListAuditEventsRequest
        {
            From = "2026-12-19T00:00:00Z",
            To = "2026-12-20T23:59:59Z",
            Service = "CAS",
            Action = "RemoveRoleAssignment",
            Outcome = AuditEventOutcome.Success,
            RequestId = "req-123",
            PageSize = 25,
            Cursor = "prev-cursor",
        });

        Assert.AreEqual("Bearer list-tok", observedAuth);
        Assert.AreEqual("2026-12-19T00:00:00Z", (string?)observedBody!["from"]);
        Assert.AreEqual("success", (string?)observedBody["outcome"]);
        Assert.AreEqual(25, (int?)observedBody["pageSize"]);
        Assert.AreEqual("opaque-cursor-1", page.NextCursor);
        Assert.HasCount(2, page.Items);
        Assert.AreEqual("2026-12-20T06:25:07.172421Z", page.Items[0].OccurredAt);
        Assert.IsNull(page.Items[0].ReasonCode);
        Assert.IsNull(page.Items[1].ActorUri);
        Assert.AreEqual(AuditEventOutcome.Denied, page.Items[1].Outcome);
        Assert.AreEqual("permission_denied", page.Items[1].ReasonCode);
    }

    [TestMethod]
    public async Task ListAllAuditEventsPagesWithoutMutatingRequestAndRejectsRepeatedCursor()
    {
        var bodies = new List<JsonNode>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            bodies.Add(JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct))!);
            return TestHandler.Json(bodies.Count switch
            {
                1 => PageJson("c-2"),
                2 => PageJson("c-3", SummaryObj(EventId1)),
                _ => PageJson(null, SummaryObj(EventId2)),
            });
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);
        ListAuditEventsRequest request = WindowRequest(service: "CAS", pageSize: 10, cursor: "stale");

        var ids = new List<string>();
        await foreach (AuditEventSummaryResponse item in client.ListAllAuditEventsAsync(request))
        {
            ids.Add(item.EventId);
        }

        CollectionAssert.AreEqual(ExpectedEventIds, ids);
        Assert.AreEqual("stale", request.Cursor);
        Assert.IsNull(bodies[0]["cursor"]);
        Assert.AreEqual(10, (int?)bodies[0]["pageSize"]);
        Assert.AreEqual("c-2", (string?)bodies[1]["cursor"]);
        Assert.AreEqual("c-3", (string?)bodies[2]["cursor"]);

        using var repeatHttp = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(PageJson("stuck", SummaryObj())))));
        using var repeatSdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = repeatHttp });
        await Assert.ThrowsExactlyAsync<InvalidDataException>(async () =>
        {
            await foreach (AuditEventSummaryResponse _ in repeatSdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin).ListAllAuditEventsAsync(WindowRequest()))
            {
            }
        });
    }

    [TestMethod]
    public async Task GetAuditEventReadsEnvelopeAndNestedPayload()
    {
        Uri? seenUri = null;
        string? seenBody = null;
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            seenUri = request.RequestUri;
            seenBody = await request.Content!.ReadAsStringAsync(ct);
            JsonObject detail = SummaryObj(EventId1);
            detail["receivedAt"] = "2026-12-20T07:03:11.004120Z";
            detail["schemaVersion"] = 1;
            detail["clientId"] = "console-web";
            detail["requestId"] = "req-1";
            detail["delegatedActors"] = new JsonArray("onenexus:workload/tenant/t-1/agent-1");
            detail["payload"] = new JsonObject
            {
                ["roleName"] = "AIOperator",
                ["removedCount"] = 1,
                ["nested"] = new JsonObject { ["active"] = true },
            };
            return TestHandler.Json(detail.ToJsonString());
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        AuditEventDetailResponse detail = await sdk.CreateChronicleClient(WireTests.Token())
            .GetAuditEventAsync(new GetAuditEventRequest { EventId = EventId1 });

        Assert.AreEqual(new Uri(ChronicleClient.DefaultEndpoint, "/api/GetAuditEvent"), seenUri);
        using (var doc = JsonDocument.Parse(seenBody!))
        {
            Assert.AreEqual(EventId1, doc.RootElement.GetProperty("eventId").GetString());
        }
        Assert.AreEqual("2026-12-20T07:03:11.004120Z", detail.ReceivedAt);
        CollectionAssert.AreEqual(ExpectedDelegatedActors, detail.DelegatedActors);
        Assert.AreEqual("AIOperator", detail.Payload.AdditionalData["roleName"]);
        Assert.AreEqual(1m, Convert.ToDecimal(detail.Payload.AdditionalData["removedCount"], CultureInfo.InvariantCulture));
        var nested = (UntypedObject)detail.Payload.AdditionalData["nested"];
        Assert.IsTrue(((UntypedBoolean)nested.GetValue()["active"]).GetValue());
    }

    [TestMethod]
    [DataRow(HttpStatusCode.BadRequest, "https://onenexus.dev/problems/chronicle/invalid-filter", "Invalid timestamps.")]
    [DataRow(HttpStatusCode.Unauthorized, "https://onenexus.dev/problems/chronicle/unauthenticated", "Authentication required.")]
    [DataRow(HttpStatusCode.Forbidden, "https://onenexus.dev/problems/chronicle/forbidden", "Not authorized.")]
    [DataRow(HttpStatusCode.NotFound, "https://onenexus.dev/problems/chronicle/not-found", "Event not found.")]
    [DataRow(HttpStatusCode.ServiceUnavailable, "https://onenexus.dev/problems/chronicle/unavailable", "Temporarily unavailable.")]
    public async Task MapsChronicleProblemDetailsToPlatformException(HttpStatusCode status, string problemType, string title)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(
            $$"""{"type":"{{problemType}}","title":"{{title}}","status":{{(int)status}},"traceId":"trace-1"}""",
            status,
            "application/problem+json"))));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetries = 0 });
        PlatformException error = await Assert.ThrowsExactlyAsync<PlatformException>(() =>
            sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin).ListAuditEventsAsync(WindowRequest()));

        Assert.AreEqual(status, error.StatusCode);
        Assert.AreEqual(problemType, error.ProblemType);
        Assert.AreEqual(title, error.Title);
        Assert.AreEqual("trace-1", error.TraceId);
    }

    [TestMethod]
    public async Task InvalidatesRefusedTokenOn401AndRetriesOnce()
    {
        var seenAuth = new List<string?>();
        var creds = new RefreshingCredentials();
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            string? auth = request.Headers.Authorization?.ToString();
            seenAuth.Add(auth);
            return Task.FromResult(auth == "Bearer stale-token"
                ? TestHandler.Json("""{"type":"https://onenexus.dev/problems/chronicle/unauthenticated","status":401}""", HttpStatusCode.Unauthorized, "application/problem+json")
                : TestHandler.Json(PageJson(null)));
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetries = 1, MaxRetryDelay = TimeSpan.Zero });
        ListAuditEventsResponse page = await sdk.CreateChronicleClient(creds, WireTests.Origin).ListAuditEventsAsync(WindowRequest());

        Assert.IsEmpty(page.Items);
        CollectionAssert.AreEqual(ExpectedInvalidatedTokens, creds.Invalidated);
        CollectionAssert.AreEqual(ExpectedAuthHeaders, seenAuth);
    }

    [TestMethod]
    [DataRow("{}")]
    [DataRow("""{"items":null,"nextCursor":null}""")]
    public async Task RejectsMissingOrNullItemsAndPayload(string listJson)
    {
        using var listHttp = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(listJson))));
        using var listSdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = listHttp });
        ChronicleClient listClient = listSdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);
        await Assert.ThrowsExactlyAsync<InvalidDataException>(() => listClient.ListAuditEventsAsync(WindowRequest()));

        using var detailHttp = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(
            $$"""{"eventId":"{{EventId1}}","occurredAt":"2026-12-20T06:25:07Z","receivedAt":"2026-12-20T06:25:08Z","service":"CAS","region":"global","action":"SignIn","outcome":"success","schemaVersion":1,"delegatedActors":[],"payload":null}"""))));
        using var detailSdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = detailHttp });
        await Assert.ThrowsExactlyAsync<InvalidDataException>(() =>
            detailSdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin).GetAuditEventAsync(new GetAuditEventRequest { EventId = EventId1 }));
    }

    private sealed class RefreshingCredentials : IAccessTokenCredential
    {
        private string _current = "stale-token";

        public List<string> Invalidated { get; } = new List<string>();

        public ValueTask<AccessToken> GetTokenAsync(ClientContext context, CancellationToken cancellationToken) =>
            ValueTask.FromResult(new AccessToken(_current, DateTimeOffset.UtcNow.AddHours(1)));

        public void Invalidate(AccessToken token)
        {
            Invalidated.Add(token.Value);
            _current = "fresh-token";
        }
    }
}
