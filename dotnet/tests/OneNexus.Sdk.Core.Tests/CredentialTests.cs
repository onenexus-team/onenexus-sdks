using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Runtime.CompilerServices;
using System.Security.Authentication;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using System.Web;
using Microsoft.IdentityModel.JsonWebTokens;
using Microsoft.IdentityModel.Tokens;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Core.Tests;

[TestClass]
public sealed class CredentialTests
{
    private static readonly string[] ExpectedRefreshTokens = ["initial", "rotated"];
    private static readonly string[] ExpectedSubjects = ["first", "second"];
    private static readonly string[] ExpectedScopes = ["read", "write"];
    private static readonly Uri Issuer = new Uri("https://issuer.example.test");
    private static readonly Uri Endpoint = new Uri(Issuer, "connect/token");
    private static readonly DateTimeOffset Start = DateTimeOffset.FromUnixTimeSeconds(1800000000);

    // Names the test step that calls a credential. A refresh runs in the execution context of the call that started it,
    // so FakeIssuer can record which step started each token exchange, even one nobody waits for.
    private static readonly AsyncLocal<string?> Step = new AsyncLocal<string?>();

    [TestMethod]
    public async Task FreshAndStaleExternalTokens()
    {
        var context = new ClientContext();
        var token = new AccessToken("external", context.UtcNow.AddMinutes(5));
        var credential = new TokenGrantCredentials(token);
        ValueTask<AccessToken> hit = credential.GetTokenAsync(context);
        Assert.IsTrue(hit.IsCompletedSuccessfully);
        Assert.AreSame(token, await hit);
        var stale = new TokenGrantCredentials(new AccessToken("expired", context.UtcNow));
        await Assert.ThrowsExactlyAsync<StaleCredentialsException>(() => stale.GetTokenAsync(context).AsTask());
    }

