using System;
using System.Buffers;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Kiota.Abstractions;
using Microsoft.Kiota.Abstractions.Authentication;
using Microsoft.Kiota.Abstractions.Serialization;
using Microsoft.Kiota.Http.HttpClientLibrary;
using Microsoft.Kiota.Http.HttpClientLibrary.Extensions;

namespace OneNexus.Sdk.Core;

internal static class ServiceTransport
{
    private const string IdempotencyKeyHeader = "X-Nx1-Idempotency-Key";

    private static readonly SearchValues<char> IdempotencyKeyChars =
        SearchValues.Create("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_-.");

    internal static HttpClientRequestAdapter CreateAdapter(
        OneNexusSdk sdk,
        Uri baseUrl,
        IAccessTokenCredential? credentials,
        bool allowInsecureHttp = false,
        bool publicSeamDefaults = false,
        IParseNodeFactory? parseNodeFactory = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        sdk.ThrowIfDisposed();
        var effectiveAllowInsecure = allowInsecureHttp || sdk.Endpoints.AllowsInsecure(baseUrl);
        Uri validatedBaseUrl = OidcClient.ValidateServiceEndpoint(baseUrl, nameof(baseUrl), effectiveAllowInsecure);

        // Pure managed pipeline delegating all network I/O to sdk's shared HttpClient; holds no sockets or unmanaged handles.
        var handler = new Handler(sdk, validatedBaseUrl, credentials, effectiveAllowInsecure, publicSeamDefaults);
        var pipeline = new HttpClient(new ProblemHandler(sdk) { InnerHandler = handler })
        {
            Timeout = Timeout.InfiniteTimeSpan,
        };
        return new HttpClientRequestAdapter(new AnonymousAuthenticationProvider(), parseNodeFactory: parseNodeFactory, httpClient: pipeline)
        {
            BaseUrl = validatedBaseUrl.AbsoluteUri.TrimEnd('/'),
        };
    }

    internal static Action<RequestConfiguration<DefaultQueryParameters>> WithIdempotencyKey(string? idempotencyKey)
    {
        var key = idempotencyKey ?? Guid.NewGuid().ToString("D");
        if (key.Length is < 16 or > 128 || key.AsSpan().ContainsAnyExcept(IdempotencyKeyChars))
        {
            throw new ArgumentException("Expected 16–128 ASCII letters, digits, underscores, dots or hyphens.", nameof(idempotencyKey));
        }
        return configuration => configuration.Headers.Add(IdempotencyKeyHeader, key);
    }

    internal static async Task<T> RequiredAsync<T>(Task<T?> operation) where T : class =>
        await operation.ConfigureAwait(false) ?? throw new InvalidDataException("The service returned an empty response for a typed operation.");

    internal sealed class TokenRoute : IRequestOption
    {
        internal TokenRoute(Func<string, Uri> selectOrigin) => SelectOrigin = selectOrigin;

        internal Func<string, Uri> SelectOrigin { get; }
    }

    internal sealed class RequestPolicy : IRequestOption
    {
        internal static RequestPolicy Anonymous { get; } = new RequestPolicy { UseClientCredentials = false };
        internal static RequestPolicy NoRetries { get; } = new RequestPolicy { AllowRetries = false };
        internal static RequestPolicy AnonymousNoRetries { get; } = new RequestPolicy { UseClientCredentials = false, AllowRetries = false };

        internal bool UseClientCredentials { get; init; } = true;
        internal bool AllowRetries { get; init; } = true;
    }

    private sealed class ProblemHandler : DelegatingHandler
    {
        private readonly OneNexusSdk _sdk;

