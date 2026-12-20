using System;
using OneNexus.Sdk.Chronicle;

namespace OneNexus.Sdk.Core;

/// <summary>Factory extensions for creating <see cref="ChronicleClient"/> instances from <see cref="OneNexusSdk"/>.</summary>
public static class OneNexusSdkChronicleExtensions
{
    /// <summary>Creates a <see cref="ChronicleClient"/> sharing this SDK instance's HTTP transport and clock context.</summary>
    public static ChronicleClient CreateChronicleClient(this OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null) =>
        new ChronicleClient(sdk, credentials, baseUrl);
}
