using System;
using System.Buffers.Text;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Kiota.Abstractions.Serialization;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Cas;
using OneNexus.Sdk.Cas.Models;
using OneNexus.Sdk.Core;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Cas.Tests;

[TestClass]
public sealed class CasBehaviorTests
{
    private const string Region = "https://auth.eu-1.example.test";
    private static string Routed(string issuer) => "header." + Base64Url.EncodeToString(JsonSerializer.SerializeToUtf8Bytes(new { iss = issuer })) + ".signature";

    [TestMethod]
    public async Task RoutedRetriesPinOriginAndToken()
    {
        var hosts = new List<Uri?>();
        var token = Routed(Region);
        var credentials = new CountingCredentials(token);
        using var http = new HttpClient(new TestHandler((req, _) =>
        {
            hosts.Add(req.RequestUri);
            Assert.AreEqual(token, req.Headers.Authorization?.Parameter);
            return Task.FromResult(hosts.Count == 1 ? new HttpResponseMessage(HttpStatusCode.ServiceUnavailable) : TestHandler.Json("{}"));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetryDelay = TimeSpan.Zero });
        CasClient client = sdk.CreateCasClient(credentials, WireTests.Origin);
        await client.AssumeS3RoleAsync(new AssumeS3RoleRequest());
        Assert.HasCount(2, hosts);
        Assert.IsTrue(hosts.All(x => x == new Uri(Region + "/api/AssumeS3Role")));
        Assert.AreEqual(1, credentials.Calls);
    }

    [TestMethod]
    [DataRow("https://auth.eu-1.example.test.other.test")]
    [DataRow("https://auth.one.two.example.test")]
    [DataRow("http://auth.eu-1.example.test")]
    [DataRow("https://auth.eu-1.example.test:444")]
    [DataRow("https://auth.eu-1.example.test/path")]
    [DataRow("https://user@auth.eu-1.example.test")]
    public async Task RejectsUntrustedIssuer(string issuer)
    {
        using var http = new HttpClient(new TestHandler((_, _) => throw new AssertFailedException("Unexpected HTTP request.")));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(Routed(issuer)), WireTests.Origin);
        await Assert.ThrowsExactlyAsync<ArgumentException>(() => client.AssumeS3RoleAsync(new AssumeS3RoleRequest()));
    }

