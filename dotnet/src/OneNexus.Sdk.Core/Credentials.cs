using System;
using System.Collections.Generic;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;

namespace OneNexus.Sdk.Core;

/// <summary>A bearer token and its absolute expiry time.</summary>
public sealed class AccessToken
{
    private AuthenticationHeaderValue? _authorizationHeader;

    /// <summary>Creates a token obtained from CAS.</summary>
    public AccessToken(string value, DateTimeOffset expiresAt)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(value);
        Value = value;
        ExpiresAt = expiresAt;
    }

    /// <summary>The bearer token sent to the service.</summary>
    public string Value { get; }

    /// <summary>Absolute token expiry.</summary>
    public DateTimeOffset ExpiresAt { get; }

    internal TimeSpan? Lifetime { get; init; }

    internal AuthenticationHeaderValue AuthorizationHeader
    {
        get
        {
            AuthenticationHeaderValue? header = Volatile.Read(ref _authorizationHeader);
            if (header is null)
            {
                header = new AuthenticationHeaderValue("Bearer", Value);
                Volatile.Write(ref _authorizationHeader, header);
            }
            return header;
        }
    }
}

/// <summary>A grant returned by CAS or an external login flow.</summary>
public sealed class TokenGrant
{
    /// <summary>Creates a grant with an access token and optional login metadata.</summary>
    public TokenGrant(AccessToken accessToken)
    {
        ArgumentNullException.ThrowIfNull(accessToken);
        AccessToken = accessToken;
    }

    /// <summary>The current access token.</summary>
    public AccessToken AccessToken { get; }

    /// <summary>Refresh token, including the most recent rotation.</summary>
    public string? RefreshToken { get; init; }

    /// <summary>Identity token returned by the login flow.</summary>
    public string? IdToken { get; init; }

    /// <summary>Scopes granted by CAS.</summary>
    public IReadOnlyList<string> Scopes { get; init; } = [];
}

/// <summary>Supplies bearer tokens for OneNexus service requests.</summary>
public interface IAccessTokenCredential
{
    /// <summary>Resolves an access token using the service clock and refresh leeway.</summary>
    ValueTask<AccessToken> GetTokenAsync(ClientContext context, CancellationToken cancellationToken = default);

    /// <summary>Reports that a service refused <paramref name="token"/> before it expired, for example with a 401 response.</summary>
    /// <remarks>
    /// SDK transports call this for every 401 response to a request that carried a token, before their one retry.
    /// A credential that can get a new token stops returning the refused one, so the next <see cref="GetTokenAsync"/> waits for a new one.
    /// Implementations must not block, start a refresh or throw. The default implementation does nothing.
    /// </remarks>
    void Invalidate(AccessToken token) { }
}

/// <summary>Provides a server-adjusted clock for credential expiry and refresh.</summary>
public sealed class ClientContext
{
    private readonly TimeProvider _clock;
    private long _offsetTicks;

    /// <summary>Creates a context using a 30-second refresh window by default.</summary>
    public ClientContext(TimeProvider? clock = null, TimeSpan? refreshLeeway = null)
    {
        _clock = clock ?? TimeProvider.System;
        RefreshLeeway = refreshLeeway ?? TimeSpan.FromSeconds(30);
        ArgumentOutOfRangeException.ThrowIfLessThan(RefreshLeeway, TimeSpan.Zero);
    }

    /// <summary>The time before expiry at which credentials refresh.</summary>
    public TimeSpan RefreshLeeway { get; }

    /// <summary>Current time corrected by the most recent service Date header.</summary>
    public DateTimeOffset UtcNow => _clock.GetUtcNow().AddTicks(Interlocked.Read(ref _offsetTicks));

    internal TimeProvider Clock => _clock;

    internal void Observe(DateTimeOffset serverTime) => Interlocked.Exchange(ref _offsetTicks, (serverTime - _clock.GetUtcNow()).Ticks);
}

/// <summary>The stored grant has expired or needs refreshing and has no refresh configuration.</summary>
public sealed class StaleCredentialsException : InvalidOperationException
{
    internal StaleCredentialsException() : base("The access token is stale and no refresh grant is configured.") { }
}

/// <summary>Shares one grant acquisition across concurrent callers of a credential.</summary>
/// <remarks>
/// A token with 5 minutes or less left (at most half its lifetime) is still returned at once while one refresh runs in the background.
/// A failed background refresh reaches no caller, and the next one starts no sooner than 10 seconds later.
/// </remarks>
public abstract class CachedCredentials : IAccessTokenCredential
{
    private static readonly TimeSpan RenewalWindow = TimeSpan.FromMinutes(5);

    // How long a failed renewal holds off the next one, and how old a token must be before a refusal drops it.
    private static readonly TimeSpan MinimumInterval = TimeSpan.FromSeconds(10);

    private readonly Lock _refreshGate = new Lock();
    private Entry? _entry;
    private Stamp? _lastFailure;
    private Task<AccessToken>? _refresh;

    private protected CachedCredentials(TokenGrant? grant = null) => _entry = grant is null ? null : new Entry(grant, StoredAt: null);

    private protected TokenGrant? CurrentGrant => Volatile.Read(ref _entry)?.Grant;

    /// <summary>Whether this credential can get a new token when the cached one nears expiry or is refused.</summary>
    private protected virtual bool CanRefresh => true;

