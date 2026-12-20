using System;
using System.Collections.Generic;
using System.Linq;
using System.Net.Http;
using System.Text.Json.Nodes;
using System.Threading.Tasks;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Chronicle;
using OneNexus.Sdk.Chronicle.Models;
using OneNexus.Sdk.Core;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Chronicle.Tests;

[TestClass]
public sealed class ChronicleContractTests
{
    public static IEnumerable<object[]> Operations => WireTests.Operations("chronicle");

    [TestMethod]
    [DynamicData(nameof(Operations))]
    public async Task SendsContractRequest(string operation, string path, bool keyed, bool noContent) =>
        await WireTests.ExerciseAsync(
            sdk => sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin),
            operation,
            path,
            keyed,
            noContent,
            MinimalValidResponseJson(path));

    private static string MinimalValidResponseJson(string path)
    {
        JsonObject obj = JsonNode.Parse(WireTests.MinimalResponseJson("chronicle", path))!.AsObject();
        if (path == "/api/ListAuditEvents")
        {
            obj["items"] = new JsonArray();
        }
        else if (path == "/api/GetAuditEvent")
        {
            obj["payload"] = new JsonObject();
        }
        return obj.ToJsonString();
    }

    [TestMethod]
    public async Task ListAllAuditEventsFollowsEveryCursor()
    {
        var bodies = new List<JsonNode>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            Assert.AreEqual(new Uri(WireTests.Origin, "/api/ListAuditEvents"), request.RequestUri);
            bodies.Add(JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct))!);
            return TestHandler.Json(bodies.Count == 1 ? Page(items: 2, nextCursor: "next") : Page(items: 1, nextCursor: null));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        ChronicleClient client = sdk.CreateChronicleClient(WireTests.Token(), WireTests.Origin);
        var count = 0;
        await foreach (AuditEventSummaryResponse _ in client.ListAllAuditEventsAsync(new ListAuditEventsRequest
        {
            From = "2026-12-20T00:00:00Z",
            To = "2026-12-21T00:00:00Z",
        }))
        {
            count++;
        }

        Assert.AreEqual(3, count);
        Assert.HasCount(2, bodies);
        Assert.AreEqual(100, (int)bodies[0]["pageSize"]!);
        Assert.IsNull(bodies[0]["cursor"]);
        Assert.AreEqual("next", (string?)bodies[1]["cursor"]);
    }

    private static string Page(int items, string? nextCursor)
    {
        JsonObject page = JsonNode.Parse(WireTests.MinimalResponseJson("chronicle", "/api/ListAuditEvents"))!.AsObject();
        page["items"] = new JsonArray(Enumerable.Range(0, items).Select(_ => JsonNode.Parse(WireTests.MinimalPagedItemJson("chronicle", "/api/ListAuditEvents"))).ToArray());
        if (nextCursor is not null)
        {
            page["nextCursor"] = nextCursor;
        }
        return page.ToJsonString();
    }
}
