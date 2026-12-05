using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.Diagnostics.CodeAnalysis;

namespace OneNexus.Sdk.Core;

/// <summary>An immutable map of OneNexus service names to base endpoint URIs.</summary>
public sealed class ServiceCatalog
{
    private readonly Dictionary<string, Uri> _endpoints;
    private readonly HashSet<string> _insecureServices;

    private ServiceCatalog(Dictionary<string, Uri> endpoints, HashSet<string> insecureServices)
    {
        _endpoints = endpoints;
        _insecureServices = insecureServices;
        Endpoints = new ReadOnlyDictionary<string, Uri>(_endpoints);
    }

    /// <summary>An empty catalog with no configured service overrides.</summary>
    public static ServiceCatalog Empty { get; } = new ServiceCatalog(
        new Dictionary<string, Uri>(StringComparer.OrdinalIgnoreCase),
        new HashSet<string>(StringComparer.OrdinalIgnoreCase));

    /// <summary>The configured service endpoints indexed by case-insensitive service name.</summary>
    public IReadOnlyDictionary<string, Uri> Endpoints { get; }

    /// <summary>Starts building a custom service endpoint catalog.</summary>
    public static ServiceCatalog Create() => Empty;

    /// <summary>Returns a new catalog with the given service mapped to <paramref name="endpoint"/>.</summary>
    public ServiceCatalog With(string serviceName, Uri endpoint) =>
        With(serviceName, endpoint, allowInsecureHttp: false);

    /// <summary>
    /// Returns a new catalog with the given service mapped to <paramref name="endpoint"/>.
    /// Set <paramref name="allowInsecureHttp"/> to <see langword="true"/> only for trusted in-cluster HTTP endpoints.
    /// </summary>
    public ServiceCatalog With(string serviceName, Uri endpoint, bool allowInsecureHttp)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(serviceName);
        Uri validated = OidcClient.ValidateServiceEndpoint(endpoint, nameof(endpoint), allowInsecureHttp);
        var copy = new Dictionary<string, Uri>(_endpoints, StringComparer.OrdinalIgnoreCase)
        {
            [serviceName] = validated,
        };
        var insecureCopy = new HashSet<string>(_insecureServices, StringComparer.OrdinalIgnoreCase);
        if (allowInsecureHttp && validated.Scheme == Uri.UriSchemeHttp && !validated.IsLoopback)
        {
            insecureCopy.Add(serviceName);
        }
        else
        {
            insecureCopy.Remove(serviceName);
        }

        return new ServiceCatalog(copy, insecureCopy);
    }

    /// <summary>Looks up a configured endpoint for <paramref name="serviceName"/>.</summary>
    public bool TryGetEndpoint(string serviceName, [NotNullWhen(true)] out Uri? endpoint)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(serviceName);
        return _endpoints.TryGetValue(serviceName, out endpoint);
    }

    internal bool AllowsInsecure(Uri uri)
    {
        if (_insecureServices.Count == 0 || !uri.IsAbsoluteUri)
        {
            return false;
        }

        foreach (var serviceName in _insecureServices)
        {
            if (_endpoints.TryGetValue(serviceName, out Uri? configured)
                && Uri.Compare(configured, uri, UriComponents.SchemeAndServer, UriFormat.UriEscaped, StringComparison.OrdinalIgnoreCase) == 0)
            {
                return true;
            }
        }

        return false;
    }

    internal bool ContainsOrigin(Uri uri)
    {
        if (_endpoints.Count == 0 || !uri.IsAbsoluteUri)
        {
            return false;
        }

        foreach (Uri configured in _endpoints.Values)
        {
            if (Uri.Compare(configured, uri, UriComponents.SchemeAndServer, UriFormat.UriEscaped, StringComparison.OrdinalIgnoreCase) == 0)
            {
                return true;
            }
        }

        return false;
    }
}
