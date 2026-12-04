using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Http;
using System.Net.Http.Json;
using System.Runtime.CompilerServices;
using System.Security.Authentication;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;

namespace OneNexus.Sdk.Core;

/// <summary>Configuration for grants acquired from an OpenID Connect issuer.</summary>
public sealed class OidcOptions
{
    /// <summary>Creates OIDC options that resolve the CAS issuer from <see cref="OneNexusSdk.Endpoints"/> or the default CAS endpoint.</summary>
    public OidcOptions() { }

    /// <summary>Sets the CAS issuer explicitly, exactly as advertised in discovery metadata.</summary>
    public OidcOptions(Uri issuer) => Issuer = OidcClient.ValidateEndpoint(issuer);

    /// <summary>Optional CAS issuer override, which also identifies the audience for private-key assertions.</summary>
    public Uri? Issuer { get; }

    /// <summary>Preconfigured token endpoint. Omit to discover it from the issuer.</summary>
    public Uri? TokenEndpoint { get; init; }

    /// <summary>Registered OAuth client identifier.</summary>
    public string? ClientId { get; init; }

    /// <summary>Optional audience requested for the resulting service token.</summary>
    public string? Audience { get; init; }

    /// <summary>Optional space-delimited OAuth scopes.</summary>
    public string? Scope { get; init; }
}

internal sealed class OidcClient
{
    private readonly OneNexusSdk _sdk;
    private readonly OidcOptions _options;
    private volatile Uri? _tokenEndpoint;

