using System;
using System.Net.Http;
using System.Runtime.CompilerServices;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.IdentityModel.Tokens;
using Microsoft.Kiota.Abstractions;

namespace OneNexus.Sdk.Core;

/// <summary>
/// Owns shared HTTP transport resources, server clock-skew state and service endpoint resolution for OneNexus service clients.
/// </summary>
/// <remarks>
/// Create one <see cref="OneNexusSdk"/> instance per application or configuration, share it across all service clients and
/// credentials, and dispose it on shutdown. When an external <see cref="OneNexusSdkOptions.HttpClient"/> is supplied (for example,
/// a Keyed Singleton from <c>IHttpClientFactory</c>), it remains caller-owned and is not disposed by this instance.
/// </remarks>
public sealed class OneNexusSdk : IDisposable
{
    internal const string CasServiceName = "cas";
    internal static readonly Uri DefaultCasEndpoint = new Uri("https://auth.onenexus.cloud");

    private readonly HttpClient _http;
    private readonly bool _ownsHttp;
    private int _disposed;

    /// <summary>Initializes a new SDK instance with its own HTTP transport or a caller-supplied <see cref="HttpClient"/>.</summary>
    public OneNexusSdk(OneNexusSdkOptions? options = null)
    {
        options ??= new OneNexusSdkOptions();
        ArgumentNullException.ThrowIfNull(options.Endpoints);
        ArgumentNullException.ThrowIfNull(options.Context);
        ArgumentOutOfRangeException.ThrowIfNegative(options.MaxRetries);
        ArgumentOutOfRangeException.ThrowIfLessThan(options.MaxRetryDelay, TimeSpan.Zero);
        if (options.Timeout <= TimeSpan.Zero && options.Timeout != System.Threading.Timeout.InfiniteTimeSpan)
        {
            throw new ArgumentOutOfRangeException(nameof(options), "Timeout must be positive or Timeout.InfiniteTimeSpan.");
        }

        Endpoints = options.Endpoints;
        Context = options.Context;
        MaxRetries = options.MaxRetries;
        MaxRetryDelay = options.MaxRetryDelay;
        Timeout = options.Timeout;

        if (options.HttpClient is not null)
        {
            _http = options.HttpClient;
            _ownsHttp = false;
        }
        else
        {
            _http = new HttpClient(OneNexusSdkOptions.CreateDefaultHttpHandler())
            {
                Timeout = System.Threading.Timeout.InfiniteTimeSpan,
            };
            _ownsHttp = true;
        }
    }

    /// <summary>The server-adjusted clock shared across all clients and credentials created from this SDK instance.</summary>
    public ClientContext Context { get; }

    /// <summary>The configured service endpoint overrides for this SDK instance.</summary>
    public ServiceCatalog Endpoints { get; }

    internal bool OwnsHttpClient => _ownsHttp;

    internal int MaxRetries { get; }

    internal TimeSpan MaxRetryDelay { get; }

    internal TimeSpan Timeout { get; }

    /// <summary>Resolves a service endpoint from an explicit override, the configured catalog, or a default URI.</summary>
    public Uri ResolveEndpoint(string serviceName, Uri? overrideEndpoint = null, Uri? defaultEndpoint = null, string? fallbackServiceName = null)
    {
        ThrowIfDisposed();
        return ResolveServiceEndpoint(serviceName, overrideEndpoint, defaultEndpoint, fallbackServiceName, allowInsecureHttp: false, nameof(overrideEndpoint));
    }

    /// <summary>
    /// Resolves a service endpoint from an explicit override, the configured catalog, or a default URI.
    /// Set <paramref name="allowInsecureHttp"/> to <see langword="true"/> only for trusted in-cluster HTTP endpoints.
    /// </summary>
    public Uri ResolveEndpoint(
        string serviceName,
        bool allowInsecureHttp,
        Uri? overrideEndpoint = null,
        Uri? defaultEndpoint = null,
        string? fallbackServiceName = null)
    {
        ThrowIfDisposed();
        return ResolveServiceEndpoint(serviceName, overrideEndpoint, defaultEndpoint, fallbackServiceName, allowInsecureHttp, nameof(overrideEndpoint));
    }

