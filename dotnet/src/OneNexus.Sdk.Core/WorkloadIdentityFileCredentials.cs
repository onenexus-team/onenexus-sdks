using System;
using System.IO;
using System.Threading.Tasks;

namespace OneNexus.Sdk.Core;

/// <summary>Exchanges a runtime-mounted identity token, reading the file again on every refresh.</summary>
public sealed class WorkloadIdentityFileCredentials : CachedCredentials
{
    /// <summary>Default location of the projected OneNexus workload token.</summary>
    public const string DefaultTokenPath = "/var/run/secrets/onenexus/token";

    private readonly OneNexusSdk _sdk;
    private readonly OidcClient _oidc;
    private readonly string _tokenPath;

    /// <summary>Uses CAS discovery or the configured token endpoint to acquire workload credentials.</summary>
    public WorkloadIdentityFileCredentials(OneNexusSdk sdk, OidcOptions? options = null, string tokenPath = DefaultTokenPath)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentException.ThrowIfNullOrWhiteSpace(tokenPath);
        _sdk = sdk;
        _oidc = new OidcClient(sdk, options ?? new OidcOptions());
        _tokenPath = tokenPath;
    }

    private protected override Task<TokenGrant> RefreshAsync(ClientContext context) =>
        WorkloadIdentityCredentials.ExchangeSubjectTokenAsync(
            _sdk,
            _oidc,
            cancellationToken => File.ReadAllTextAsync(_tokenPath, cancellationToken),
            "The workload identity token file is empty.",
            context);
}
