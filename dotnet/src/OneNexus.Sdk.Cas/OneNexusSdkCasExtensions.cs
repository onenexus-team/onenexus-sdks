using System;
using OneNexus.Sdk.Cas;

namespace OneNexus.Sdk.Core;

/// <summary>Factory extensions for creating <see cref="CasClient"/> instances from <see cref="OneNexusSdk"/>.</summary>
public static class OneNexusSdkCasExtensions
{
    /// <summary>Creates a <see cref="CasClient"/> sharing this SDK instance's HTTP transport and clock context.</summary>
    public static CasClient CreateCasClient(this OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null) =>
        new CasClient(sdk, credentials, baseUrl);
}
