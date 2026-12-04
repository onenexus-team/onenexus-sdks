using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;

namespace OneNexus.Sdk.Core;

/// <summary>
/// Exchanges a dynamically supplied workload identity token (for example, a SPIRE JWT-SVID or custom runtime assertion)
/// for a CAS access token, invoking the subject-token provider again on every refresh.
/// </summary>
public sealed class WorkloadIdentityCredentials : CachedCredentials
{
    /// <summary>Custom OAuth grant type recognized by CAS for workload-identity exchanges.</summary>
    public const string GrantType = "urn:onenexus:params:oauth:grant-type:workload-identity";

    /// <summary>OAuth <c>subject_token_type</c> sent for JWT workload identity tokens.</summary>
    public const string SubjectTokenType = "urn:ietf:params:oauth:token-type:jwt";

    private readonly OneNexusSdk _sdk;
    private readonly OidcClient _oidc;
    private readonly Func<CancellationToken, Task<string>> _subjectTokenProvider;

    /// <summary>
    /// Creates workload identity credentials backed by <paramref name="subjectTokenProvider"/> and <paramref name="sdk"/>'s HTTP transport.
    /// </summary>
    public WorkloadIdentityCredentials(
        OneNexusSdk sdk,
        Func<CancellationToken, Task<string>> subjectTokenProvider,
        OidcOptions? options = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentNullException.ThrowIfNull(subjectTokenProvider);
        _sdk = sdk;
        _oidc = new OidcClient(sdk, options ?? new OidcOptions());
        _subjectTokenProvider = subjectTokenProvider;
    }

    private protected override async Task<TokenGrant> RefreshAsync(ClientContext context)
    {
        using OneNexusSdk.TimeoutScope? timeout = _sdk.CreateTimeoutScope(CancellationToken.None);
        CancellationToken cancellationToken = timeout?.Token ?? CancellationToken.None;
        try
        {
            string? raw = await _subjectTokenProvider(cancellationToken).ConfigureAwait(false);
            var subject = raw?.Trim() ?? string.Empty;
            if (subject.Length == 0)
            {
                throw new InvalidDataException("The workload identity subject token is empty.");
            }

            return await _oidc.ExchangeCoreAsync(new Dictionary<string, string>
            {
                ["grant_type"] = GrantType,
                ["subject_token_type"] = SubjectTokenType,
                ["subject_token"] = subject,
            }, context, prior: null, cancellationToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
        {
            throw _sdk.CreateTimeoutException(ex);
        }
    }
}
