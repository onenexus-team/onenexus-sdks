using System;
using System.Collections.Generic;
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
            return TestHandler.Json($$"""
            {
              "items": [
                {
                  "eventId": "{{EventId1}}",
                  "occurredAt": "2026-12-20T06:25:07.172421Z",
                  "service": "CAS",
                  "region": "ric1",
                  "actorUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                  "action": "RemoveRoleAssignment",
                  "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
                  "outcome": "success",
                  "reasonCode": null
                },
                {
                  "eventId": "{{EventId2}}",
                  "occurredAt": "2026-12-20T06:25:06.100000Z",
                  "service": "CAS",
                  "region": "ric1",
                  "actorUri": null,
                  "action": "AssignRole",
                  "resourceUri": null,
                  "outcome": "denied",
                  "reasonCode": "permission_denied"
                }
              ],
              "nextCursor": "opaque-cursor-1"
            }
            """);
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
            ActorUri = "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
            ResourceUri = "onenexus:cas:global:tenant/t-1:role/AIOperator",
            Outcome = AuditEventOutcome.Success,
            RequestId = "req-123",
            PageSize = 25,
            Cursor = "prev-cursor",
        });

        Assert.AreEqual("Bearer list-tok", observedAuth);
        Assert.IsNotNull(observedBody);
        Assert.AreEqual("2026-12-19T00:00:00Z", (string?)observedBody["from"]);
        Assert.AreEqual("2026-12-20T23:59:59Z", (string?)observedBody["to"]);
        Assert.AreEqual("CAS", (string?)observedBody["service"]);
        Assert.AreEqual("RemoveRoleAssignment", (string?)observedBody["action"]);
        Assert.AreEqual("success", (string?)observedBody["outcome"]);
        Assert.AreEqual(25, (int?)observedBody["pageSize"]);
        Assert.AreEqual("prev-cursor", (string?)observedBody["cursor"]);

        Assert.AreEqual("opaque-cursor-1", page.NextCursor);
        Assert.HasCount(2, page.Items);
        Assert.AreEqual("2026-12-20T06:25:07.172421Z", page.Items[0].OccurredAt);
        Assert.AreEqual(AuditEventOutcome.Success, page.Items[0].Outcome);
        Assert.IsNull(page.Items[0].ReasonCode);
        Assert.IsNull(page.Items[1].ActorUri);
        Assert.IsNull(page.Items[1].ResourceUri);
        Assert.AreEqual(AuditEventOutcome.Denied, page.Items[1].Outcome);
        Assert.AreEqual("permission_denied", page.Items[1].ReasonCode);
    }

    [TestMethod]
    public async Task ListAllAuditEventsPreservesCallerRequestAndRejectsRepeatedCursor()
    {
        var bodies = new List<JsonNode>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            bodies.Add(JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct))!);
            return bodies.Count switch
            {
                1 => TestHandler.Json($$"""{"items":[{"eventId":"{{EventId1}}","occurredAt":"2026-12-20T06:25:07Z","service":"CAS","region":"global","action":"SignIn","outcome":"success"}],"nextCursor":"c-2"}"""),
                _ => TestHandler.Json($$"""{"items":[{"eventId":"{{EventId2}}","occurredAt":"2026-12-20T06:25:06Z","service":"CAS","region":"global","action":"SignIn","outcome":"success"}],"nextCursor":null}"""),
            };
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);
        var request = new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
            Service = "CAS",
            PageSize = 10,
            Cursor = "stale-cursor",
        };

        var ids = new List<string>();
        await foreach (AuditEventSummaryResponse item in client.ListAllAuditEventsAsync(request))
        {
            ids.Add(item.EventId);
        }

        CollectionAssert.AreEqual(ExpectedEventIds, ids);
        Assert.AreEqual("stale-cursor", request.Cursor);
        Assert.HasCount(2, bodies);
        Assert.IsNull(bodies[0]["cursor"]);
        Assert.AreEqual(10, (int?)bodies[0]["pageSize"]);
        Assert.AreEqual("c-2", (string?)bodies[1]["cursor"]);

        using var repeatHttp = new HttpClient(new TestHandler((_, _) =>
            Task.FromResult(TestHandler.Json($$"""{"items":[{"eventId":"{{EventId1}}","occurredAt":"2026-12-20T06:25:07Z","service":"CAS","region":"global","action":"SignIn","outcome":"success"}],"nextCursor":"stuck"}"""))));
        using var repeatSdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = repeatHttp });
        ChronicleClient repeatClient = repeatSdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);

        await Assert.ThrowsExactlyAsync<InvalidDataException>(async () =>
        {
            await foreach (AuditEventSummaryResponse _ in repeatClient.ListAllAuditEventsAsync(new ListAuditEventsRequest
            {
                From = "2026-12-20T00:00:00Z",
                To = "2026-12-21T00:00:00Z",
            }))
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
            return TestHandler.Json($$"""
            {
              "eventId": "{{EventId1}}",
              "occurredAt": "2026-12-20T06:25:07.172421Z",
              "receivedAt": "2026-12-20T07:03:11.004120Z",
              "service": "CAS",
              "region": "global",
              "actorUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
              "action": "RemoveRoleAssignment",
              "resourceUri": "onenexus:cas:global:tenant/t-1:role/AIOperator",
              "outcome": "success",
              "reasonCode": null,
              "schemaVersion": 1,
              "clientId": "console-web",
              "requestId": "0HNQUCSLS6KEB:00000001",
              "delegatedActors": ["onenexus:workload/tenant/t-1/agent-1"],
              "payload": {
                "roleName": "AIOperator",
                "removedCount": 1,
                "nested": { "active": true }
              }
            }
            """);
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token());

        AuditEventDetailResponse detail = await client.GetAuditEventAsync(new GetAuditEventRequest { EventId = EventId1 });

        Assert.AreEqual(new Uri(ChronicleClient.DefaultEndpoint, "/api/GetAuditEvent"), seenUri);
        Assert.IsNotNull(seenBody);
        using (var doc = JsonDocument.Parse(seenBody))
        {
            Assert.AreEqual(EventId1, doc.RootElement.GetProperty("eventId").GetString());
        }
        Assert.AreEqual(EventId1, detail.EventId);
        Assert.AreEqual("2026-12-20T07:03:11.004120Z", detail.ReceivedAt);
        Assert.AreEqual(1, detail.SchemaVersion);
        Assert.AreEqual("console-web", detail.ClientId);
        Assert.AreEqual("0HNQUCSLS6KEB:00000001", detail.RequestId);
        CollectionAssert.AreEqual(ExpectedDelegatedActors, detail.DelegatedActors);
        Assert.AreEqual("AIOperator", detail.Payload.AdditionalData["roleName"]);
        Assert.AreEqual(1m, Convert.ToDecimal(detail.Payload.AdditionalData["removedCount"], System.Globalization.CultureInfo.InvariantCulture));
        var nested = (UntypedObject)detail.Payload.AdditionalData["nested"];
        Assert.IsTrue(((UntypedBoolean)nested.GetValue()["active"]).GetValue());
    }

    [TestMethod]
    [DataRow(HttpStatusCode.BadRequest, "https://onenexus.dev/problems/chronicle/invalid-filter", "Both from and to must be valid UTC ISO-8601 timestamps.")]
    [DataRow(HttpStatusCode.Unauthorized, "https://onenexus.dev/problems/chronicle/unauthenticated", "Authentication is required.")]
    [DataRow(HttpStatusCode.Forbidden, "https://onenexus.dev/problems/chronicle/forbidden", "Caller is not authorized to read audit events.")]
    [DataRow(HttpStatusCode.NotFound, "https://onenexus.dev/problems/chronicle/not-found", "Audit event was not found.")]
    [DataRow(HttpStatusCode.ServiceUnavailable, "https://onenexus.dev/problems/chronicle/unavailable", "Chronicle is temporarily unavailable.")]
    public async Task MapsChronicleProblemDetailsToPlatformException(HttpStatusCode status, string problemType, string title)
    {
        using var http = new HttpClient(new TestHandler((_, _) =>
            Task.FromResult(TestHandler.Json($$"""
            {
              "type": "{{problemType}}",
              "title": "{{title}}",
              "status": {{(int)status}},
              "correlationId": "0HNQUCSLS6KEB:00000001",
              "traceId": "00-3840eb09390f7465e47b075b9c25f7b2-df0d7a2178ee4405-00"
            }
            """, status, "application/problem+json"))));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetries = 0 });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);

        PlatformException error = await Assert.ThrowsExactlyAsync<PlatformException>(() =>
            client.ListAuditEventsAsync(new ListAuditEventsRequest
            {
                From = "2026-12-20T00:00:00Z",
                To = "2026-12-21T00:00:00Z",
            }));

        Assert.AreEqual(status, error.StatusCode);
        Assert.AreEqual(problemType, error.ProblemType);
        Assert.AreEqual(title, error.Title);
        Assert.AreEqual("00-3840eb09390f7465e47b075b9c25f7b2-df0d7a2178ee4405-00", error.TraceId);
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
            if (auth == "Bearer stale-token")
            {
                return Task.FromResult(TestHandler.Json(
                    """{"type":"https://onenexus.dev/problems/chronicle/unauthenticated","title":"Expired","status":401}""",
                    HttpStatusCode.Unauthorized,
                    "application/problem+json"));
            }
            return Task.FromResult(TestHandler.Json("""{"items":[],"nextCursor":null}"""));
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetries = 1, MaxRetryDelay = TimeSpan.Zero });
        ChronicleClient client = sdk.CreateChronicleClient(creds, WireTests.Origin);

        ListAuditEventsResponse page = await client.ListAuditEventsAsync(new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
        });

        Assert.IsEmpty(page.Items);
        CollectionAssert.AreEqual(ExpectedInvalidatedTokens, creds.Invalidated);
        CollectionAssert.AreEqual(ExpectedAuthHeaders, seenAuth);
    }

    [TestMethod]
    [DataRow("{}")]
    [DataRow("""{"items":null,"nextCursor":null}""")]
    [DataRow("""{"items":"not-an-array","nextCursor":null}""")]
    public async Task ListAuditEventsRejectsMissingOrMalformedItems(string wireJson)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(wireJson))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);
        var request = new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
        };

        await Assert.ThrowsExactlyAsync<InvalidDataException>(() => client.ListAuditEventsAsync(request));
        await Assert.ThrowsExactlyAsync<InvalidDataException>(async () =>
        {
            await foreach (AuditEventSummaryResponse _ in client.ListAllAuditEventsAsync(request))
            {
            }
        });
    }

    [TestMethod]
    public async Task ListAllAuditEventsAllowsEmptyPageWithContinuationCursor()
    {
        var calls = 0;
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            calls++;
            return Task.FromResult(calls == 1
                ? TestHandler.Json("""{"items":[],"nextCursor":"c-2"}""")
                : TestHandler.Json($$"""{"items":[{"eventId":"{{EventId2}}","occurredAt":"2026-12-20T06:25:06Z","service":"CAS","region":"global","action":"SignIn","outcome":"success"}],"nextCursor":null}"""));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);

        var ids = new List<string>();
        await foreach (AuditEventSummaryResponse item in client.ListAllAuditEventsAsync(new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
        }))
        {
            ids.Add(item.EventId);
        }

        Assert.HasCount(1, ids);
        Assert.AreEqual(EventId2, ids[0]);
    }

    [TestMethod]
    [DataRow("""{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07Z","receivedAt":"2026-12-20T06:25:08Z","service":"CAS","region":"global","action":"SignIn","outcome":"success","schemaVersion":1,"delegatedActors":[]}""")]
    [DataRow("""{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07Z","receivedAt":"2026-12-20T06:25:08Z","service":"CAS","region":"global","action":"SignIn","outcome":"success","schemaVersion":1,"delegatedActors":[],"payload":null}""")]
    [DataRow("""{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07Z","receivedAt":"2026-12-20T06:25:08Z","service":"CAS","region":"global","action":"SignIn","outcome":"success","schemaVersion":1,"delegatedActors":[],"payload":[]}""")]
    [DataRow("""{"eventId":"01a29220-1a64-7018-bda1-956cff45d659","occurredAt":"2026-12-20T06:25:07Z","receivedAt":"2026-12-20T06:25:08Z","service":"CAS","region":"global","action":"SignIn","outcome":"success","schemaVersion":1,"delegatedActors":[],"payload":"unexpected"}""")]
    public async Task GetAuditEventRejectsMissingOrMalformedPayload(string wireJson)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(wireJson))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);

        await Assert.ThrowsExactlyAsync<InvalidDataException>(() =>
            client.GetAuditEventAsync(new GetAuditEventRequest { EventId = EventId1 }));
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
