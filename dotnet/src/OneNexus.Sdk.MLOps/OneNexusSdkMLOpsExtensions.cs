using System;
using OneNexus.Sdk.MLOps;

namespace OneNexus.Sdk.Core;

/// <summary>Factory extensions for creating <see cref="MLOpsClient"/> instances from <see cref="OneNexusSdk"/>.</summary>
public static class OneNexusSdkMLOpsExtensions
{
    /// <summary>Creates an <see cref="MLOpsClient"/> sharing this SDK instance's HTTP transport and clock context.</summary>
    public static MLOpsClient CreateMLOpsClient(this OneNexusSdk sdk, IAccessTokenCredential? credentials = null, Uri? baseUrl = null) =>
        new MLOpsClient(sdk, credentials, baseUrl);
}
