using System;
using System.Collections.Generic;
using System.Collections.Specialized;
using System.IO;
using System.Net;
using System.Net.Http;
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
        Assert.AreEqual(internalHttp, sdk.ResolveEndpoint("other", allowInsecureHttp: true, overrideEndpoint: internalHttp));
        Assert.AreEqual(internalHttp, sdk.ResolveEndpoint("other", allowInsecureHttp: true, defaultEndpoint: internalHttp));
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

        Assert.AreEqual(2, requests);
        Assert.AreEqual(new Uri("http://utility-service.platform.svc.cluster.local/v1/ping"), observedUri);
        Assert.AreEqual("Bearer internal-token", observedAuth);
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
        WorkloadIdentityCredentials credential = sdk.CreateWorkloadIdentityCredentials(
            _ => Task.FromResult($"  svid-{++callCount}\n"),
            new OidcOptions(issuer)
            {
                TokenEndpoint = endpoint,
                Audience = "internal-api",
                Scope = "read",
            });

        AccessToken first = await credential.GetTokenAsync(context);
        Assert.AreEqual("cas-1", first.Value);
        Assert.AreSame(first, await credential.GetTokenAsync(context));

        clock.Advance(TimeSpan.FromSeconds(31));
        AccessToken second = await credential.GetTokenAsync(context);
        Assert.AreEqual("cas-2", second.Value);
        CollectionAssert.AreEqual(ExpectedRotatedTokens, observedSubjects);

        WorkloadIdentityCredentials emptyCredential = sdk.CreateWorkloadIdentityCredentials(
            _ => Task.FromResult("   "),
            new OidcOptions(issuer) { TokenEndpoint = endpoint });
        await Assert.ThrowsExactlyAsync<InvalidDataException>(() => emptyCredential.GetTokenAsync(context).AsTask());
    }

    [TestMethod]
    public async Task WorkloadIdentityCredentialsProviderHonorsSdkTimeout()
    {
        var clock = new ManualTimeProvider(DateTimeOffset.FromUnixTimeSeconds(1800000000));
        var started = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var sdk = new OneNexusSdk(new OneNexusSdkOptions
        {
            Context = new ClientContext(clock),
            Timeout = TimeSpan.FromSeconds(15),
        });
        WorkloadIdentityCredentials credential = sdk.CreateWorkloadIdentityCredentials(
            async ct =>
            {
                started.TrySetResult();
                await Task.Delay(Timeout.InfiniteTimeSpan, ct);
                return "never";
            },
            new OidcOptions(new Uri("https://issuer.example.test"))
            {
                TokenEndpoint = new Uri("https://issuer.example.test/connect/token"),
            });

        Task<AccessToken> pending = credential.GetTokenAsync(sdk.Context).AsTask();
        await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await clock.WaitForTimersAsync(1).WaitAsync(TimeSpan.FromSeconds(5));
        clock.Advance(TimeSpan.FromSeconds(15));

        TaskCanceledException error = await Assert.ThrowsExactlyAsync<TaskCanceledException>(() => pending);
        Assert.IsInstanceOfType<TimeoutException>(error.InnerException);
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