    [TestMethod]
    public async Task ConcurrentRefreshSharesDiscoveryAndRotatesTheGrant()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var complete = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var discoveryCount = 0;
        var grants = new List<string?>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            if (request.Method == HttpMethod.Get)
            {
                discoveryCount++;
                Assert.AreEqual("/.well-known/openid-configuration", request.RequestUri?.AbsolutePath);
                return TestHandler.Json("""{"issuer":"https://issuer.example.test","token_endpoint":"https://issuer.example.test/connect/token"}""");
            }
            Assert.AreEqual(Endpoint, request.RequestUri);
            NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
            Assert.AreEqual("refresh_token", form["grant_type"]);
            Assert.AreEqual("application", form["client_id"]);
            grants.Add(form["refresh_token"]);
            started.TrySetResult();
            await complete.Task.WaitAsync(ct);
            return TestHandler.Json("""{"access_token":"refreshed","refresh_token":"rotated","id_token":"identity","scope":"read write","expires_in":3600}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "initial" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer) { ClientId = "application" });
        var context = new ClientContext();
        Task<AccessToken> first = credential.GetTokenAsync(context).AsTask();
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Task<AccessToken> second = credential.GetTokenAsync(context).AsTask();
        using var cancellation = new CancellationTokenSource();
        Task<AccessToken> canceled = credential.GetTokenAsync(context, cancellation.Token).AsTask();
        cancellation.Cancel();
        await Assert.ThrowsAsync<OperationCanceledException>(() => canceled);
        complete.SetResult();
        Assert.AreSame(await first, await second);
        Assert.AreEqual("rotated", credential.Snapshot.RefreshToken);
        Assert.AreEqual("identity", credential.Snapshot.IdToken);
        Assert.HasCount(2, credential.Snapshot.Scopes);
        await credential.GetTokenAsync(new ClientContext(new TestClock(context.UtcNow.AddMinutes(60))));
        CollectionAssert.AreEqual(ExpectedRefreshTokens, grants);
        Assert.AreEqual(1, discoveryCount);
    }

    [TestMethod]
    public async Task AbandonedFailedRefreshDoesNotSurfaceUnobservedTaskExceptionAndRecovers()
    {
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseFailure = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var attempts = 0;
        var unobserved = new List<Exception>();
        void OnUnobserved(object? sender, UnobservedTaskExceptionEventArgs args)
        {
            if (args.Exception.InnerException is HttpRequestException { Message: "abandoned-refresh-failure" })
            {
                unobserved.Add(args.Exception);
                args.SetObserved();
            }
        }

        TaskScheduler.UnobservedTaskException += OnUnobserved;
        try
        {
            using var http = new HttpClient(new TestHandler(async (_, _) =>
            {
                if (Interlocked.Increment(ref attempts) == 1)
                {
                    started.TrySetResult();
                    await releaseFailure.Task.ConfigureAwait(false);
                    throw new HttpRequestException("abandoned-refresh-failure");
                }
                return TestHandler.Json("""{"access_token":"recovered","expires_in":3600}""");
            }));
            using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Timeout = Timeout.InfiniteTimeSpan });
            var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
            TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer)
            {
                ClientId = "application",
                TokenEndpoint = Endpoint,
            });
            var context = new ClientContext();

            // Run the abandoned refresh and recovery in non-inlined helpers so no local keeps the abandoned Task rooted.
            AccessToken recovered = await RunAbandonedRefreshAndRecoverAsync(credential, context, started, releaseFailure);
            Assert.AreEqual("recovered", recovered.Value);
            Assert.AreEqual(2, attempts);

            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();

            Assert.IsEmpty(unobserved);
        }
        finally
        {
            TaskScheduler.UnobservedTaskException -= OnUnobserved;
        }
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    private static async Task<AccessToken> RunAbandonedRefreshAndRecoverAsync(
        TokenGrantCredentials credential,
        ClientContext context,
        TaskCompletionSource started,
        TaskCompletionSource releaseFailure)
    {
        await AbandonFailedRefreshAsync(credential, context, started, releaseFailure);
        return await credential.GetTokenAsync(context);

        [MethodImpl(MethodImplOptions.NoInlining)]
        static async Task AbandonFailedRefreshAsync(
            TokenGrantCredentials credential,
            ClientContext context,
            TaskCompletionSource started,
            TaskCompletionSource releaseFailure)
        {
            using var cts = new CancellationTokenSource();
            Task<AccessToken> first = credential.GetTokenAsync(context, cts.Token).AsTask();
            await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
            Task<AccessToken> shared = credential.GetTokenAsync(context).AsTask();
            cts.Cancel();
            await Assert.ThrowsAsync<OperationCanceledException>(() => first);
            releaseFailure.SetResult();
            // Wait for the shared refresh task to complete without reading its Exception, then let this frame drop the reference.
            _ = await Task.WhenAny(shared).WaitAsync(TimeSpan.FromSeconds(5));
        }
    }

    [TestMethod]
    [DataRow("""{"expires_in":3600}""")]
    [DataRow("""{"access_token":123,"expires_in":3600}""")]
    [DataRow("""{"access_token":"tok","expires_in":"3600"}""")]
    [DataRow("""{"access_token":"tok","expires_in":null}""")]
    [DataRow("""{"access_token":"tok","token_type":"MAC","expires_in":3600}""")]
    [DataRow("""{"access_token":"tok","token_type":null,"expires_in":3600}""")]
    [DataRow("""{"ACCESS_TOKEN":"upper-only","expires_in":3600}""")]
    [DataRow("""null""")]
    public async Task RejectsMalformedOidcTokenPayloadWithJsonException(string payload)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(payload))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer)
        {
            ClientId = "application",
            TokenEndpoint = Endpoint,
        });
        await Assert.ThrowsExactlyAsync<JsonException>(() => credential.GetTokenAsync(sdk.Context).AsTask());
    }

    [TestMethod]
    public async Task TokenResponseIsCaseSensitiveAndExplicitNullsClearPriorGrantMetadata()
    {
        var clock = new TestClock(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var context = new ClientContext(clock);
        var calls = 0;
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(++calls switch
        {
            // Extension field ACCESS_TOKEN must not overwrite case-sensitive access_token; omitted fields carry forward.
            1 => """{"access_token":"real-token","ACCESS_TOKEN":"extension-value","expires_in":60}""",
            // Explicit nulls clear prior grant metadata instead of carrying it forward.
            _ => """{"access_token":"cleared-token","expires_in":60,"refresh_token":null,"id_token":null,"scope":null}""",
        }))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = context });
        var initial = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch))
        {
            RefreshToken = "prior-rt",
            IdToken = "prior-id",
            Scopes = ExpectedScopes,
        };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(initial, new OidcOptions(Issuer)
        {
            ClientId = "application",
            TokenEndpoint = Endpoint,
        });

        AccessToken first = await credential.GetTokenAsync(context);
        Assert.AreEqual("real-token", first.Value);
        Assert.AreEqual("prior-rt", credential.Snapshot.RefreshToken);
        Assert.AreEqual("prior-id", credential.Snapshot.IdToken);
        CollectionAssert.AreEqual(ExpectedScopes, (System.Collections.ICollection)credential.Snapshot.Scopes);

        clock.Now = clock.Now.AddMinutes(2);
        AccessToken second = await credential.GetTokenAsync(context);
        Assert.AreEqual("cleared-token", second.Value);
        Assert.IsNull(credential.Snapshot.RefreshToken);
        Assert.IsNull(credential.Snapshot.IdToken);
        Assert.IsEmpty(credential.Snapshot.Scopes);
    }

    [TestMethod]
    [DataRow("""{"token_endpoint":"https://issuer.example.test/connect/token"}""")]
    [DataRow("""{"issuer":"https://issuer.example.test"}""")]
    [DataRow("""{"issuer":"https://issuer.example.test","token_endpoint":"not-a-uri"}""")]
    public async Task RejectsMalformedDiscoveryMetadataWithJsonException(string metadata)
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(TestHandler.Json(metadata))));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer) { ClientId = "application" });
        await Assert.ThrowsExactlyAsync<JsonException>(() => credential.GetTokenAsync(sdk.Context).AsTask());
    }

    [TestMethod]
    public async Task NonJsonBadRequestOnTokenExchangeSurfacesHttpRequestException()
    {
        using var http = new HttpClient(new TestHandler((_, _) => Task.FromResult(
            new HttpResponseMessage(HttpStatusCode.BadRequest)
            {
                Content = new StringContent("<html>Bad Request</html>", Encoding.UTF8, "text/html"),
            })));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer)
        {
            ClientId = "application",
            TokenEndpoint = Endpoint,
        });

        HttpRequestException error = await Assert.ThrowsExactlyAsync<HttpRequestException>(() => credential.GetTokenAsync(sdk.Context).AsTask());
        Assert.AreEqual(HttpStatusCode.BadRequest, error.StatusCode);
    }

    [TestMethod]
    public async Task RejectsMismatchedDiscoveryIssuerBeforeExchange()
    {
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            Assert.AreEqual(HttpMethod.Get, request.Method);
            return Task.FromResult(TestHandler.Json("""{"issuer":"https://other.example.test","token_endpoint":"https://other.example.test/token"}"""));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "old" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer) { ClientId = "application" });
        await Assert.ThrowsExactlyAsync<AuthenticationException>(() => credential.GetTokenAsync(new ClientContext()).AsTask());
    }

    [TestMethod]
    public async Task WorkloadGrantRereadsTheProjectedTokenAndCanRecoverAfterRejection()
    {
        var path = Path.GetTempFileName();
        try
        {
            var subjects = new List<string?>();
            using var http = new HttpClient(new TestHandler(async (request, ct) =>
            {
                NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
                Assert.AreEqual("urn:onenexus:params:oauth:grant-type:workload-identity", form["grant_type"]);
                Assert.AreEqual("urn:ietf:params:oauth:token-type:jwt", form["subject_token_type"]);
                Assert.AreEqual("service", form["audience"]);
                subjects.Add(form["subject_token"]);
                return subjects.Count == 1
                    ? TestHandler.Json("""{"error":"invalid_grant"}""", HttpStatusCode.BadRequest)
                    : TestHandler.Json("""{"access_token":"service-token","token_type":"Bearer","expires_in":3600}""");
            }));
            using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
            WorkloadIdentityFileCredentials credential = sdk.CreateWorkloadIdentityCredentials(
                new OidcOptions(Issuer) { TokenEndpoint = Endpoint, Audience = "service" }, path);
            await File.WriteAllTextAsync(path, " first\n");
            await Assert.ThrowsExactlyAsync<AuthenticationException>(() => credential.GetTokenAsync(new ClientContext()).AsTask());
            await File.WriteAllTextAsync(path, "second\n");
            Assert.AreEqual("service-token", (await credential.GetTokenAsync(new ClientContext())).Value);
            CollectionAssert.AreEqual(ExpectedSubjects, subjects);
        }
        finally
        {
            File.Delete(path);
        }
    }

    [TestMethod]
    public async Task OidcOptionsResolvesIssuerFromSdkCatalogWhenOmitted()
    {
        var path = Path.GetTempFileName();
        try
        {
            await File.WriteAllTextAsync(path, "projected-jwt\n");
            var discoveryUri = (Uri?)null;
            using var http = new HttpClient(new TestHandler((request, _) =>
            {
                if (request.Method == HttpMethod.Get)
                {
                    discoveryUri = request.RequestUri;
                    return Task.FromResult(TestHandler.Json("""{"issuer":"https://auth.staging.example.test","token_endpoint":"https://auth.staging.example.test/connect/token"}"""));
                }
                return Task.FromResult(TestHandler.Json("""{"access_token":"catalog-token","expires_in":3600}"""));
            }));
            using var sdk = new OneNexusSdk(new OneNexusSdkOptions
            {
                HttpClient = http,
                Endpoints = ServiceCatalog.Create().With("cas", new Uri("https://auth.staging.example.test")),
            });
            WorkloadIdentityFileCredentials credential = sdk.CreateWorkloadIdentityCredentials(tokenPath: path);
            AccessToken token = await credential.GetTokenAsync(sdk.Context);
            Assert.AreEqual("catalog-token", token.Value);
            Assert.AreEqual(new Uri("https://auth.staging.example.test/.well-known/openid-configuration"), discoveryUri);
        }
        finally
        {
            File.Delete(path);
        }
    }

    private sealed class TestClock : TimeProvider
    {
        internal TestClock(DateTimeOffset now) => Now = now;
        internal DateTimeOffset Now { get; set; }
        public override DateTimeOffset GetUtcNow() => Now;
    }

    [TestMethod]
    public async Task ShortLivedGrantIsCachedUntilHalfItsLifetime()
    {
        var clock = new TestClock(DateTimeOffset.UnixEpoch);
        var context = new ClientContext(clock);
        var exchanges = 0;
        using var http = new HttpClient(new TestHandler((_, _) =>
        {
            exchanges++;
            return Task.FromResult(TestHandler.Json("""{"access_token":"short","expires_in":20}"""));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = context });
        var grant = new TokenGrant(new AccessToken("expired", clock.Now)) { RefreshToken = "initial" };
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer) { ClientId = "application", TokenEndpoint = Endpoint });
        AccessToken first = await credential.GetTokenAsync(context);
        clock.Now = clock.Now.AddSeconds(9);
        Assert.AreSame(first, await credential.GetTokenAsync(context));
        Assert.AreEqual(1, exchanges);
        clock.Now = clock.Now.AddSeconds(1);
        await credential.GetTokenAsync(context);
        Assert.AreEqual(2, exchanges);
    }

    [TestMethod]
    public async Task RejectedTokenExchangeCorrectsNextClientAssertion()
    {
        var serverTime = DateTimeOffset.FromUnixTimeSeconds(1800000000);
        var context = new ClientContext(new TestClock(serverTime.AddHours(-1)));
        var attempts = 0;
        using var rsa = RSA.Create(2048);
        var key = new RsaSecurityKey(rsa) { KeyId = "test-key" };
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
            var jwt = new JsonWebToken(form["client_assertion"]);
            if (++attempts == 1)
            {
                Assert.IsTrue(jwt.ValidTo < serverTime.UtcDateTime);
                HttpResponseMessage rejection = TestHandler.Json("""{"error":"invalid_client"}""", HttpStatusCode.BadRequest);
                rejection.Headers.Date = serverTime;
                return rejection;
            }
            Assert.AreEqual(serverTime.UtcDateTime, jwt.IssuedAt);
            HttpResponseMessage success = TestHandler.Json("""{"access_token":"corrected","expires_in":60}""");
            success.Headers.Date = serverTime.AddSeconds(2);
            return success;
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = context });
        PrivateKeyJwtCredentials credential = sdk.CreatePrivateKeyJwtCredentials(
            new OidcOptions(Issuer) { ClientId = "app", TokenEndpoint = Endpoint },
            new SigningCredentials(key, SecurityAlgorithms.RsaSha256));
        await Assert.ThrowsExactlyAsync<AuthenticationException>(() => credential.GetTokenAsync(context).AsTask());
        Assert.AreEqual(serverTime.AddSeconds(62), (await credential.GetTokenAsync(context)).ExpiresAt);
    }

    [TestMethod]
    public void RejectsUnsupportedSigningAlgorithm()
    {
        using var sdk = new OneNexusSdk();
        using var rsa = RSA.Create(2048);
        var key = new RsaSecurityKey(rsa) { KeyId = "test-key" };
        Assert.ThrowsExactly<ArgumentException>(() => sdk.CreatePrivateKeyJwtCredentials(new OidcOptions(Issuer) { ClientId = "app" },
            new SigningCredentials(key, SecurityAlgorithms.RsaSha512)));
    }

    [TestMethod]
    public async Task PrivateKeyAssertionIsSignedForTheIssuer()
    {
        using var rsa = RSA.Create(2048);
        var key = new RsaSecurityKey(rsa) { KeyId = "test-key" };
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
            Assert.AreEqual("client_credentials", form["grant_type"]);
            Assert.AreEqual("urn:ietf:params:oauth:client-assertion-type:jwt-bearer", form["client_assertion_type"]);
            Assert.AreEqual("api", form["scope"]);
            var handler = new JsonWebTokenHandler();
            TokenValidationResult valid = await handler.ValidateTokenAsync(form["client_assertion"], new TokenValidationParameters
            {
                ValidIssuer = "application",
                ValidAudience = Issuer.OriginalString,
                IssuerSigningKey = key,
                ValidTypes = ["client-authentication+jwt"],
                ValidAlgorithms = ["RS256"],
            });
            Assert.IsTrue(valid.IsValid);
            var assertion = (JsonWebToken)valid.SecurityToken;
            Assert.AreEqual("application", assertion.Subject);
            Assert.AreEqual(key.KeyId, assertion.Kid);
            Assert.IsFalse(string.IsNullOrWhiteSpace(assertion.Id));
            return TestHandler.Json("""{"access_token":"minted","expires_in":3600}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        PrivateKeyJwtCredentials credential = sdk.CreatePrivateKeyJwtCredentials(new OidcOptions(Issuer)
        {
            ClientId = "application", Scope = "api", TokenEndpoint = Endpoint,
        }, new SigningCredentials(key, SecurityAlgorithms.RsaSha256));
        Assert.AreEqual("minted", (await credential.GetTokenAsync(new ClientContext())).Value);
    }

