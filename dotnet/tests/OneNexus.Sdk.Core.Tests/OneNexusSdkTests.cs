using System;
using System.Net;
using System.Net.Http;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.VisualStudio.TestTools.UnitTesting;
using OneNexus.Sdk.Tests;

namespace OneNexus.Sdk.Core.Tests;

[TestClass]
public sealed class OneNexusSdkTests
{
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
        Assert.ThrowsExactly<ObjectDisposedException>(() => sdk.CreateTokenGrantCredentials(new AccessToken("a", DateTimeOffset.UtcNow.AddMinutes(5))));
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
