using System;
using System.Buffers;
using System.Buffers.Text;
using System.Text.Json;

namespace OneNexus.Sdk.Cas;

/// <summary>Validates the issuer used to route an AssumeS3Role request.</summary>
internal static class CasRouting
{
    private const int StackPayloadLimit = 1024;

    private static readonly SearchValues<char> RegionChars =
        SearchValues.Create("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-");

    /// <summary>Selects the global origin or a single regional auth host on the same scheme, domain and port.</summary>
    internal static Uri ResolveAssumeS3RoleBaseUrl(Uri globalBaseUrl, string accessToken)
    {
        ArgumentNullException.ThrowIfNull(globalBaseUrl);
        ArgumentException.ThrowIfNullOrWhiteSpace(accessToken);
        if (!IsOrigin(globalBaseUrl) || !globalBaseUrl.IdnHost.StartsWith("auth.", StringComparison.Ordinal)
            || globalBaseUrl.IdnHost.Length <= 5)
        {
            throw new ArgumentException("Configure the global auth.<domain> origin.", nameof(globalBaseUrl));
        }

        ReadOnlySpan<char> tokenSpan = accessToken.AsSpan();
        var firstDot = tokenSpan.IndexOf('.');
        if (firstDot < 0)
        {
            return globalBaseUrl;
        }
        ReadOnlySpan<char> rest = tokenSpan[(firstDot + 1)..];
        var secondDot = rest.IndexOf('.');
        if (secondDot < 0 || rest[(secondDot + 1)..].Contains('.'))
        {
            return globalBaseUrl;
        }

        ReadOnlySpan<char> payloadChars = rest[..secondDot];
        var maxBytes = Base64Url.GetMaxDecodedLength(payloadChars.Length);
        byte[]? rented = maxBytes > StackPayloadLimit ? ArrayPool<byte>.Shared.Rent(maxBytes) : null;
        try
        {
            Span<byte> buffer = rented is not null ? rented.AsSpan(0, maxBytes) : stackalloc byte[StackPayloadLimit];
            if (Base64Url.DecodeFromChars(payloadChars, buffer, out _, out var bytesWritten) != OperationStatus.Done
                || !TryReadIssuer(buffer[..bytesWritten], out var isObject, out string? issuerValue))
            {
                return globalBaseUrl;
            }
            if (!isObject)
            {
                return globalBaseUrl;
            }
            if (issuerValue is null || !Uri.TryCreate(issuerValue, UriKind.Absolute, out Uri? issuer) || !IsOrigin(issuer))
            {
                throw new ArgumentException("The CAS token has an invalid issuer.", nameof(accessToken));
            }

            if (issuer == globalBaseUrl)
            {
                return globalBaseUrl;
            }

            ReadOnlySpan<char> host = issuer.IdnHost.AsSpan();
            ReadOnlySpan<char> suffix = globalBaseUrl.IdnHost.AsSpan(4);
            if (issuer.Scheme == globalBaseUrl.Scheme && issuer.Port == globalBaseUrl.Port
                && host.StartsWith("auth.", StringComparison.Ordinal)
                && host.Length > 5 + suffix.Length && host.EndsWith(suffix, StringComparison.Ordinal))
            {
                ReadOnlySpan<char> region = host[5..^suffix.Length];
                if (region[0] != '-' && region[^1] != '-' && !region.ContainsAnyExcept(RegionChars))
                {
                    return issuer;
                }
            }
            throw new ArgumentException("The CAS token issuer is outside the configured regional origins.", nameof(accessToken));
        }
        finally
        {
            if (rented is not null)
            {
                ArrayPool<byte>.Shared.Return(rented, clearArray: true);
            }
        }
    }

    private static bool TryReadIssuer(ReadOnlySpan<byte> utf8Json, out bool isObject, out string? issuer)
    {
        isObject = false;
        issuer = null;
        try
        {
            var reader = new Utf8JsonReader(utf8Json);
            if (!reader.Read())
            {
                return false;
            }
            if (reader.TokenType != JsonTokenType.StartObject)
            {
                reader.Skip();
                return !reader.Read();
            }

            isObject = true;
            while (reader.Read() && reader.TokenType != JsonTokenType.EndObject)
            {
                if (reader.TokenType != JsonTokenType.PropertyName)
                {
                    return false;
                }
                var isIssuer = reader.ValueTextEquals("iss"u8);
                if (!reader.Read())
                {
                    return false;
                }
                if (isIssuer)
                {
                    issuer = reader.TokenType == JsonTokenType.String ? reader.GetString() : null;
                    if (reader.TokenType is JsonTokenType.StartObject or JsonTokenType.StartArray)
                    {
                        reader.Skip();
                    }
                }
                else
                {
                    reader.Skip();
                }
            }

            return reader.TokenType == JsonTokenType.EndObject && !reader.Read();
        }
        catch (JsonException)
        {
            return false;
        }
    }

    private static bool IsOrigin(Uri uri) => uri.IsAbsoluteUri && uri.Scheme is "http" or "https"
        && uri.AbsolutePath == "/" && uri.UserInfo.Length == 0 && uri.Query.Length == 0 && uri.Fragment.Length == 0;
}