    [TestMethod]
    public async Task RenewalWindowReturnsTheCurrentTokenWhileOneBackgroundRefreshRuns()
    {
        var clock = new ManualTimeProvider(Start);
        var renewalStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var releaseRenewal = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var issuer = new FakeIssuer(clock, async exchange =>
        {
            if (exchange == 2)
            {
                renewalStarted.SetResult();
                await releaseRenewal.Task;
            }
            return Issued($"token-{exchange}");
        });
        ClientContext context = issuer.Sdk.Context;
        Step.Value = "first";
        AccessToken first = await issuer.Credential.GetTokenAsync(context);

        // 4 minutes left on a 1-hour token: inside the renewal window, outside the 30-second leeway.
        clock.Advance(TimeSpan.FromMinutes(56));
        for (var caller = 1; caller <= 3; caller++)
        {
            Step.Value = $"renewal-{caller}";
            ValueTask<AccessToken> current = issuer.Credential.GetTokenAsync(context);
            Assert.IsTrue(current.IsCompletedSuccessfully);
            Assert.AreSame(first, await current);
        }
        await renewalStarted.Task.WaitAsync(TimeSpan.FromSeconds(5));

        // A caller whose leeway already excludes the current token waits for the renewal that is running.
        Step.Value = "strict";
        Task<AccessToken> strict = issuer.Credential.GetTokenAsync(new ClientContext(clock, TimeSpan.FromMinutes(5))).AsTask();
        Assert.IsFalse(strict.IsCompleted);
        releaseRenewal.SetResult();
        AccessToken renewed = await strict.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.AreEqual("token-2", renewed.Value);
        Assert.AreSame(renewed, await issuer.Credential.GetTokenAsync(context));
        Assert.AreEqual("first renewal-1", string.Join(' ', issuer.Steps));
    }