    internal OidcClient(OneNexusSdk sdk, OidcOptions options)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentNullException.ThrowIfNull(options);
        sdk.ThrowIfDisposed();
        _sdk = sdk;
        _options = options;
        Issuer = sdk.ResolveCasIssuer(options.Issuer);
        _tokenEndpoint = options.TokenEndpoint is null ? null : ValidateEndpoint(options.TokenEndpoint);
    }

    internal Uri Issuer { get; }

    internal static Uri ValidateEndpoint(
        Uri uri,
        [CallerArgumentExpression(nameof(uri))] string? paramName = null,
        bool allowInsecureHttp = false)
    {
        ArgumentNullException.ThrowIfNull(uri, paramName);
        var schemeAllowed = uri.Scheme == Uri.UriSchemeHttps
            || (uri.Scheme == Uri.UriSchemeHttp && (allowInsecureHttp || uri.IsLoopback));
        if (!uri.IsAbsoluteUri || !schemeAllowed || uri.UserInfo.Length != 0 || uri.Fragment.Length != 0)
        {
            var message = allowInsecureHttp
                ? "Use an absolute HTTP or HTTPS endpoint without userinfo or fragment."
                : "Use an absolute HTTPS endpoint or a loopback HTTP endpoint.";
            throw new ArgumentException(message, paramName);
        }

        return uri;
    }

    internal static Uri ValidateServiceEndpoint(
        Uri uri,
        [CallerArgumentExpression(nameof(uri))] string? paramName = null,
        bool allowInsecureHttp = false)
    {
        ValidateEndpoint(uri, paramName, allowInsecureHttp);
        if (uri.Query.Length != 0)
        {
            throw new ArgumentException("The service URL must not include a query.", paramName);
        }

        return uri;
    }

    internal async Task<TokenGrant> ExchangeAsync(Dictionary<string, string> form, ClientContext context, TokenGrant? prior = null)
    {
        using OneNexusSdk.TimeoutScope? timeout = _sdk.CreateTimeoutScope(CancellationToken.None);
        CancellationToken cancellationToken = timeout?.Token ?? CancellationToken.None;
        try
        {
            return await ExchangeCoreAsync(form, context, prior, cancellationToken).ConfigureAwait(false);
        }
        catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
        {
            throw _sdk.CreateTimeoutException(ex);
        }
    }

    internal Task<TokenGrant> ExchangeCoreAsync(
        Dictionary<string, string> form,
        ClientContext context,
        TokenGrant? prior,
        CancellationToken cancellationToken) =>
        ExchangeCoreInternalAsync(form, context, prior, cancellationToken);

    private async Task<TokenGrant> ExchangeCoreInternalAsync(
        Dictionary<string, string> form,
        ClientContext context,
        TokenGrant? prior,
        CancellationToken cancellationToken)
    {
        Uri tokenEndpoint = _tokenEndpoint ?? await DiscoverEndpointAsync(cancellationToken).ConfigureAwait(false);
        _tokenEndpoint = tokenEndpoint;
        if (_options.ClientId is not null)
        {
            form.Add("client_id", _options.ClientId);
        }

        if (prior is null)
        {
            if (_options.Audience is not null)
            {
                form.Add("audience", _options.Audience);
            }
            if (_options.Scope is not null)
            {
                form.Add("scope", _options.Scope);
            }
        }

        using var request = new HttpRequestMessage(HttpMethod.Post, tokenEndpoint)
        {
            Content = new FormUrlEncodedContent(form),
        };
        using HttpResponseMessage response = await _sdk.SendAsync(request, cancellationToken).ConfigureAwait(false);
        if (response.Headers.Date is DateTimeOffset serverTime)
        {
            context.Observe(serverTime);
        }
        if (response.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden)
        {
            throw new AuthenticationException("CAS rejected the token grant.");
        }
        if (response.StatusCode == HttpStatusCode.BadRequest)
        {
            ErrorResponse? error = await TryReadErrorAsync(response, cancellationToken).ConfigureAwait(false);
            if (error?.Error is "invalid_grant" or "invalid_client")
            {
                throw new AuthenticationException("CAS rejected the token grant.");
            }
        }

        response.EnsureSuccessStatusCode();
        TokenResponse payload = await response.Content.ReadFromJsonAsync(OidcJsonContext.Default.TokenResponse, cancellationToken).ConfigureAwait(false)
            ?? throw new JsonException("CAS did not return a bearer access token.");
        if (string.IsNullOrWhiteSpace(payload.AccessToken) || (payload.HasTokenType
            && !string.Equals(payload.TokenType, "Bearer", StringComparison.OrdinalIgnoreCase)))
        {
            throw new JsonException("CAS did not return a bearer access token.");
        }

        if (payload.HasExpiresIn && payload.ExpiresIn is null)
        {
            throw new JsonException("Invalid token lifetime.");
        }
        var seconds = payload.HasExpiresIn ? payload.ExpiresIn!.Value : 3600;
        DateTimeOffset now = context.UtcNow;
        if (seconds <= 0 || seconds > (DateTimeOffset.MaxValue - now).TotalSeconds)
        {
            throw new JsonException("Invalid token lifetime.");
        }

        return new TokenGrant(new AccessToken(payload.AccessToken, now.AddSeconds(seconds)) { Lifetime = TimeSpan.FromSeconds(seconds) })
        {
            RefreshToken = payload.HasRefreshToken ? payload.RefreshToken : prior?.RefreshToken,
            IdToken = payload.HasIdToken ? payload.IdToken : prior?.IdToken,
            Scopes = payload.HasScope
                ? payload.Scope?.Split(' ', StringSplitOptions.RemoveEmptyEntries) ?? []
                : prior?.Scopes ?? [],
        };
    }

    private async Task<Uri> DiscoverEndpointAsync(CancellationToken cancellationToken)
    {
        var url = new Uri(Issuer.AbsoluteUri.TrimEnd('/') + "/.well-known/openid-configuration");
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        using HttpResponseMessage response = await _sdk.SendAsync(request, cancellationToken).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        DiscoveryMetadata metadata = await response.Content.ReadFromJsonAsync(OidcJsonContext.Default.DiscoveryMetadata, cancellationToken).ConfigureAwait(false)
            ?? throw new JsonException("Missing discovery metadata.");
        if (string.IsNullOrEmpty(metadata.Issuer))
        {
            throw new JsonException("Missing discovery issuer.");
        }
        if (!string.Equals(metadata.Issuer, Issuer.OriginalString, StringComparison.Ordinal))
        {
            throw new AuthenticationException("The discovery issuer does not match the configured issuer.");
        }
        if (string.IsNullOrWhiteSpace(metadata.TokenEndpoint) || !Uri.TryCreate(metadata.TokenEndpoint, UriKind.Absolute, out Uri? tokenEndpoint))
        {
            throw new JsonException("Missing or invalid token endpoint.");
        }

        return ValidateEndpoint(tokenEndpoint);
    }

    private static async Task<ErrorResponse?> TryReadErrorAsync(HttpResponseMessage response, CancellationToken cancellationToken)
    {
        if (response.Content.Headers.ContentType?.MediaType is string mediaType &&
            !mediaType.Equals("application/json", StringComparison.OrdinalIgnoreCase) &&
            !mediaType.Equals("application/problem+json", StringComparison.OrdinalIgnoreCase))
        {
            return null;
        }

        try
        {
            return await response.Content.ReadFromJsonAsync(OidcJsonContext.Default.ErrorResponse, cancellationToken).ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is JsonException or NotSupportedException)
        {
            return null;
        }
    }

    internal sealed class TokenResponse
    {
        private string? _tokenType;
        private long? _expiresIn;
        private string? _refreshToken;
        private string? _idToken;
        private string? _scope;

        [JsonPropertyName("access_token")]
        public string? AccessToken { get; set; }

        [JsonPropertyName("token_type")]
        public string? TokenType { get => _tokenType; set { _tokenType = value; HasTokenType = true; } }

        [JsonPropertyName("expires_in")]
        public long? ExpiresIn { get => _expiresIn; set { _expiresIn = value; HasExpiresIn = true; } }

        [JsonPropertyName("refresh_token")]
        public string? RefreshToken { get => _refreshToken; set { _refreshToken = value; HasRefreshToken = true; } }

        [JsonPropertyName("id_token")]
        public string? IdToken { get => _idToken; set { _idToken = value; HasIdToken = true; } }

        [JsonPropertyName("scope")]
        public string? Scope { get => _scope; set { _scope = value; HasScope = true; } }

        [JsonIgnore]
        public bool HasTokenType { get; private set; }

        [JsonIgnore]
        public bool HasExpiresIn { get; private set; }

        [JsonIgnore]
        public bool HasRefreshToken { get; private set; }

        [JsonIgnore]
        public bool HasIdToken { get; private set; }

        [JsonIgnore]
        public bool HasScope { get; private set; }
    }

    internal sealed class DiscoveryMetadata
    {
        [JsonPropertyName("issuer")]
        public string? Issuer { get; init; }

        [JsonPropertyName("token_endpoint")]
        public string? TokenEndpoint { get; init; }
    }

    internal sealed class ErrorResponse
    {
        [JsonPropertyName("error")]
        public string? Error { get; init; }
    }
}
