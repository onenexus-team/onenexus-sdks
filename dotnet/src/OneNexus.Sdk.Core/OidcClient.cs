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

    internal static Uri ValidateEndpoint(Uri uri, [CallerArgumentExpression(nameof(uri))] string? paramName = null)
    {
        ArgumentNullException.ThrowIfNull(uri, paramName);
        if (!uri.IsAbsoluteUri || (uri.Scheme != Uri.UriSchemeHttps && !(uri.IsLoopback && uri.Scheme == Uri.UriSchemeHttp))
            || uri.UserInfo.Length != 0 || uri.Fragment.Length != 0)
        {
            throw new ArgumentException("Use an absolute HTTPS endpoint or a loopback HTTP endpoint.", paramName);
        }

        return uri;
    }

    internal static Uri ValidateServiceEndpoint(Uri uri, [CallerArgumentExpression(nameof(uri))] string? paramName = null)
    {
        ValidateEndpoint(uri, paramName);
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
            TokenResponse payload = await response.Content.ReadFromJsonAsync(SdkJsonContext.Default.TokenResponse, cancellationToken).ConfigureAwait(false)
                ?? throw new JsonException("CAS did not return a bearer access token.");
            if (string.IsNullOrWhiteSpace(payload.AccessToken) || (payload.TokenType is not null
                && !string.Equals(payload.TokenType, "Bearer", StringComparison.OrdinalIgnoreCase)))
            {
                throw new JsonException("CAS did not return a bearer access token.");
            }

            var seconds = payload.ExpiresIn ?? 3600;
            DateTimeOffset now = context.UtcNow;
            if (seconds <= 0 || seconds > (DateTimeOffset.MaxValue - now).TotalSeconds)
            {
                throw new JsonException("Invalid token lifetime.");
            }

            return new TokenGrant(new AccessToken(payload.AccessToken, now.AddSeconds(seconds)) { Lifetime = TimeSpan.FromSeconds(seconds) })
            {
                RefreshToken = payload.RefreshToken ?? prior?.RefreshToken,
                IdToken = payload.IdToken ?? prior?.IdToken,
                Scopes = payload.Scope is not null
                    ? payload.Scope.Split(' ', StringSplitOptions.RemoveEmptyEntries)
                    : prior?.Scopes ?? [],
            };
        }
        catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
        {
            throw _sdk.CreateTimeoutException(ex);
        }
    }

    private async Task<Uri> DiscoverEndpointAsync(CancellationToken cancellationToken)
    {
        var url = new Uri(Issuer.AbsoluteUri.TrimEnd('/') + "/.well-known/openid-configuration");
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        using HttpResponseMessage response = await _sdk.SendAsync(request, cancellationToken).ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        DiscoveryMetadata metadata = await response.Content.ReadFromJsonAsync(SdkJsonContext.Default.DiscoveryMetadata, cancellationToken).ConfigureAwait(false)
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
            return await response.Content.ReadFromJsonAsync(SdkJsonContext.Default.ErrorResponse, cancellationToken).ConfigureAwait(false);
        }
        catch (Exception ex) when (ex is JsonException or NotSupportedException)
        {
            return null;
        }
    }

    internal sealed class TokenResponse
    {
        [JsonPropertyName("access_token")]
        public string? AccessToken { get; init; }

        [JsonPropertyName("token_type")]
        public string? TokenType { get; init; }

        [JsonPropertyName("expires_in")]
        [JsonNumberHandling(JsonNumberHandling.Strict)]
        public long? ExpiresIn { get; init; }

        [JsonPropertyName("refresh_token")]
        public string? RefreshToken { get; init; }

        [JsonPropertyName("id_token")]
        public string? IdToken { get; init; }

        [JsonPropertyName("scope")]
        public string? Scope { get; init; }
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