    [TestMethod]
    public async Task FailedRenewalKeepsTheCurrentTokenAndHoldsOffTheNextForTenSeconds()
    {
        var clock = new ManualTimeProvider(Start);
        var renewalStarted = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var failRenewal = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var issuer = new FakeIssuer(clock, async exchange =>
        {
            if (exchange == 2)
            {
                renewalStarted.SetResult();
                await failRenewal.Task;
                return new HttpResponseMessage(HttpStatusCode.ServiceUnavailable);
            }
            return Issued($"token-{exchange}");
        });
        ClientContext context = issuer.Sdk.Context;
        var strict = new ClientContext(clock, TimeSpan.FromMinutes(5));
        Step.Value = "first";
        AccessToken first = await issuer.Credential.GetTokenAsync(context);
        clock.Advance(TimeSpan.FromMinutes(56));

        Step.Value = "renewal";
        ValueTask<AccessToken> current = issuer.Credential.GetTokenAsync(context);
        Assert.IsTrue(current.IsCompletedSuccessfully);
        Assert.AreSame(first, await current);
        await renewalStarted.Task.WaitAsync(TimeSpan.FromSeconds(5));

        // Only a caller without a usable token waits for the renewal, so only it sees the failure.
        Step.Value = "strict";
        Task<AccessToken> waiting = issuer.Credential.GetTokenAsync(strict).AsTask();
        failRenewal.SetResult();
        await Assert.ThrowsExactlyAsync<HttpRequestException>(() => waiting.WaitAsync(TimeSpan.FromSeconds(5)));

        clock.Advance(TimeSpan.FromSeconds(9));
        Step.Value = "too-soon";
        Assert.AreSame(first, await issuer.Credential.GetTokenAsync(context));
        clock.Advance(TimeSpan.FromSeconds(1));
        Step.Value = "retry";
        Assert.AreSame(first, await issuer.Credential.GetTokenAsync(context));

        Step.Value = "strict";
        Assert.AreEqual("token-3", (await issuer.Credential.GetTokenAsync(strict).AsTask().WaitAsync(TimeSpan.FromSeconds(5))).Value);
        Assert.AreEqual("first renewal retry", string.Join(' ', issuer.Steps));
    }