    [TestMethod]
    public async Task RoutedTokenHandlesLargePayloadAndMalformedFallbacks()
    {
        Uri? seen = null;
        using var http = new HttpClient(new TestHandler((req, _) =>
        {
            seen = req.RequestUri;
            return Task.FromResult(TestHandler.Json("{}"));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });

        // Exceeds CasRouting's 1024-byte stackalloc threshold to exercise ArrayPool fallback.
        var largePayload = JsonSerializer.SerializeToUtf8Bytes(new { pad = new string('x', 2048), iss = Region });
        var largeToken = "header." + Base64Url.EncodeToString(largePayload) + ".sig";
        await sdk.CreateCasClient(WireTests.Token(largeToken), WireTests.Origin).AssumeS3RoleAsync(new AssumeS3RoleRequest());
        Assert.AreEqual(new Uri(Region + "/api/AssumeS3Role"), seen);

        // A nested "iss" property must not be treated as the top-level issuer claim.
        var nestedPayload = JsonSerializer.SerializeToUtf8Bytes(new { nested = new { iss = Region } });
        var nestedToken = "header." + Base64Url.EncodeToString(nestedPayload) + ".sig";
        await Assert.ThrowsExactlyAsync<ArgumentException>(() =>
            sdk.CreateCasClient(WireTests.Token(nestedToken), WireTests.Origin).AssumeS3RoleAsync(new AssumeS3RoleRequest()));

        // Opaque tokens (including two dots with invalid Base64Url), non-object JSON, and malformed JSON fall back to global origin.
        var fallbacks = new[]
        {
            "opaque.~.value",
            "a.b.c",
            "a.b.c.d",
            "header." + Base64Url.EncodeToString(Encoding.UTF8.GetBytes("[1,2]")) + ".sig",
            "header." + Base64Url.EncodeToString(Encoding.UTF8.GetBytes("""{"iss":"https://auth.eu-1.example.test",bad""")) + ".sig",
        };
        foreach (var token in fallbacks)
        {
            seen = null;
            await sdk.CreateCasClient(WireTests.Token(token), WireTests.Origin).AssumeS3RoleAsync(new AssumeS3RoleRequest());
            Assert.AreEqual(new Uri(WireTests.Origin, "/api/AssumeS3Role"), seen);
        }
    }

    [TestMethod]
    public async Task RetriesReplayRequestBodyAndHeadersCleanly()
    {
        var bodies = new List<string>();
        var keys = new List<string?>();
        using var http = new HttpClient(new TestHandler(async (req, ct) =>
        {
            bodies.Add(await req.Content!.ReadAsStringAsync(ct));
            keys.Add(req.Headers.TryGetValues("X-Nx1-Idempotency-Key", out IEnumerable<string>? values) ? values.Single() : null);
            return bodies.Count == 1
                ? new HttpResponseMessage(HttpStatusCode.ServiceUnavailable)
                : TestHandler.Json("""{"kind":"TenantManaged","disposition":"Published"}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetryDelay = TimeSpan.Zero });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        await client.PublishPolicyAsync(new PublishPolicyRequest { Name = "retry-policy" }, "idem-key-0123456789");

        Assert.HasCount(2, bodies);
        Assert.AreEqual(bodies[0], bodies[1]);
        StringAssert.Contains(bodies[0], "retry-policy");
        Assert.AreEqual("idem-key-0123456789", keys[0]);
        Assert.AreEqual("idem-key-0123456789", keys[1]);
    }

    [TestMethod]
    public async Task ListAllPolicyAttachmentsKeepsCopiedUntypedArraysAlive()
    {
        var sentBodies = new List<JsonNode>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            sentBodies.Add(JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct))!);
            return TestHandler.Json("""{"items":[]}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        var request = new ListPolicyAttachmentsRequest
        {
            Policy = new AuthorizationPolicyReference
            {
                Kind = AuthorizationPolicyKind.TenantManaged,
                Name = "example",
                AdditionalData = new Dictionary<string, object>
                {
                    ["tags"] = new UntypedArray([new UntypedString("alpha"), new UntypedString("beta")]),
                },
            },
        };

        await foreach (AuthorizationPolicyAttachment _ in client.ListAllPolicyAttachmentsAsync(request))
        {
        }

        Assert.HasCount(1, sentBodies);
        JsonArray? tags = sentBodies[0]["policy"]?["tags"]?.AsArray();
        Assert.IsNotNull(tags);
        Assert.HasCount(2, tags);
        Assert.AreEqual("alpha", (string?)tags[0]);
        Assert.AreEqual("beta", (string?)tags[1]);
    }

    [TestMethod]
    public async Task RoutedUnauthorizedStopsAfterOneAttempt()
    {
        var attempts = 0;
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            attempts++;
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Unauthorized));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(Routed(Region)), WireTests.Origin);
        await Assert.ThrowsExactlyAsync<HttpRequestException>(() => client.AssumeS3RoleAsync(new AssumeS3RoleRequest()));
        Assert.AreEqual(1, attempts);
    }

    [TestMethod]
    public async Task OrdinaryUnauthorizedRechecksCredentialsWithObservedServerTime()
    {
        DateTimeOffset serverTime = DateTimeOffset.UtcNow.AddMinutes(5);
        var attempts = 0;
        var credentials = new CountingCredentials("old", "fresh");
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            attempts++;
            Assert.AreEqual(attempts == 1 ? "old" : "fresh", request.Headers.Authorization?.Parameter);
            HttpResponseMessage response = attempts == 1 ? new HttpResponseMessage(HttpStatusCode.Unauthorized) : TestHandler.Json("{}");
            response.Headers.Date = serverTime;
            return Task.FromResult(response);
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetryDelay = TimeSpan.Zero });
        CasClient client = sdk.CreateCasClient(credentials, WireTests.Origin);
        await client.ListUsersAsync();
        Assert.AreEqual(2, credentials.Calls);
        Assert.IsTrue((credentials.ObservedTime - serverTime).Duration() < TimeSpan.FromSeconds(2));
    }

