using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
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

    private protected override async Task<TokenGrant> RefreshAsync(ClientContext context)
    {
        using OneNexusSdk.TimeoutScope? timeout = _sdk.CreateTimeoutScope(CancellationToken.None);
        CancellationToken cancellationToken = timeout?.Token ?? CancellationToken.None;
        try
        {
            var subject = (await File.ReadAllTextAsync(_tokenPath, cancellationToken).ConfigureAwait(false)).Trim();
            if (subject.Length == 0)
            {
                throw new InvalidDataException("The workload identity token file is empty.");
            }

            return await _oidc.ExchangeCoreAsync(new Dictionary<string, string>
            {
                ["grant_type"] = WorkloadIdentityCredentials.GrantType,
                ["subject_token_type"] = WorkloadIdentityCredentials.SubjectTokenType,
                ["subject_token"] = subject,
            }, context, prior: null, cancellationToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
        {
            throw _sdk.CreateTimeoutException(ex);
        }
    }
}