    [TestMethod]
    public async Task InsideTheLeewayCallersWaitForTheRefreshAndGetItsError()
    {
        var clock = new ManualTimeProvider(Start);
        using var issuer = new FakeIssuer(clock, exchange => Task.FromResult(exchange == 1
            ? Issued("token-1")
            : new HttpResponseMessage(HttpStatusCode.ServiceUnavailable)));
        ClientContext context = issuer.Sdk.Context;
        await issuer.Credential.GetTokenAsync(context);

        clock.Advance(TimeSpan.FromMinutes(59.5));
        await Assert.ThrowsExactlyAsync<HttpRequestException>(() => issuer.Credential.GetTokenAsync(context).AsTask());
    }

    [TestMethod]
    [DataRow(60, 30, DisplayName = "60-second token: both windows shrink to 30 seconds")]
    [DataRow(3600, 300, DisplayName = "5-minute leeway")]
    public async Task WithoutARenewalWindowTheTokenIsRefreshedOnlyInsideTheLeeway(int lifetimeSeconds, int leewaySeconds)
    {
        var clock = new ManualTimeProvider(Start);
        using var issuer = new FakeIssuer(clock, exchange => Task.FromResult(Issued($"token-{exchange}", lifetimeSeconds)));
        var context = new ClientContext(clock, TimeSpan.FromSeconds(leewaySeconds));
        Step.Value = "first";
        await issuer.Credential.GetTokenAsync(context);

        var leeway = TimeSpan.FromSeconds(Math.Min(leewaySeconds, lifetimeSeconds / 2));
        clock.Advance(TimeSpan.FromSeconds(lifetimeSeconds - 1) - leeway);
        Step.Value = "early";
        Assert.AreEqual("token-1", (await issuer.Credential.GetTokenAsync(context)).Value);
        clock.Advance(TimeSpan.FromSeconds(1));
        Step.Value = "due";
        Assert.AreEqual("token-2", (await issuer.Credential.GetTokenAsync(context)).Value);
        Assert.AreEqual("first due", string.Join(' ', issuer.Steps));
    }