        internal ProblemHandler(OneNexusSdk sdk) => _sdk = sdk;

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            _sdk.ThrowIfDisposed();
            using OneNexusSdk.TimeoutScope? timeout = _sdk.CreateTimeoutScope(cancellationToken);
            CancellationToken effectiveCt = timeout?.Token ?? cancellationToken;
            try
            {
                HttpResponseMessage response = await base.SendAsync(request, effectiveCt).ConfigureAwait(false);
                if (response.IsSuccessStatusCode)
                {
                    return response;
                }
                try
                {
                    await PlatformException.ThrowIfFailedAsync(response, effectiveCt).ConfigureAwait(false);
                    return response;
                }
                catch
                {
                    response.Dispose();
                    throw;
                }
            }
            catch (OperationCanceledException ex) when (timeout?.IsTimedOut == true)
            {
                throw _sdk.CreateTimeoutException(ex);
            }
        }
    }

    private sealed class Handler : HttpMessageHandler
    {
        private readonly OneNexusSdk _sdk;
        private readonly Uri _baseUrl;
        private readonly IAccessTokenCredential? _credentials;
        private readonly bool _allowInsecureHttp;
        private readonly bool _publicSeamDefaults;

        internal Handler(
            OneNexusSdk sdk,
            Uri baseUrl,
            IAccessTokenCredential? credentials,
            bool allowInsecureHttp,
            bool publicSeamDefaults)
        {
            _sdk = sdk;
            _baseUrl = baseUrl;
            _credentials = credentials;
            _allowInsecureHttp = allowInsecureHttp;
            _publicSeamDefaults = publicSeamDefaults;
        }

        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
        {
            Uri uri = request.RequestUri ?? throw new InvalidOperationException("Missing generated request URI.");
            TokenRoute? route = request.GetRequestOption<TokenRoute>();
            RequestPolicy? policy = request.GetRequestOption<RequestPolicy>();
            var useClientCredentials = policy?.UseClientCredentials ?? (!_publicSeamDefaults || _credentials is not null);
            var allowRetries = policy?.AllowRetries ?? (!_publicSeamDefaults || IsRetrySafeRequest(request));
            var maxRetries = allowRetries ? _sdk.MaxRetries : 0;
            AccessToken? fixedToken = null;
            if (route is not null)
            {
                fixedToken = await GetTokenAsync(cancellationToken).ConfigureAwait(false);
                uri = new Uri(route.SelectOrigin(fixedToken.Value), uri.PathAndQuery);
            }

            // Validate the effective request URI before attaching bearer credentials or transmitting.
            OidcClient.ValidateEndpoint(uri, nameof(request), _allowInsecureHttp);
            if (route is null && useClientCredentials
                && Uri.Compare(uri, _baseUrl, UriComponents.SchemeAndServer, UriFormat.UriEscaped, StringComparison.OrdinalIgnoreCase) != 0)
            {
                throw new InvalidOperationException("Refusing to send bearer credentials to an origin different from the client base URL.");
            }

            // Kiota serializes once. Each HTTP attempt owns a fresh message with the same body and operation headers.
            var body = request.Content is null ? null : await request.Content.ReadAsByteArrayAsync(cancellationToken).ConfigureAwait(false);
            AccessToken? nextToken = fixedToken;
            var retriedUnauthorized = false;
            for (var attempt = 0; ; attempt++)
            {
                AccessToken? token = nextToken;
                if (token is null && useClientCredentials)
                {
                    token = await GetTokenAsync(cancellationToken).ConfigureAwait(false);
                }
                nextToken = fixedToken;
                using HttpRequestMessage outgoing = CreateAttempt(request, uri, body, token);
                HttpResponseMessage response;
                try
                {
                    response = await _sdk.SendCoreAsync(outgoing, cancellationToken).ConfigureAwait(false);
                }
                catch (HttpRequestException ex) when (attempt < maxRetries && ex.StatusCode is null)
                {
                    await Task.Delay(Backoff(attempt), _sdk.Context.Clock, cancellationToken).ConfigureAwait(false);
                    continue;
                }
                // Only retry TaskCanceledException(TimeoutException) on SDK-owned SocketsHttpHandler where HttpClient.Timeout is
                // infinite, so this can only come from ConnectTimeout before request transmission — never a caller HttpClient.Timeout.
                catch (TaskCanceledException ex) when (attempt < maxRetries && _sdk.OwnsHttpClient && !cancellationToken.IsCancellationRequested && ex.InnerException is TimeoutException)
                {
                    await Task.Delay(Backoff(attempt), _sdk.Context.Clock, cancellationToken).ConfigureAwait(false);
                    continue;
                }

                if (!_publicSeamDefaults || _sdk.IsKnownServiceOrigin(uri))
                {
                    _sdk.ObserveResponseDate(response);
                }
                if (response.StatusCode == HttpStatusCode.Unauthorized && token is not null)
                {
                    // Report every refusal, retried or not. The credential drops only its own cached token, so routed tokens are safe to report.
                    _credentials?.Invalidate(token);
                }
                if (response.IsSuccessStatusCode || attempt >= maxRetries)
                {
                    return response;
                }

                if (response.StatusCode == HttpStatusCode.Unauthorized && token is not null && route is null && !retriedUnauthorized)
                {
                    // One 401 retry per call: a second refusal is returned, even if the credential would mint again.
                    retriedUnauthorized = true;
                    AccessToken replacement;
                    try
                    {
                        replacement = await GetTokenAsync(cancellationToken).ConfigureAwait(false);
                    }
                    catch
                    {
                        response.Dispose();
                        throw;
                    }
                    if (string.Equals(replacement.Value, token.Value, StringComparison.Ordinal))
                    {
                        return response;
                    }
                    response.Dispose();
                    nextToken = replacement;
                    continue;
                }
                if ((int)response.StatusCode is not (408 or 429 or 500 or 502 or 503 or 504))
                {
                    return response;
                }

                RetryConditionHeaderValue? after = response.Headers.RetryAfter;
                TimeSpan delay = after?.Delta ?? (after?.Date - _sdk.Context.UtcNow) ?? Backoff(attempt);
                if (delay > _sdk.MaxRetryDelay)
                {
                    return response;
                }
                response.Dispose();
                if (delay > TimeSpan.Zero)
                {
                    await Task.Delay(delay, _sdk.Context.Clock, cancellationToken).ConfigureAwait(false);
                }
            }
        }

        private static bool IsRetrySafeRequest(HttpRequestMessage request) =>
            request.Method == HttpMethod.Get
            || request.Method == HttpMethod.Head
            || request.Method == HttpMethod.Options
            || request.Method == HttpMethod.Put
            || request.Method == HttpMethod.Delete
            || request.Headers.NonValidated.Contains(IdempotencyKeyHeader);

        private ValueTask<AccessToken> GetTokenAsync(CancellationToken cancellationToken) =>
            (_credentials ?? throw new InvalidOperationException("This operation requires CAS credentials. Supply them when constructing the client."))
                .GetTokenAsync(_sdk.Context, cancellationToken);

        private static HttpRequestMessage CreateAttempt(HttpRequestMessage template, Uri uri, byte[]? body, AccessToken? token)
        {
            var message = new HttpRequestMessage(template.Method, uri);
            CopyHeaders(template.Headers, message.Headers);
            if (token is not null)
            {
                message.Headers.Authorization = token.AuthorizationHeader;
            }
            if (body is not null && template.Content is not null)
            {
                message.Content = new ByteArrayContent(body);
                CopyHeaders(template.Content.Headers, message.Content.Headers);
            }
            return message;
        }

        private static void CopyHeaders(HttpHeaders source, HttpHeaders destination)
        {
            foreach (KeyValuePair<string, HeaderStringValues> header in source.NonValidated)
            {
                if (header.Value.Count == 1)
                {
                    destination.TryAddWithoutValidation(header.Key, header.Value.ToString());
                }
                else
                {
                    destination.TryAddWithoutValidation(header.Key, header.Value);
                }
            }
        }

        private TimeSpan Backoff(int attempt)
        {
            var milliseconds = Random.Shared.NextDouble() * 300 * Math.Pow(2, Math.Min(attempt, 30));
            return TimeSpan.FromMilliseconds(Math.Min(milliseconds, _sdk.MaxRetryDelay.TotalMilliseconds));
        }
    }
}