    [TestMethod]
    public async Task MultipleClientsCreatedFromOneSdkShareClockSkewAndHttpTransport()
    {
        DateTimeOffset serverTime = DateTimeOffset.UtcNow.AddMinutes(10);
        var requests = 0;
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            requests++;
            HttpResponseMessage response = TestHandler.Json("{}");
            if (requests == 1)
            {
                response.Headers.Date = serverTime;
            }
            return Task.FromResult(response);
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient first = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        var secondCredentials = new CountingCredentials("second");
        CasClient second = sdk.CreateCasClient(secondCredentials, WireTests.Origin);

        await first.ListUsersAsync();
        await second.ListRolesAsync();

        Assert.AreEqual(2, requests);
        Assert.IsTrue((secondCredentials.ObservedTime - serverTime).Duration() < TimeSpan.FromSeconds(2));
    }

    [TestMethod]
    public async Task ClassifiesProblemTypeAndPreservesFieldErrors()
    {
        const string problem = """{"type":"https://onenexus.cloud/errors/failed-precondition","detail":"stale","errors":{"name":["required"]}}""";
        using var http = new HttpClient(new TestHandler((_, _) =>
            Task.FromResult(TestHandler.Json(problem, HttpStatusCode.Conflict, "application/problem+json"))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        PlatformException error = await Assert.ThrowsExactlyAsync<PlatformException>(() => client.ListUsersAsync());
        Assert.AreEqual("failed_precondition", error.Code);
        Assert.AreEqual(HttpStatusCode.Conflict, error.StatusCode);
        Assert.AreEqual("stale", error.Detail);
        Assert.AreEqual("required", error.FieldErrors["name"].Single());
    }

    [TestMethod]
    [DataRow("""{"title":"Conflict","requestId":"body-request","traceId":"body-trace"}""", "body-request", "body-trace")]
    [DataRow("""{"title":"Conflict","trace_id":"body-trace"}""", "header-request", "body-trace")]
    [DataRow("""{"title":"Conflict","errors":"not a field map"}""", "header-request", "header-trace")]
    public async Task ReadsProblemIdsFromBodyThenHeaders(string problem, string requestId, string traceId)
    {
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            HttpResponseMessage response = TestHandler.Json(problem, HttpStatusCode.Conflict, "application/problem+json");
            response.Headers.Add("X-Request-ID", "header-request");
            response.Headers.Add("X-Trace-Id", "header-trace");
            return Task.FromResult(response);
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        PlatformException error = await Assert.ThrowsExactlyAsync<PlatformException>(() => client.ListUsersAsync());
        Assert.AreEqual("Conflict", error.Title);
        Assert.AreEqual(requestId, error.RequestId);
        Assert.AreEqual(traceId, error.TraceId);
        Assert.IsEmpty(error.FieldErrors);
    }

    [TestMethod]
    public async Task ListAllUsersPagesACopyOfTheRequest()
    {
        var bodies = new List<JsonNode>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            bodies.Add(JsonNode.Parse(await request.Content!.ReadAsStringAsync(ct))!);
            // An empty page can still carry a cursor to the next one.
            return TestHandler.Json(bodies.Count % 2 == 1 ? """{"items":[],"after":"next"}""" : """{"items":[{"displayName":"An","kind":"Member","status":"Active"}]}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        var request = new ListUsersRequest { Query = "an", Limit = 5, After = "stale", Before = "earlier" };
        IAsyncEnumerable<TenantUserSummary> users = client.ListAllUsersAsync(request);
        for (var run = 0; run < 2; run++)
        {
            var names = new List<string?>();
            await foreach (TenantUserSummary user in users)
            {
                names.Add(user.DisplayName);
            }
            Assert.AreEqual("An", names.Single());
        }

        Assert.HasCount(4, bodies);
        foreach (JsonNode body in bodies)
        {
            Assert.AreEqual("an", (string?)body["query"]);
            Assert.AreEqual(200, (int)body["limit"]!);
            Assert.IsNull(body["before"]);
        }
        Assert.IsNull(bodies[0]["after"]);
        Assert.AreEqual("next", (string?)bodies[1]["after"]);
        Assert.IsNull(bodies[2]["after"]);
        Assert.AreEqual(("an", 5, "stale", "earlier"), (request.Query, request.Limit, request.After, request.Before));
    }

    [TestMethod]
    public async Task ListAllUsersRejectsARepeatedCursor()
    {
        var calls = 0;
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            calls++;
            return Task.FromResult(TestHandler.Json("""{"items":[{"kind":"Member","status":"Active"}],"after":"same"}"""));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        await Assert.ThrowsExactlyAsync<InvalidDataException>(async () =>
        {
            await foreach (TenantUserSummary _ in client.ListAllUsersAsync())
            {
            }
        });
        Assert.AreEqual(2, calls);
    }

    [TestMethod]
    public async Task NestedPolicySurvivesReadAndWrite()
    {
        const string document = """{"statements":[{"nested":{"values":[0,true,null]}}]}""";
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            if (request.RequestUri?.AbsolutePath == "/api/GetPolicy")
            {
                return TestHandler.Json("{\"policy\":{\"kind\":\"TenantManaged\",\"status\":\"Published\",\"document\":" + document + "}}");
            }
            var body = await request.Content!.ReadAsStringAsync(ct);
            Assert.IsTrue(JsonNode.DeepEquals(JsonNode.Parse(document), JsonNode.Parse(body)?["document"]));
            return TestHandler.Json("""{"kind":"TenantManaged","disposition":"Published"}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        GetPolicyResponse read = await client.GetPolicyAsync(new GetPolicyRequest { Name = "example" });
        await client.PublishPolicyAsync(new PublishPolicyRequest { Name = "example", Document = read.Policy.Document });
    }

    [TestMethod]
    public async Task RequiredModelPropertiesDeserializeAsNonNullable()
    {
        Guid userId = Guid.Parse("0193fabc-1234-7def-abcd-1234567890ab");
        Guid tenantId = Guid.Parse("0193fabc-1234-7def-abcd-1234567890ac");
        string payload = $$"""
            {
              "user": {
                "userId": "{{userId}}",
                "userUri": "onenexus:user/{{userId}}",
                "tenantId": "{{tenantId}}",
                "email": "a@b.c",
                "displayName": "A B",
                "emailConfirmed": true,
                "createdAt": "2026-05-13T10:00:00Z"
              }
            }
            """;
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(payload))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);

        CreateUserResponse response = await client.CreateUserAsync(new CreateUserRequest { Email = "a@b.c", DisplayName = "A B" });

        // Compile-time check: required properties are non-nullable (no .Value or null-forgiving operator).
        User user = response.User;
        Guid parsedUserId = user.UserId;
        Guid parsedTenantId = user.TenantId;
        string email = user.Email;
        bool confirmed = user.EmailConfirmed;
        DateTimeOffset createdAt = user.CreatedAt;

        Assert.AreEqual(userId, parsedUserId);
        Assert.AreEqual(tenantId, parsedTenantId);
        Assert.AreEqual("a@b.c", email);
        Assert.IsTrue(confirmed);
        Assert.AreEqual(new DateTimeOffset(2026, 5, 13, 10, 0, 0, TimeSpan.Zero), createdAt);
    }

    [TestMethod]
    public async Task RejectsMissingRequiredResponseAndHonorsCancellation()
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(new HttpResponseMessage(HttpStatusCode.NoContent))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        CasClient client = sdk.CreateCasClient(WireTests.Token(), WireTests.Origin);
        await Assert.ThrowsExactlyAsync<InvalidDataException>(() => client.ListUsersAsync());
        await Assert.ThrowsAsync<OperationCanceledException>(() => client.ListUsersAsync(cancellationToken: new CancellationToken(true)));
    }

    private sealed class CountingCredentials : IAccessTokenCredential
    {
        private readonly string[] _tokens;

        internal CountingCredentials(params string[] tokens) => _tokens = tokens;
        internal int Calls { get; private set; }
        internal DateTimeOffset ObservedTime { get; private set; }

        public ValueTask<AccessToken> GetTokenAsync(ClientContext context, CancellationToken cancellationToken = default)
        {
            Calls++;
            ObservedTime = context.UtcNow;
            return ValueTask.FromResult(new AccessToken(_tokens[Calls - 1], ObservedTime.AddHours(1)));
        }
    }
}
