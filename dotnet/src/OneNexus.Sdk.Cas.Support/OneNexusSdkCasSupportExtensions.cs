using System;
using OneNexus.Sdk.Cas.Support;

namespace OneNexus.Sdk.Core;

/// <summary>Factory extensions for creating <see cref="CasSupportClient"/> instances from <see cref="OneNexusSdk"/>.</summary>
public static class OneNexusSdkCasSupportExtensions
{
    /// <summary>Creates a <see cref="CasSupportClient"/> sharing this SDK instance's HTTP transport and clock context.</summary>
    public static CasSupportClient CreateCasSupportClient(this OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null) =>
        new CasSupportClient(sdk, credentials, baseUrl);
}