    /// <inheritdoc/>
    public ValueTask<AccessToken> GetTokenAsync(ClientContext context, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(context);
        cancellationToken.ThrowIfCancellationRequested();
        AccessToken? usable = GetUsableToken(context, out var renew);
        if (usable is not null && !renew)
        {
            return ValueTask.FromResult(usable);
        }

        TaskCompletionSource? gate = null;
        Task<AccessToken> refresh;
        lock (_refreshGate)
        {
            if (_refresh is null || _refresh.IsCompleted)
            {
                // Another caller may have refreshed, or a renewal may have failed, while we waited for the gate.
                usable = GetUsableToken(context, out renew);
                var failedRecently = Volatile.Read(ref _lastFailure) is Stamp failure && failure.Age < MinimumInterval;
                if (usable is not null && (!renew || failedRecently))
                {
                    return ValueTask.FromResult(usable);
                }

                gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                Task<AccessToken> started = RefreshAndStoreAsync(context, gate.Task);
                _refresh = started;
                _ = started.ContinueWith(
                    static (task, state) =>
                    {
                        // Waiters cancel independently via WaitAsync and a background renewal has none; mark observed so a failed
                        // refresh nobody awaits never raises UnobservedTaskException.
                        if (task.IsFaulted)
                        {
                            _ = task.Exception;
                        }
                        var self = (CachedCredentials)state!;
                        lock (self._refreshGate)
                        {
                            if (ReferenceEquals(self._refresh, task))
                            {
                                self._refresh = null;
                            }
                        }
                    },
                    this,
                    CancellationToken.None,
                    TaskContinuationOptions.ExecuteSynchronously,
                    TaskScheduler.Default);
            }
            refresh = _refresh;
        }

        gate?.TrySetResult();

        // A usable token is returned while it renews. Otherwise cancel only this wait: other callers can still use the grant being acquired.
        return usable is not null ? ValueTask.FromResult(usable) : new ValueTask<AccessToken>(refresh.WaitAsync(cancellationToken));
    }

    /// <summary>Stops returning <paramref name="token"/> after a service refused it, so the next <see cref="GetTokenAsync"/> waits for a new one.</summary>
    /// <remarks>
    /// Does nothing unless <paramref name="token"/> is still the cached token, was obtained at least 10 seconds ago, and this credential
    /// can get another. The rest of the grant, such as the refresh token, is kept. Never blocks, throws or starts a refresh.
    /// </remarks>
    public void Invalidate(AccessToken token)
    {
        ArgumentNullException.ThrowIfNull(token);
        Entry? entry = Volatile.Read(ref _entry);
        if (entry is null
            || entry.Rejected
            || !string.Equals(entry.Grant.AccessToken.Value, token.Value, StringComparison.Ordinal)
            || (entry.StoredAt is Stamp stored && stored.Age < MinimumInterval)
            || !CanRefresh)
        {
            return;
        }

        // Fails harmlessly if a refresh stored a new grant meanwhile: a newly stored token is never rejected.
        Interlocked.CompareExchange(ref _entry, entry with { Rejected = true }, entry);
    }

    // The cached token while it is present, not refused and outside the refresh leeway. renew is true when it is also inside the renewal
    // window and the credential can replace it. Both windows shrink to half the token's lifetime when that is known.
    private AccessToken? GetUsableToken(ClientContext context, out bool renew)
    {
        renew = false;
        Entry? entry = Volatile.Read(ref _entry);
        if (entry is null || entry.Rejected)
        {
            return null;
        }

        AccessToken token = entry.Grant.AccessToken;
        TimeSpan leeway = context.RefreshLeeway;
        TimeSpan window = RenewalWindow;
        if (token.Lifetime is TimeSpan lifetime)
        {
            TimeSpan half = lifetime / 2;
            leeway = leeway < half ? leeway : half;
            window = window < half ? window : half;
        }

        TimeSpan remaining = token.ExpiresAt - context.UtcNow;
        if (remaining <= leeway)
        {
            return null;
        }
        renew = remaining <= window && CanRefresh;
        return token;
    }

    private async Task<AccessToken> RefreshAndStoreAsync(ClientContext context, Task start)
    {
        await start.ConfigureAwait(false);
        TokenGrant grant;
        try
        {
            grant = await RefreshAsync(context).ConfigureAwait(false);
        }
        catch
        {
            Volatile.Write(ref _lastFailure, new Stamp(context.Clock));
            throw;
        }

        Volatile.Write(ref _entry, new Entry(grant, new Stamp(context.Clock)));
        Volatile.Write(ref _lastFailure, null);
        return grant.AccessToken;
    }

    private protected abstract Task<TokenGrant> RefreshAsync(ClientContext context);

    // One immutable value, so Invalidate never pairs a token with another token's age. StoredAt is null for the grant given at
    // construction, which counts as old.
    private sealed record Entry(TokenGrant Grant, Stamp? StoredAt, bool Rejected = false);

    // A monotonic instant together with the clock that took it, since Invalidate has no ClientContext to measure the age with.
    private sealed class Stamp
    {
        private readonly TimeProvider _clock;
        private readonly long _timestamp;

        internal Stamp(TimeProvider clock)
        {
            _clock = clock;
            _timestamp = clock.GetTimestamp();
        }

        internal TimeSpan Age => _clock.GetElapsedTime(_timestamp);
    }
}
