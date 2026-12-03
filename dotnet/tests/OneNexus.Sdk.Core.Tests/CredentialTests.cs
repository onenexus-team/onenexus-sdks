using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.IO;
using System.Net;
using System.Net.Http;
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
    private static readonly Uri Issuer = new Uri("https://issuer.example.test");
    private static readonly Uri Endpoint = new Uri(Issuer, "connect/token");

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
            using var http = new HttpClient(new TestHandler(async (_, ct) =>
            {
                if (Interlocked.Increment(ref attempts) == 1)
                {
                    started.TrySetResult();
                    await releaseFailure.Task.WaitAsync(ct);
                    throw new HttpRequestException("abandoned-refresh-failure");
                }
                return TestHandler.Json("""{"access_token":"recovered","expires_in":3600}""");
            }));
            using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });
            var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
            TokenGrantCredentials credential = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(Issuer)
            {
                ClientId = "application",
                TokenEndpoint = Endpoint,
            });
            var context = new ClientContext();

            await RunAbandonedRefreshAsync(credential, context, started, releaseFailure);
            GC.Collect();
            GC.WaitForPendingFinalizers();
            GC.Collect();

            Assert.IsEmpty(unobserved);
            AccessToken recovered = await credential.GetTokenAsync(context);
            Assert.AreEqual("recovered", recovered.Value);
            Assert.AreEqual(2, attempts);
        }
        finally
        {
            TaskScheduler.UnobservedTaskException -= OnUnobserved;
        }

        static async Task RunAbandonedRefreshAsync(
            TokenGrantCredentials credential,
            ClientContext context,
            TaskCompletionSource started,
            TaskCompletionSource releaseFailure)
        {
            using var cts = new CancellationTokenSource();
            Task<AccessToken> first = credential.GetTokenAsync(context, cts.Token).AsTask();
            await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
            cts.Cancel();
            await Assert.ThrowsAsync<OperationCanceledException>(() => first);
            releaseFailure.SetResult();
            // Let the abandoned refresh reach its fault handler before collecting.
            await Task.Delay(50);
        }
    }

    [TestMethod]
    [DataRow("""{"expires_in":3600}""")]
    [DataRow("""{"access_token":123,"expires_in":3600}""")]
    [DataRow("""{"access_token":"tok","expires_in":"3600"}""")]
    [DataRow("""{"access_token":"tok","token_type":"MAC","expires_in":3600}""")]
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
}
