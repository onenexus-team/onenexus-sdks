using System;
using System.Net;
using System.Net.Http;

namespace OneNexus.Sdk.Core;

/// <summary>Transport, clock, retry and endpoint options shared by a <see cref="OneNexusSdk"/> instance.</summary>
public sealed class OneNexusSdkOptions
{
    /// <summary>
    /// Optional caller-owned HTTP client shared by all service clients and OIDC credential flows created from this SDK.
    /// Configure it without a second retry policy. The SDK does not dispose an injected client.
    /// </summary>
    public HttpClient? HttpClient { get; init; }

    /// <summary>Applies the SDK's default HTTP transport settings to a <see cref="SocketsHttpHandler"/>.</summary>
    /// <remarks>
    /// Automatic redirects and cookies are disabled, automatic decompression is set to <see cref="DecompressionMethods.All"/>,
    /// new TCP connections time out after ten seconds, and pooled connections rotate every five minutes for DNS updates.
    /// Keep redirects disabled so token grant bodies are never resent to another endpoint. Compatible with
    /// <c>IHttpClientBuilder.UseSocketsHttpHandler</c> when paired with <c>SetHandlerLifetime(Timeout.InfiniteTimeSpan)</c>.
    /// </remarks>
    public static void ConfigureHttpHandler(SocketsHttpHandler handler)
    {
        ArgumentNullException.ThrowIfNull(handler);
        handler.AllowAutoRedirect = false;
        handler.AutomaticDecompression = DecompressionMethods.All;
        handler.ConnectTimeout = TimeSpan.FromSeconds(10);
        handler.UseCookies = false;
        handler.PooledConnectionLifetime = TimeSpan.FromMinutes(5);
    }

    /// <summary>Creates a new transport handler configured with the SDK's HTTP defaults.</summary>
    public static SocketsHttpHandler CreateDefaultHttpHandler()
    {
        var handler = new SocketsHttpHandler();
        ConfigureHttpHandler(handler);
        return handler;
    }

    /// <summary>Optional service-name to endpoint overrides resolved when a client omits an explicit base URL.</summary>
    public ServiceCatalog Endpoints { get; init; } = ServiceCatalog.Empty;

    /// <summary>The server-adjusted credential clock shared across all requests made through this SDK instance.</summary>
    public ClientContext Context { get; init; } = new ClientContext();

    /// <summary>Maximum retries after the initial attempt. Zero disables retries.</summary>
    public int MaxRetries { get; init; } = 2;

    /// <summary>Maximum retry delay. A longer server Retry-After returns the original error.</summary>
    public TimeSpan MaxRetryDelay { get; init; } = TimeSpan.FromSeconds(5);

    /// <summary>Total timeout for a logical service or OIDC request including its retries.</summary>
    public TimeSpan Timeout { get; init; } = TimeSpan.FromSeconds(30);
}
