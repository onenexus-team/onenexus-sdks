using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web;
using Microsoft.Kiota.Abstractions;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Core.Tests;

[TestClass]
public sealed class OneNexusSdkTests
{
    private static readonly string[] ExpectedRotatedTokens = ["svid-1", "svid-2"];

    [TestMethod]
    public void CreateDefaultHttpHandlerReturnsIndependentHandlersWithSdkDefaults()
    {
        using SocketsHttpHandler first = OneNexusSdkOptions.CreateDefaultHttpHandler();
        using SocketsHttpHandler second = OneNexusSdkOptions.CreateDefaultHttpHandler();

        Assert.AreNotSame(first, second);
        Assert.IsFalse(first.AllowAutoRedirect);
        Assert.IsFalse(first.UseCookies);
        Assert.AreEqual(DecompressionMethods.All, first.AutomaticDecompression);
        Assert.AreEqual(TimeSpan.FromSeconds(10), first.ConnectTimeout);
        Assert.AreEqual(TimeSpan.FromMinutes(5), first.PooledConnectionLifetime);
    }

    [TestMethod]
    public void ConfigureHttpHandlerAppliesSdkDefaults()
    {
        using var handler = new SocketsHttpHandler
        {
            AllowAutoRedirect = true,
            UseCookies = true,
            AutomaticDecompression = DecompressionMethods.None,
            ConnectTimeout = TimeSpan.FromSeconds(60),
            PooledConnectionLifetime = TimeSpan.FromMinutes(30),
        };

        OneNexusSdkOptions.ConfigureHttpHandler(handler);

        Assert.IsFalse(handler.AllowAutoRedirect);
        Assert.IsFalse(handler.UseCookies);
        Assert.AreEqual(DecompressionMethods.All, handler.AutomaticDecompression);
        Assert.AreEqual(TimeSpan.FromSeconds(10), handler.ConnectTimeout);
        Assert.AreEqual(TimeSpan.FromMinutes(5), handler.PooledConnectionLifetime);
    }