    [TestMethod]
    public async Task InvalidatingTheCachedTokenMakesTheNextCallWaitForANewOne()
    {
        var clock = new ManualTimeProvider(Start);
        using var issuer = new FakeIssuer(clock);
        ClientContext context = issuer.Sdk.Context;
        Step.Value = "first";
        AccessToken first = await issuer.Credential.GetTokenAsync(context);

        // A token younger than 10 seconds, or one that is not the cached token, is kept.
        clock.Advance(TimeSpan.FromSeconds(9));
        Step.Value = "invalidate";
        issuer.Credential.Invalidate(first);
        issuer.Credential.Invalidate(new AccessToken("other", first.ExpiresAt));
        Assert.AreSame(first, await issuer.Credential.GetTokenAsync(context));

        // From 10 seconds on, the same token value is dropped without starting a refresh; the next call waits for one.
        clock.Advance(TimeSpan.FromSeconds(1));
        issuer.Credential.Invalidate(new AccessToken(first.Value, first.ExpiresAt));
        Step.Value = "next";
        AccessToken second = await issuer.Credential.GetTokenAsync(context);
        Assert.AreEqual("token-2", second.Value);
        Assert.AreEqual("first next", string.Join(' ', issuer.Steps));
        Assert.ThrowsExactly<ArgumentNullException>(() => issuer.Credential.Invalidate(null!));
    }

