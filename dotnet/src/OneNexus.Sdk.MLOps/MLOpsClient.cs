using System;
using System.Linq;
using Microsoft.Kiota.Abstractions;
using OneNexus.Sdk.Core;

namespace OneNexus.Sdk.MLOps;

/// <summary>Typed client for the OneNexus MLOps service's public HTTP API.</summary>
public sealed partial class MLOpsClient
{
    /// <summary>Service catalog key used to resolve the MLOps API endpoint.</summary>
    public const string ServiceName = "mlops";

    /// <summary>Default MLOps API endpoint used when no override or catalog entry is configured.</summary>
    public static Uri DefaultEndpoint { get; } = new Uri("https://api-mlops.onenexus.cloud");

    private readonly MLOpsGeneratedClient _api;

    /// <summary>Connects to the MLOps service root through a shared <see cref="OneNexusSdk"/> instance. Supply CAS credentials for control-plane operations.</summary>
    public MLOpsClient(OneNexusSdk sdk, IAccessTokenCredential? credentials = null, Uri? baseUrl = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        Uri endpoint = sdk.ResolveServiceEndpoint(ServiceName, baseUrl, DefaultEndpoint, paramName: nameof(baseUrl));
        _api = new MLOpsGeneratedClient(ServiceTransport.CreateAdapter(sdk, endpoint, credentials));
    }

    private static void AddIdempotencyKey(RequestConfiguration<DefaultQueryParameters> config, string? idempotencyKey)
    {
        var key = idempotencyKey ?? Guid.NewGuid().ToString("D");
        if (key.Length is < 1 or > 255 || key.Any(c => c is < '!' or > '~'))
        {
            throw new ArgumentException("MLOps expects 1 to 255 visible ASCII characters.", nameof(idempotencyKey));
        }
        config.Headers.Add("Idempotency-Key", key);
    }

    private static void UseAnonymous(RequestConfiguration<DefaultQueryParameters> config) =>
        config.Options.Add(new ServiceTransport.RequestPolicy { UseClientCredentials = false });

    private static void DisableRetries(RequestConfiguration<DefaultQueryParameters> config) =>
        config.Options.Add(new ServiceTransport.RequestPolicy { AllowRetries = false });

    private static void UsePlatformKey(RequestConfiguration<DefaultQueryParameters> config, string platformApiKey, bool retry)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(platformApiKey);
        if (platformApiKey.Any(c => c is < '!' or > '~'))
        {
            throw new ArgumentException("A bearer API key must contain only visible ASCII characters.", nameof(platformApiKey));
        }
        config.Headers.Add("Authorization", "Bearer " + platformApiKey);
        config.Options.Add(new ServiceTransport.RequestPolicy { UseClientCredentials = false, AllowRetries = retry });
    }
}
