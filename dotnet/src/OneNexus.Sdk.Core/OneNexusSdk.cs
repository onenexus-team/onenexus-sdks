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
    public Uri ResolveEndpoint(string serviceName, Uri? overrideEndpoint, Uri? defaultEndpoint, string? fallbackServiceName) =>
        ResolveEndpoint(serviceName, overrideEndpoint, defaultEndpoint, fallbackServiceName, allowInsecureHttp: false);

    /// <summary>
    /// Resolves a service endpoint from an explicit override, the configured catalog, or a default URI.
    /// Set <paramref name="allowInsecureHttp"/> to <see langword="true"/> only for trusted in-cluster HTTP endpoints.
    /// </summary>
    public Uri ResolveEndpoint(
        string serviceName,
        Uri? overrideEndpoint = null,
        Uri? defaultEndpoint = null,
        string? fallbackServiceName = null,
        bool allowInsecureHttp = false)
    {
        ThrowIfDisposed();
        return ResolveServiceEndpoint(serviceName, overrideEndpoint, defaultEndpoint, fallbackServiceName, allowInsecureHttp, nameof(overrideEndpoint));
    }

    /// <summary>
    /// Sends an HTTP request through this SDK instance's shared <see cref="HttpClient"/> under the SDK's logical timeout
    /// and updates the shared server clock from non-cached responses returned by configured service origins.
    /// </summary>
    /// <remarks>
    /// Use this seam for custom or internal service clients that do not use Kiota while still sharing the SDK's
    /// connection pool, handler defaults, logical timeout, clock observation, and disposal lifetime.
    /// Server <c>Date</c> headers are observed only when the response has no positive or unparseable <c>Age</c> header
    /// and the request targets an origin configured in <see cref="Endpoints"/> (or the default CAS origin when
    /// <c>cas</c> is not overridden).
    /// </remarks>
    public Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken = default) =>
        SendAsync(request, HttpCompletionOption.ResponseContentRead, cancellationToken);

    /// <summary>
    /// Sends an HTTP request through this SDK instance's shared <see cref="HttpClient"/> with an explicit completion option
    /// (for example, <see cref="HttpCompletionOption.ResponseHeadersRead"/> for streaming responses) under the SDK's logical timeout.
    /// </summary>
    /// <remarks>
    /// When <paramref name="completionOption"/> is <see cref="HttpCompletionOption.ResponseHeadersRead"/>, the SDK's
    /// logical timeout covers waiting for the response headers only; reading the response body stream afterwards is
    /// governed by the caller's own cancellation token or timeout. Server <c>Date</c> headers are observed only for
    /// non-cached responses from origins configured in <see cref="Endpoints"/> (or the default CAS origin when
    /// <c>cas</c> is not overridden).
    /// </remarks>
    public Task<HttpResponseMessage> SendAsync(
        HttpRequestMessage request,
        HttpCompletionOption completionOption,
        CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        ThrowIfDisposed();
        return WithTimeoutAsync(async ct =>
        {
            HttpResponseMessage response = await _http.SendAsync(request, completionOption, ct).ConfigureAwait(false);
            if (request.RequestUri is Uri requestUri && IsKnownServiceOrigin(requestUri))
            {
                ObserveResponseDate(response);
            }

            return response;
        }, cancellationToken);
    }

    /// <summary>
    /// Creates a Kiota <see cref="IRequestAdapter"/> wired to this SDK instance's shared HTTP transport, retry policy,
    /// timeout budget, server clock observation, bearer authentication, and RFC 9457 Problem Details error handling.
    /// </summary>
    /// <remarks>
    /// Non-success HTTP responses are converted into <see cref="PlatformException"/> before Kiota's generated error
    /// mappings run. When <paramref name="credentials"/> is <see langword="null"/>, requests are sent anonymously.
    /// Only retry-safe methods (<c>GET</c>, <c>HEAD</c>, <c>OPTIONS</c>, <c>PUT</c>, <c>DELETE</c>) or requests carrying
    /// an <c>X-Nx1-Idempotency-Key</c> header are retried automatically. Server <c>Date</c> headers are observed only
    /// for non-cached responses from origins configured in <see cref="Endpoints"/> (or the default CAS origin when
    /// <c>cas</c> is not overridden).
    /// </remarks>
    public IRequestAdapter CreateRequestAdapter(
        Uri baseUrl,
        IAccessTokenCredential? credentials = null,
        bool allowInsecureHttp = false) =>
        ServiceTransport.CreateAdapter(this, baseUrl, credentials, allowInsecureHttp, publicSeamDefaults: true);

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
        OidcOptions? options,
        Func<CancellationToken, Task<string>> subjectTokenProvider) =>
        new WorkloadIdentityCredentials(this, subjectTokenProvider, options);

    /// <summary>Disposes the SDK-owned HTTP transport. An injected <see cref="HttpClient"/> remains caller-owned.</summary>
    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) == 0 && _ownsHttp)
        {
            _http.Dispose();
        }
    }

    internal Task<HttpResponseMessage> SendCoreAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        ThrowIfDisposed();
        return _http.SendAsync(request, cancellationToken);
    }

    internal void ObserveResponseDate(HttpResponseMessage response, ClientContext? targetContext = null)
    {
        if (response.Headers.Date is not DateTimeOffset serverTime)
        {
            return;
        }

        if (response.Headers.NonValidated.Contains("Age"))
        {
            TimeSpan? age = response.Headers.Age;
            if (age is null || age.Value > TimeSpan.Zero)
            {
                return;
            }
        }

        (targetContext ?? Context).Observe(serverTime);
    }

    internal bool IsKnownServiceOrigin(Uri uri)
    {
        if (!uri.IsAbsoluteUri)
        {
            return false;
        }

        if (Endpoints.ContainsOrigin(uri))
        {
            return true;
        }

        return !Endpoints.TryGetEndpoint(CasServiceName, out _)
            && Uri.Compare(DefaultCasEndpoint, uri, UriComponents.SchemeAndServer, UriFormat.UriEscaped, StringComparison.OrdinalIgnoreCase) == 0;
    }

    internal async Task<T> WithTimeoutAsync<T>(Func<CancellationToken, Task<T>> operation, CancellationToken cancellationToken = default)
    {
        ThrowIfDisposed();
        using TimeoutScope? timeout = CreateTimeoutScope(cancellationToken);
        CancellationToken effectiveCt = timeout?.Token ?? cancellationToken;
        try
        {
            return await operation(effectiveCt).ConfigureAwait(false);
        }
        catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
        {
            throw CreateTimeoutException(ex);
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
        Uri resolved = issuer ?? ResolveServiceEndpoint(CasServiceName, null, DefaultCasEndpoint);
        // OIDC discovery decides where secrets are posted; never inherit a catalog plain-HTTP opt-in.
        return OidcClient.ValidateServiceEndpoint(resolved, nameof(issuer), allowInsecureHttp: false);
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