    [TestMethod]
    public async Task InvalidatedGrantRefreshesWithTheRefreshTokenItKept()
    {
        var refreshTokens = new List<string?>();
        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
            refreshTokens.Add(form["refresh_token"]);
            return TestHandler.Json("""{"access_token":"refreshed","expires_in":3600}""");
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
        var seeded = new AccessToken("seeded", sdk.Context.UtcNow.AddHours(1));
        TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(
            new TokenGrant(seeded) { RefreshToken = "kept" },
            new OidcOptions(Issuer) { ClientId = "application", TokenEndpoint = Endpoint });

        // The grant given at construction counts as old enough to drop at once.
        credential.Invalidate(seeded);
        Assert.AreEqual("kept", credential.Snapshot.RefreshToken);
        Assert.AreEqual("refreshed", (await credential.GetTokenAsync(sdk.Context)).Value);
        Assert.AreEqual("kept", string.Join(' ', refreshTokens));
    }

    [TestMethod]
    public async Task CredentialThatCannotRefreshKeepsItsTokenInTheRenewalWindowAndWhenRefused()
    {
        var clock = new ManualTimeProvider(Start);
        using var http = new HttpClient(new TestHandler((_, _) => throw new AssertFailedException("Unexpected token request.")));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = new ClientContext(clock) });
        var token = new AccessToken("static", clock.GetUtcNow().AddMinutes(4));
        TokenGrantCredentials[] credentials =
        [
            new TokenGrantCredentials(token),
            sdk.CreateTokenGrantCredentials(new TokenGrant(token), new OidcOptions(Issuer) { ClientId = "application", TokenEndpoint = Endpoint }),
        ];
        foreach (TokenGrantCredentials credential in credentials)
        {
            ValueTask<AccessToken> current = credential.GetTokenAsync(sdk.Context);
            Assert.IsTrue(current.IsCompletedSuccessfully);
            Assert.AreSame(token, await current);
            credential.Invalidate(token);
            Assert.AreSame(token, await credential.GetTokenAsync(sdk.Context));
        }
    }

    private static HttpResponseMessage Issued(string token, int lifetimeSeconds = 3600) =>
        TestHandler.Json($$"""{"access_token":"{{token}}","expires_in":{{lifetimeSeconds}}}""");

    // A workload identity credential whose token endpoint issues "token-1", "token-2", ... for an hour unless respond answers otherwise.
    private sealed class FakeIssuer : IDisposable
    {
        private readonly HttpClient _http;
        private readonly List<string> _steps = [];

        internal FakeIssuer(ManualTimeProvider clock, Func<int, Task<HttpResponseMessage>>? respond = null)
        {
            _http = new HttpClient(new TestHandler((_, _) =>
            {
                int exchange;
                lock (_steps)
                {
                    _steps.Add(Step.Value ?? "unnamed");
                    exchange = _steps.Count;
                }
                return respond?.Invoke(exchange) ?? Task.FromResult(Issued($"token-{exchange}"));
            }));
            // No request timeout, so moving the fake clock never cancels an exchange the test is holding.
            Sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = _http, Context = new ClientContext(clock), Timeout = Timeout.InfiniteTimeSpan });
            Credential = Sdk.CreateWorkloadIdentityCredentials(new OidcOptions(Issuer) { TokenEndpoint = Endpoint }, _ => Task.FromResult("subject"));
        }

        internal OneNexusSdk Sdk { get; }

        internal WorkloadIdentityCredentials Credential { get; }

        // The step that started each exchange, in order.
        internal IReadOnlyList<string> Steps
        {
            get
            {
                lock (_steps)
                {
                    return [.. _steps];
                }
            }
        }

        public void Dispose()
        {
            Sdk.Dispose();
            _http.Dispose();
        }
    }
}