    [TestMethod]
    public void ServiceCatalogIsImmutableCaseInsensitiveAndValidatesEndpoints()
    {
        var stagingCas = new Uri("https://auth.staging.onenexus.cloud");
        var customMlops = new Uri("https://ai-api.ric1.staging.onenexus.cloud");

        ServiceCatalog initial = ServiceCatalog.Create().With("cas", stagingCas);
        ServiceCatalog extended = initial.With("mlops", customMlops);

        Assert.IsFalse(initial.TryGetEndpoint("mlops", out _));
        Assert.IsTrue(extended.TryGetEndpoint("CAS", out Uri? resolvedCas));
        Assert.AreEqual(stagingCas, resolvedCas);
        Assert.IsTrue(extended.TryGetEndpoint("MLOps", out Uri? resolvedMlops));
        Assert.AreEqual(customMlops, resolvedMlops);

        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With(" ", stagingCas));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("cas", new Uri("http://auth.example.test")));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("cas", new Uri("https://auth.example.test/?q=1")));
    }

    [TestMethod]
    public void RelativeUrisThrowArgumentExceptionConsistently()
    {
        var relative = new Uri("/relative/path", UriKind.Relative);

        Assert.ThrowsExactly<ArgumentException>(() => new OidcOptions(relative));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("svc", relative));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("svc", relative, allowInsecureHttp: true));

        using var sdk = new OneNexusSdk();
        Assert.ThrowsExactly<ArgumentException>(() => sdk.ResolveEndpoint("svc", overrideEndpoint: relative));
        Assert.ThrowsExactly<ArgumentException>(() => sdk.CreateRequestAdapter(relative));
        Assert.ThrowsExactly<ArgumentException>(() => sdk.CreateRequestAdapter(relative, allowInsecureHttp: true));
    }

    [TestMethod]
    public void ServiceCatalogAndResolveEndpointSupportExplicitInsecureHttpOptIn()
    {
        var internalHttp = new Uri("http://utility-service.platform.svc.cluster.local:8080");

        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", internalHttp));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", internalHttp, allowInsecureHttp: false));

        ServiceCatalog catalog = ServiceCatalog.Create().With("utility", internalHttp, allowInsecureHttp: true);
        Assert.IsTrue(catalog.TryGetEndpoint("utility", out Uri? configured));
        Assert.AreEqual(internalHttp, configured);

        // Even with allowInsecureHttp: true, non-HTTP schemes, userinfo, queries, and fragments remain rejected.
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", new Uri("ftp://utility.internal"), allowInsecureHttp: true));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", new Uri("http://user:pass@utility.internal"), allowInsecureHttp: true));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", new Uri("http://utility.internal?q=1"), allowInsecureHttp: true));
        Assert.ThrowsExactly<ArgumentException>(() => ServiceCatalog.Create().With("utility", new Uri("http://utility.internal#frag"), allowInsecureHttp: true));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { Endpoints = catalog });
        Assert.AreEqual(internalHttp, sdk.ResolveEndpoint("utility"));
        Assert.ThrowsExactly<ArgumentException>(() => sdk.ResolveEndpoint("other", overrideEndpoint: internalHttp));
        Assert.AreEqual(internalHttp, sdk.ResolveEndpoint("other", overrideEndpoint: internalHttp, allowInsecureHttp: true));
        Assert.AreEqual(internalHttp, sdk.ResolveEndpoint("other", defaultEndpoint: internalHttp, allowInsecureHttp: true));
    }

    [TestMethod]
    public void ServiceCatalogInsecureHttpOptInFlowsToAdapterWithoutLeakingIntoOidcIssuer()
    {
        var billingHttp = new Uri("http://billing.platform.svc.cluster.local:8080");
        var casHttp = new Uri("http://cas.platform.svc.cluster.local:8080");

        ServiceCatalog catalog = ServiceCatalog.Create()
            .With("billing", billingHttp, allowInsecureHttp: true)
            .With("cas", casHttp, allowInsecureHttp: true);

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { Endpoints = catalog });

        // Catalog HTTP opt-in carries into CreateRequestAdapter for that service origin.
        IRequestAdapter adapter = sdk.CreateRequestAdapter(sdk.ResolveEndpoint("billing"));
        Assert.AreEqual("http://billing.platform.svc.cluster.local:8080", adapter.BaseUrl);

        // Overwriting the entry with HTTPS revokes the insecure opt-in for the prior HTTP origin.
        ServiceCatalog hardened = catalog.With("billing", new Uri("https://billing.onenexus.cloud"));
        using var hardenedSdk = new OneNexusSdk(new OneNexusSdkOptions { Endpoints = hardened });
        Assert.ThrowsExactly<ArgumentException>(() => hardenedSdk.CreateRequestAdapter(billingHttp));

        // OIDC discovery NEVER inherits a plain-HTTP catalog entry for "cas", and OidcOptions rejects query strings.
        Assert.ThrowsExactly<ArgumentException>(() => sdk.CreateWorkloadIdentityCredentials(options: null));
        Assert.ThrowsExactly<ArgumentException>(() => new OidcOptions(new Uri("https://issuer.example.test/?q=1")));
    }

    [TestMethod]
    public void ResolveEndpointFollowsExplicitCatalogFallbackAndDefaultOrder()
    {
        var catalogCas = new Uri("https://auth.staging.onenexus.cloud");
        var catalogSupport = new Uri("https://support.staging.onenexus.cloud");
        var explicitUri = new Uri("https://auth.override.onenexus.cloud");
        var defaultUri = new Uri("https://auth.onenexus.cloud");

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            Endpoints = ServiceCatalog.Create().With("cas", catalogCas),
        });

        Assert.AreEqual(explicitUri, sdk.ResolveEndpoint("cas", overrideEndpoint: explicitUri, defaultEndpoint: defaultUri));
        Assert.AreEqual(catalogCas, sdk.ResolveEndpoint("cas", defaultEndpoint: defaultUri));
        Assert.AreEqual(catalogCas, sdk.ResolveEndpoint("cas-support", defaultEndpoint: defaultUri, fallbackServiceName: "cas"));
        Assert.AreEqual(defaultUri, sdk.ResolveEndpoint("unknown", defaultEndpoint: defaultUri));
        Assert.ThrowsExactly<InvalidOperationException>(() => sdk.ResolveEndpoint("unknown"));

        using var split = new OneNexusSdk(new OneNexusSdkOptions
        {
            Endpoints = ServiceCatalog.Create().With("cas", catalogCas).With("cas-support", catalogSupport),
        });
        Assert.AreEqual(catalogSupport, split.ResolveEndpoint("cas-support", defaultEndpoint: defaultUri, fallbackServiceName: "cas"));
    }

    [TestMethod]
    public async Task PublicSendAsyncAndCreateRequestAdapterShareSdkTransport()
    {
        string? observedAuth = null;
        Uri? observedUri = null;
        var requests = 0;

        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            requests++;
            observedUri = request.RequestUri;
            observedAuth = request.Headers.Authorization?.ToString();
            return Task.FromResult(TestHandler.Json("""{"ok":true}"""));
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http });

        await Assert.ThrowsExactlyAsync<ArgumentNullException>(() => sdk.SendAsync(null!));
        await Assert.ThrowsExactlyAsync<ArgumentNullException>(() => sdk.SendAsync(null!, HttpCompletionOption.ResponseHeadersRead));

        using (var rawRequest = new HttpRequestMessage(HttpMethod.Get, new Uri("http://utility-service.platform.svc.cluster.local/healthz")))
        using (HttpResponseMessage rawResponse = await sdk.SendAsync(rawRequest, HttpCompletionOption.ResponseHeadersRead))
        {
            Assert.AreEqual(HttpStatusCode.OK, rawResponse.StatusCode);
            Assert.AreEqual(new Uri("http://utility-service.platform.svc.cluster.local/healthz"), observedUri);
        }

        var internalBase = new Uri("http://utility-service.platform.svc.cluster.local");
        Assert.ThrowsExactly<ArgumentException>(() => sdk.CreateRequestAdapter(internalBase));

        // Null credentials send anonymous requests without failing.
        IRequestAdapter anonymousAdapter = sdk.CreateRequestAdapter(internalBase, credentials: null, allowInsecureHttp: true);
        await anonymousAdapter.SendNoContentAsync(new RequestInformation
        {
            HttpMethod = Method.GET,
            UrlTemplate = "{+baseurl}/v1/public",
        });
        Assert.IsNull(observedAuth);

        TokenGrantCredentials credentials = sdk.CreateTokenGrantCredentials(
            new AccessToken("internal-token", DateTimeOffset.UtcNow.AddMinutes(5)));
        IRequestAdapter adapter = sdk.CreateRequestAdapter(internalBase, credentials, allowInsecureHttp: true);
        Assert.AreEqual("http://utility-service.platform.svc.cluster.local", adapter.BaseUrl);

        var requestInfo = new RequestInformation
        {
            HttpMethod = Method.GET,
            UrlTemplate = "{+baseurl}/v1/ping",
        };
        await adapter.SendNoContentAsync(requestInfo);

        Assert.AreEqual(3, requests);
        Assert.AreEqual(new Uri("http://utility-service.platform.svc.cluster.local/v1/ping"), observedUri);
        Assert.AreEqual("Bearer internal-token", observedAuth);
    }

    [TestMethod]
    public async Task CreateRequestAdapterProtectsCredentialsAndNonIdempotentMutations()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var attempts = 0;

        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            attempts++;
            if (attempts == 1)
            {
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.ServiceUnavailable)
                {
                    Content = new StringContent("""{"title":"Unavailable","status":503,"detail":"try later"}""", Encoding.UTF8, "application/problem+json"),
                });
            }
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.NoContent));
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Context = new ClientContext(clock),
            MaxRetries = 2,
            MaxRetryDelay = TimeSpan.Zero,
        });

        TokenGrantCredentials credentials = sdk.CreateTokenGrantCredentials(
            new AccessToken("secret-token", clock.GetUtcNow().AddMinutes(5)));
        IRequestAdapter adapter = sdk.CreateRequestAdapter(new Uri("https://service.example.test"), credentials);

        // Non-idempotent POST without X-Nx1-Idempotency-Key must NOT be retried on 503.
        await Assert.ThrowsExactlyAsync<PlatformException>(() => adapter.SendNoContentAsync(new RequestInformation
        {
            HttpMethod = Method.POST,
            UrlTemplate = "{+baseurl}/v1/jobs",
        }));
        Assert.AreEqual(1, attempts);

        // POST with X-Nx1-Idempotency-Key IS retry-safe and succeeds on the second attempt.
        attempts = 0;
        var idempotentPost = new RequestInformation
        {
            HttpMethod = Method.POST,
            UrlTemplate = "{+baseurl}/v1/jobs",
        };
        idempotentPost.Headers.Add("X-Nx1-Idempotency-Key", "job-create-1234567890");
        await adapter.SendNoContentAsync(idempotentPost);
        Assert.AreEqual(2, attempts);

        // GET IS retry-safe and succeeds on the second attempt.
        attempts = 0;
        await adapter.SendNoContentAsync(new RequestInformation
        {
            HttpMethod = Method.GET,
            UrlTemplate = "{+baseurl}/v1/jobs",
        });
        Assert.AreEqual(2, attempts);

        // Refuses to send bearer credentials to a different origin.
        attempts = 0;
        var crossOrigin = new RequestInformation
        {
            HttpMethod = Method.GET,
            URI = new Uri("https://evil.example.test/steal"),
        };
        await Assert.ThrowsExactlyAsync<InvalidOperationException>(() => adapter.SendNoContentAsync(crossOrigin));
        Assert.AreEqual(0, attempts);

        // Refuses plain HTTP when not opted in.
        var plainHttp = new RequestInformation
        {
            HttpMethod = Method.GET,
            URI = new Uri("http://service.example.test/downgrade"),
        };
        await Assert.ThrowsExactlyAsync<ArgumentException>(() => adapter.SendNoContentAsync(plainHttp));
        Assert.AreEqual(0, attempts);
    }

    [TestMethod]
    public async Task UnauthorizedResponseInvalidatesTheTokenSoTheRetryCarriesANewOne()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var issued = 0;
        var sent = new List<string?>();
        var statuses = new Queue<HttpStatusCode>();
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            if (request.RequestUri!.Host == "auth.example.test")
            {
                return Task.FromResult(TestHandler.Json($$"""{"access_token":"token-{{++issued}}","expires_in":3600}"""));
            }
            sent.Add(request.Headers.Authorization?.Parameter);
            return Task.FromResult(new HttpResponseMessage(statuses.Dequeue()));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = new ClientContext(clock) });
        WorkloadIdentityCredentials credentials = sdk.CreateWorkloadIdentityCredentials(
            new OidcOptions(new Uri("https://auth.example.test")) { TokenEndpoint = new Uri("https://auth.example.test/connect/token") },
            _ => Task.FromResult("subject"));
        IRequestAdapter adapter = sdk.CreateRequestAdapter(new Uri("https://service.example.test"), credentials);
        Task Send(Method method) => adapter.SendNoContentAsync(new RequestInformation { HttpMethod = method, UrlTemplate = "{+baseurl}/v1/jobs" });
        await credentials.GetTokenAsync(sdk.Context);

        // The refused token is 10 seconds old, so it is dropped and the one retry carries a new token.
        clock.Advance(TimeSpan.FromSeconds(10));
        statuses.Enqueue(HttpStatusCode.Unauthorized);
        statuses.Enqueue(HttpStatusCode.NoContent);
        await Send(Method.GET);

        // The new token is too young to drop, so re-resolving returns it again and the 401 is surfaced without a retry.
        statuses.Enqueue(HttpStatusCode.Unauthorized);
        HttpRequestException refused = await Assert.ThrowsExactlyAsync<HttpRequestException>(() => Send(Method.GET));
        Assert.AreEqual(HttpStatusCode.Unauthorized, refused.StatusCode);

        // A POST without an idempotency key is never retried, but its 401 still drops the token for the next request.
        clock.Advance(TimeSpan.FromSeconds(10));
        statuses.Enqueue(HttpStatusCode.Unauthorized);
        await Assert.ThrowsExactlyAsync<HttpRequestException>(() => Send(Method.POST));
        Assert.AreEqual("token-3", (await credentials.GetTokenAsync(sdk.Context)).Value);
        Assert.AreEqual("token-1 token-2 token-2 token-2", string.Join(' ', sent));
    }

    [TestMethod]
    public async Task UnauthorizedResponseIsRetriedOncePerCallEvenWhenEachResolveReturnsANewToken()
    {
        var sent = new List<string?>();
        using var http = new HttpClient(new TestHandler((request, _) =>
        {
            sent.Add(request.Headers.Authorization?.Parameter);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Unauthorized));
        }));
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, MaxRetries = 2 });
        IRequestAdapter adapter = sdk.CreateRequestAdapter(new Uri("https://service.example.test"), new NewTokenEveryTime());

        HttpRequestException refused = await Assert.ThrowsExactlyAsync<HttpRequestException>(
            () => adapter.SendNoContentAsync(new RequestInformation { HttpMethod = Method.GET, UrlTemplate = "{+baseurl}/v1/jobs" }));

        Assert.AreEqual(HttpStatusCode.Unauthorized, refused.StatusCode);
        Assert.AreEqual("token-1 token-2", string.Join(' ', sent));
    }

    // A custom credential that mints on every call: only the transport's own cap stops a second 401 retry.
    private sealed class NewTokenEveryTime : IAccessTokenCredential
    {
        private int _issued;

        public ValueTask<AccessToken> GetTokenAsync(ClientContext context, CancellationToken cancellationToken = default) =>
            ValueTask.FromResult(new AccessToken("token-" + ++_issued, DateTimeOffset.UtcNow.AddHours(1)));
    }

    [TestMethod]
    public async Task PublicSendAsyncEnforcesTimeoutAndObservesServerDateForKnownNonCachedOriginsOnly()
    {
        var initialNow = DateTimeOffset.FromUnixTimeSeconds(1800000000);
        var clock = new ManualTimeProvider(initialNow);
        var staleDate = DateTimeOffset.FromUnixTimeSeconds(1799999000);
        var thirdPartyDate = DateTimeOffset.FromUnixTimeSeconds(1800005000);
        var serverDate = DateTimeOffset.FromUnixTimeSeconds(1800000120);
        var ageZeroDate = DateTimeOffset.FromUnixTimeSeconds(1800000240);
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);

        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            var path = request.RequestUri!.AbsolutePath;
            if (path == "/slow")
            {
                started.TrySetResult();
                await Task.Delay(Timeout.InfiniteTimeSpan, ct);
                return new HttpResponseMessage(HttpStatusCode.OK);
            }

            var ok = new HttpResponseMessage(HttpStatusCode.OK);
            switch (path)
            {
                case "/third-party":
                    ok.Headers.Date = thirdPartyDate;
                    break;
                case "/cached":
                    ok.Headers.Date = staleDate;
                    ok.Headers.Age = TimeSpan.FromSeconds(900);
                    break;
                case "/bad-age":
                    ok.Headers.Date = staleDate;
                    ok.Headers.TryAddWithoutValidation("Age", "not-a-number");
                    break;
                case "/fresh":
                    ok.Headers.Date = serverDate;
                    break;
                case "/age-zero":
                    ok.Headers.Date = ageZeroDate;
                    ok.Headers.Age = TimeSpan.Zero;
                    break;
            }
            return ok;
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Endpoints = ServiceCatalog.Create().With("service", new Uri("https://service.example.test")),
            Context = new ClientContext(clock),
            Timeout = TimeSpan.FromSeconds(15),
        });

        // Unregistered third-party origin must not influence SDK clock via SendAsync or CreateRequestAdapter.
        using (var thirdParty = new HttpRequestMessage(HttpMethod.Get, new Uri("https://third-party.example.test/third-party")))
        using (HttpResponseMessage _ = await sdk.SendAsync(thirdParty))
        {
        }
        Assert.AreEqual(initialNow, sdk.Context.UtcNow);

        IRequestAdapter unknownAdapter = sdk.CreateRequestAdapter(new Uri("https://third-party.example.test"), credentials: null);
        await unknownAdapter.SendNoContentAsync(new RequestInformation
        {
            HttpMethod = Method.GET,
            UrlTemplate = "{+baseurl}/third-party",
        });
        Assert.AreEqual(initialNow, sdk.Context.UtcNow);

        // Cached response (Age > 0) from known origin must not influence SDK clock.
        using (var cached = new HttpRequestMessage(HttpMethod.Get, new Uri("https://service.example.test/cached")))
        using (HttpResponseMessage _ = await sdk.SendAsync(cached))
        {
        }
        Assert.AreEqual(initialNow, sdk.Context.UtcNow);

        // Unparseable Age header from known origin must not influence SDK clock.
        using (var badAge = new HttpRequestMessage(HttpMethod.Get, new Uri("https://service.example.test/bad-age")))
        using (HttpResponseMessage _ = await sdk.SendAsync(badAge))
        {
        }
        Assert.AreEqual(initialNow, sdk.Context.UtcNow);

        // Fresh response from known origin updates SDK clock (both SendAsync and CreateRequestAdapter).
        using (var fresh = new HttpRequestMessage(HttpMethod.Get, new Uri("https://service.example.test/fresh")))
        using (HttpResponseMessage response = await sdk.SendAsync(fresh))
        {
            Assert.AreEqual(HttpStatusCode.OK, response.StatusCode);
        }
        Assert.AreEqual(serverDate, sdk.Context.UtcNow);

        // Age: 0 (proxy pass-through) from known origin via CreateRequestAdapter still updates SDK clock.
        IRequestAdapter knownAdapter = sdk.CreateRequestAdapter(new Uri("https://service.example.test"), credentials: null);
        await knownAdapter.SendNoContentAsync(new RequestInformation
        {
            HttpMethod = Method.GET,
            UrlTemplate = "{+baseurl}/age-zero",
        });
        Assert.AreEqual(ageZeroDate, sdk.Context.UtcNow);

        // Logical timeout still fires on slow responses.
        using var slow = new HttpRequestMessage(HttpMethod.Get, new Uri("https://service.example.test/slow"));
        Task<HttpResponseMessage> pending = sdk.SendAsync(slow);
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await clock.WaitForTimersAsync(1).WaitAsync(TimeSpan.FromSeconds(5));
        clock.Advance(TimeSpan.FromSeconds(15));

        TaskCanceledException error = await Assert.ThrowsExactlyAsync<TaskCanceledException>(() => pending);
        Assert.IsInstanceOfType<TimeoutException>(error.InnerException);
    }

    [TestMethod]
    public async Task WorkloadIdentityCredentialsUsesPluggableSubjectTokenProviderAndRotates()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var context = new ClientContext(clock);
        var issuer = new Uri("https://issuer.example.test");
        var endpoint = new Uri(issuer, "connect/token");
        var observedSubjects = new List<string?>();
        var callCount = 0;

        using var http = new HttpClient(new TestHandler(async (request, ct) =>
        {
            NameValueCollection form = HttpUtility.ParseQueryString(await request.Content!.ReadAsStringAsync(ct));
            Assert.AreEqual(WorkloadIdentityCredentials.GrantType, form["grant_type"]);
            Assert.AreEqual(WorkloadIdentityCredentials.SubjectTokenType, form["subject_token_type"]);
            Assert.AreEqual("internal-api", form["audience"]);
            Assert.AreEqual("read", form["scope"]);
            observedSubjects.Add(form["subject_token"]);
            return TestHandler.Json($$"""{"access_token":"cas-{{observedSubjects.Count}}","expires_in":60}""");
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = http, Context = context });

        // Regression check: calling CreateWorkloadIdentityCredentials(null) must compile unambiguously (no CS0121).
        WorkloadIdentityFileCredentials defaultFileCredentials = sdk.CreateWorkloadIdentityCredentials(null);
        Assert.IsNotNull(defaultFileCredentials);

        WorkloadIdentityCredentials credential = sdk.CreateWorkloadIdentityCredentials(
            new OidcOptions(issuer)
            {
                TokenEndpoint = endpoint,
                Audience = "internal-api",
                Scope = "read",
            },
            _ => Task.FromResult($"  svid-{++callCount}\n"));

        AccessToken first = await credential.GetTokenAsync(context);
        Assert.AreEqual("cas-1", first.Value);
        Assert.AreSame(first, await credential.GetTokenAsync(context));

        clock.Advance(TimeSpan.FromSeconds(31));
        AccessToken second = await credential.GetTokenAsync(context);
        Assert.AreEqual("cas-2", second.Value);
        CollectionAssert.AreEqual(ExpectedRotatedTokens, observedSubjects);

        WorkloadIdentityCredentials emptyCredential = sdk.CreateWorkloadIdentityCredentials(
            new OidcOptions(issuer) { TokenEndpoint = endpoint },
            _ => Task.FromResult("   "));
        await Assert.ThrowsExactlyAsync<InvalidDataException>(() => emptyCredential.GetTokenAsync(context).AsTask());
    }

    [TestMethod]
    public async Task WorkloadIdentityCredentialsProviderHonorsSdkTimeoutEvenWhenProviderIgnoresCancellation()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var attempt = 0;

        using var http = new HttpClient(new TestHandler((_, _) =>
            Task.FromResult(TestHandler.Json("""{"access_token":"recovered","expires_in":60}"""))));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Context = new ClientContext(clock),
            Timeout = TimeSpan.FromSeconds(15),
        });
        WorkloadIdentityCredentials credential = sdk.CreateWorkloadIdentityCredentials(
            new OidcOptions(new Uri("https://issuer.example.test"))
            {
                TokenEndpoint = new Uri("https://issuer.example.test/connect/token"),
            },
            _ =>
            {
                if (++attempt == 1)
                {
                    started.TrySetResult();
                    // Deliberately ignore the CancellationToken to simulate an uncooperative provider.
                    return new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously).Task;
                }

                return Task.FromResult("svid-recovered");
            });

        Task<AccessToken> pending = credential.GetTokenAsync(sdk.Context).AsTask();
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await clock.WaitForTimersAsync(1).WaitAsync(TimeSpan.FromSeconds(5));
        clock.Advance(TimeSpan.FromSeconds(15));

        TaskCanceledException error = await Assert.ThrowsExactlyAsync<TaskCanceledException>(() => pending);
        Assert.IsInstanceOfType<TimeoutException>(error.InnerException);

        // A subsequent call must not be stuck waiting on the abandoned first refresh.
        AccessToken recovered = await credential.GetTokenAsync(sdk.Context);
        Assert.AreEqual("recovered", recovered.Value);
    }

    [TestMethod]
    public async Task DisposingSdkRejectsSubsequentUseWithoutDisposingInjectedHttpClient()
    {
        var requests = 0;
        using var injected = new HttpClient(new TestHandler((_, _) =>
        {
            requests++;
            return Task.FromResult(TestHandler.Json("""{"access_token":"ok","expires_in":3600}"""));
        }));

        var sdk = new OneNexusSdk(new OneNexusSdkOptions { HttpClient = injected });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
        TokenGrantCredentials credentials = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(new Uri("https://auth.example.test"))
        {
            ClientId = "app",
            TokenEndpoint = new Uri("https://auth.example.test/connect/token"),
        });

        sdk.Dispose();
        sdk.Dispose(); // Dispose must be idempotent.

        Assert.ThrowsExactly<ObjectDisposedException>(() => sdk.ResolveEndpoint("cas"));
        Assert.ThrowsExactly<ObjectDisposedException>(() => sdk.CreateRequestAdapter(new Uri("https://auth.example.test")));
        Assert.ThrowsExactly<ObjectDisposedException>(() => sdk.CreateTokenGrantCredentials(new AccessToken("a", DateTimeOffset.UtcNow.AddMinutes(5))));
        using (var probeRequest = new HttpRequestMessage(HttpMethod.Get, new Uri("https://auth.example.test/ping")))
        {
            await Assert.ThrowsExactlyAsync<ObjectDisposedException>(() => sdk.SendAsync(probeRequest));
        }
        await Assert.ThrowsExactlyAsync<ObjectDisposedException>(() => credentials.GetTokenAsync(sdk.Context).AsTask());

        // Caller-supplied HttpClient remains usable after sdk.Dispose().
        using HttpResponseMessage response = await injected.GetAsync(new Uri("https://auth.example.test/ping"));
        Assert.AreEqual(HttpStatusCode.OK, response.StatusCode);
        Assert.AreEqual(1, requests);
    }

    [TestMethod]
    public async Task OidcRequestsRespectSdkTimeoutAndSurfaceTimeoutException()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var http = new HttpClient(new TestHandler(async (_, ct) =>
        {
            started.TrySetResult();
            await Task.Delay(Timeout.InfiniteTimeSpan, ct);
            return TestHandler.Json("{}");
        }));

        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            HttpClient = http,
            Context = new ClientContext(clock),
            Timeout = TimeSpan.FromSeconds(30),
        });
        var grant = new TokenGrant(new AccessToken("expired", DateTimeOffset.UnixEpoch)) { RefreshToken = "rt" };
        TokenGrantCredentials credentials = sdk.CreateTokenGrantCredentials(grant, new OidcOptions(new Uri("https://auth.example.test"))
        {
            ClientId = "app",
            TokenEndpoint = new Uri("https://auth.example.test/connect/token"),
        });

        Task<AccessToken> pending = credentials.GetTokenAsync(sdk.Context).AsTask();
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await clock.WaitForTimersAsync(1).WaitAsync(TimeSpan.FromSeconds(5));
        Assert.IsFalse(pending.IsCompleted);

        clock.Advance(TimeSpan.FromSeconds(30));
        TaskCanceledException error = await Assert.ThrowsExactlyAsync<TaskCanceledException>(() => pending);
        Assert.IsTrue(pending.IsCanceled);
        Assert.IsFalse(pending.IsFaulted);
        Assert.IsInstanceOfType<TimeoutException>(error.InnerException);
    }

    [TestMethod]
    public void RejectsInvalidOptions()
    {
        Assert.ThrowsExactly<ArgumentNullException>(() => new OneNexusSdk(new OneNexusSdkOptions { Endpoints = null! }));
        Assert.ThrowsExactly<ArgumentNullException>(() => new OneNexusSdk(new OneNexusSdkOptions { Context = null! }));
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => new OneNexusSdk(new OneNexusSdkOptions { MaxRetries = -1 }));
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => new OneNexusSdk(new OneNexusSdkOptions { MaxRetryDelay = TimeSpan.FromMilliseconds(-1) }));
        Assert.ThrowsExactly<ArgumentOutOfRangeException>(() => new OneNexusSdk(new OneNexusSdkOptions { Timeout = TimeSpan.Zero }));
        using var infinite = new OneNexusSdk(new OneNexusSdkOptions { Timeout = Timeout.InfiniteTimeSpan });
        Assert.AreSame(ServiceCatalog.Empty, infinite.Endpoints);
    }
}