    /// <summary>
    /// Sends an HTTP request through this SDK instance's shared <see cref="HttpClient"/>.
    /// </summary>
    /// <remarks>
    /// Use this seam for custom or internal service clients that do not use Kiota while still sharing the SDK's
    /// connection pool, handler defaults, and disposal lifetime.
    /// </remarks>
    public Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        ThrowIfDisposed();
        return _http.SendAsync(request, cancellationToken);
    }

    /// <summary>
    /// Sends an HTTP request through this SDK instance's shared <see cref="HttpClient"/> with an explicit completion option
    /// (for example, <see cref="HttpCompletionOption.ResponseHeadersRead"/> for streaming responses).
    /// </summary>
    public Task<HttpResponseMessage> SendAsync(
        HttpRequestMessage request,
        HttpCompletionOption completionOption,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        ThrowIfDisposed();
        return _http.SendAsync(request, completionOption, cancellationToken);
    }

    /// <summary>
    /// Creates a Kiota <see cref="IRequestAdapter"/> wired to this SDK instance's shared HTTP transport, retry policy,
    /// timeout budget, server clock observation, bearer authentication, and Problem Details error handling.
    /// </summary>
    public IRequestAdapter CreateRequestAdapter(
        Uri baseUrl,
        IAccessTokenCredential? credentials = null,
        bool allowInsecureHttp = false) =>
        ServiceTransport.CreateAdapter(this, baseUrl, credentials, allowInsecureHttp);

    /// <summary>Wraps a static access token obtained outside the SDK.</summary>
    public TokenGrantCredentials CreateTokenGrantCredentials(AccessToken accessToken)
    {
        ThrowIfDisposed();
        return new TokenGrantCredentials(accessToken);
    }

    /// <summary>Wraps a token grant and optionally refreshes it through this SDK instance's HTTP transport.</summary>
    public TokenGrantCredentials CreateTokenGrantCredentials(TokenGrant grant, OidcOptions? options = null) =>
        new TokenGrantCredentials(this, grant, options);

    /// <summary>Creates private-key JWT client credentials backed by this SDK instance's HTTP transport.</summary>
    public PrivateKeyJwtCredentials CreatePrivateKeyJwtCredentials(OidcOptions options, SigningCredentials signing) =>
        new PrivateKeyJwtCredentials(this, options, signing);

    /// <summary>Creates workload identity file credentials backed by this SDK instance's HTTP transport.</summary>
    public WorkloadIdentityFileCredentials CreateWorkloadIdentityCredentials(
        OidcOptions? options = null,
        string tokenPath = WorkloadIdentityFileCredentials.DefaultTokenPath) =>
        new WorkloadIdentityFileCredentials(this, options, tokenPath);

    /// <summary>Creates workload identity credentials backed by a caller-supplied subject-token provider and this SDK instance's HTTP transport.</summary>
    public WorkloadIdentityCredentials CreateWorkloadIdentityCredentials(
        Func<CancellationToken, Task<string>> subjectTokenProvider,
        OidcOptions? options = null) =>
        new WorkloadIdentityCredentials(this, subjectTokenProvider, options);

    /// <summary>Disposes the SDK-owned HTTP transport. An injected <see cref="HttpClient"/> remains caller-owned.</summary>
    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) == 0 && _ownsHttp)
        {
            _http.Dispose();
        }
    }

    internal void ThrowIfDisposed() => ObjectDisposedException.ThrowIf(Volatile.Read(ref _disposed) != 0, this);

    internal TimeoutScope? CreateTimeoutScope(CancellationToken cancellationToken) =>
        Timeout == System.Threading.Timeout.InfiniteTimeSpan
            ? null
            : new TimeoutScope(Timeout, Context.Clock, cancellationToken);

    internal TaskCanceledException CreateTimeoutException(OperationCanceledException inner) =>
        new TaskCanceledException($"The request timed out after {Timeout}.", new TimeoutException($"The request timed out after {Timeout}.", inner));

    internal Uri ResolveCasIssuer(Uri? issuer)
    {
        ThrowIfDisposed();
        return issuer is not null
            ? OidcClient.ValidateEndpoint(issuer, nameof(issuer))
            : ResolveServiceEndpoint(CasServiceName, null, DefaultCasEndpoint);
    }

    internal Uri ResolveServiceEndpoint(
        string serviceName,
        Uri? baseUrl,
        Uri? defaultEndpoint,
        string? fallbackServiceName = null,
        bool allowInsecureHttp = false,
        [CallerArgumentExpression(nameof(baseUrl))] string? paramName = null)
    {
        ThrowIfDisposed();
        ArgumentException.ThrowIfNullOrWhiteSpace(serviceName);
        if (baseUrl is not null)
        {
            return OidcClient.ValidateServiceEndpoint(baseUrl, paramName, allowInsecureHttp);
        }
        if (Endpoints.TryGetEndpoint(serviceName, out Uri? configured))
        {
            return configured;
        }
        if (fallbackServiceName is not null && Endpoints.TryGetEndpoint(fallbackServiceName, out configured))
        {
            return configured;
        }
        if (defaultEndpoint is not null)
        {
            return OidcClient.ValidateServiceEndpoint(defaultEndpoint, nameof(defaultEndpoint), allowInsecureHttp);
        }

        throw new InvalidOperationException($"No endpoint is configured for service '{serviceName}'.");
    }

    internal sealed class TimeoutScope : IDisposable
    {
        private readonly CancellationTokenSource _timerCts;
        private readonly CancellationTokenSource? _linkedCts;
        private readonly CancellationToken _callerToken;

        internal TimeoutScope(TimeSpan timeout, TimeProvider clock, CancellationToken callerToken)
        {
            _callerToken = callerToken;
            _timerCts = new CancellationTokenSource(timeout, clock);
            if (callerToken.CanBeCanceled)
            {
                _linkedCts = CancellationTokenSource.CreateLinkedTokenSource(_timerCts.Token, callerToken);
                Token = _linkedCts.Token;
            }
            else
            {
                Token = _timerCts.Token;
            }
        }

        internal CancellationToken Token { get; }

        internal bool IsTimedOut => _timerCts.IsCancellationRequested && !_callerToken.IsCancellationRequested;

        public void Dispose()
        {
            _linkedCts?.Dispose();
            _timerCts.Dispose();
        }
    }
}
