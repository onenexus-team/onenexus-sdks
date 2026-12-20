using System;
using System.Collections.Generic;
using System.IO;
using System.Threading;
using System.Threading.Tasks;
using OneNexus.Sdk.Chronicle.Models;
using OneNexus.Sdk.Core;

namespace OneNexus.Sdk.Chronicle;

/// <summary>Typed operations for the OneNexus Chronicle Customer Audit History API.</summary>
public sealed class ChronicleClient
{
    /// <summary>Service catalog key used to resolve the Chronicle API endpoint.</summary>
    public const string ServiceName = "chronicle";

    /// <summary>Default global Chronicle API endpoint used when no override or catalog entry is configured.</summary>
    public static Uri DefaultEndpoint { get; } = new Uri("https://chronicle.onenexus.cloud");

    // The largest pageSize accepted by POST /api/ListAuditEvents.
    private const int MaxPageSize = 100;

    private readonly ChronicleGeneratedClient _api;

    /// <summary>Connects to a Chronicle deployment through a shared <see cref="OneNexusSdk"/> instance.</summary>
    public ChronicleClient(OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentNullException.ThrowIfNull(credentials);
        Uri endpoint = sdk.ResolveServiceEndpoint(ServiceName, baseUrl, DefaultEndpoint, paramName: nameof(baseUrl));
        _api = new ChronicleGeneratedClient(ServiceTransport.CreateAdapter(
            sdk,
            endpoint,
            credentials,
            parseNodeFactory: StrictJsonParseNodeFactory.Instance));
    }

    /// <summary>Lists one page of audit event summaries for the caller's tenant within the bounded UTC range <c>[From, To)</c>.</summary>
    public async Task<ListAuditEventsResponse> ListAuditEventsAsync(ListAuditEventsRequest request, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        ListAuditEventsResponse response = await ServiceTransport.RequiredAsync(
            _api.Api.ListAuditEvents.PostAsync(request, cancellationToken: cancellationToken)).ConfigureAwait(false);
        if (response.Items is null)
        {
            throw new InvalidDataException("Chronicle ListAuditEvents returned a response without an items array.");
        }
        return response;
    }

    /// <summary>Lists every audit event summary matching <paramref name="request"/> across all pages.</summary>
    /// <remarks>
    /// All filters on <paramref name="request"/> apply to every page without mutating <paramref name="request"/>.
    /// Any initial <c>Cursor</c> is ignored on the first page; when <c>PageSize</c> is omitted, pages request up to 100 items.
    /// </remarks>
    public IAsyncEnumerable<AuditEventSummaryResponse> ListAllAuditEventsAsync(ListAuditEventsRequest request, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        return Paging.ByCursorAsync(
            request,
            ListAuditEventsRequest.CreateFromDiscriminatorValue,
            static (page, cursor) =>
            {
                page.PageSize ??= MaxPageSize;
                page.Cursor = cursor;
            },
            ListAuditEventsAsync,
            static page => page.Items,
            static page => page.NextCursor,
            cancellationToken);
    }

    /// <summary>Retrieves the full customer-visible audit event envelope and JSON payload for one event.</summary>
    public async Task<AuditEventDetailResponse> GetAuditEventAsync(GetAuditEventRequest request, CancellationToken cancellationToken = default)
    {
        ArgumentNullException.ThrowIfNull(request);
        AuditEventDetailResponse response = await ServiceTransport.RequiredAsync(
            _api.Api.GetAuditEvent.PostAsync(request, cancellationToken: cancellationToken)).ConfigureAwait(false);
        if (response.Payload is null)
        {
            throw new InvalidDataException("Chronicle GetAuditEvent returned a response without a payload object.");
        }
        return response;
    }
}
