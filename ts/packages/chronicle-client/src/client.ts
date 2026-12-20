import {
    ClientBase,
    paginateByCursor,
    type PlatformRequestOptions,
    type ServiceClientOptions,
} from '@onenexus-team/sdk-core';

import {
    createChronicleGeneratedClient,
    type ChronicleGeneratedClient,
} from './generated/chronicleGeneratedClient.js';
import type {
    AuditEventDetailResponse as GeneratedAuditEventDetailResponse,
    AuditEventSummaryResponse,
    GetAuditEventRequest,
    ListAuditEventsRequest,
    ListAuditEventsResponse,
} from './generated/public-models.js';
import { type AuditEventDetailResponse, mapAuditEventDetailResponse } from './json-models.js';

/** Service catalog key used to resolve the Chronicle endpoint when `baseUrl` is omitted. */
export const CHRONICLE_SERVICE_NAME = 'chronicle';

/** Default global Chronicle endpoint used when no override or catalog entry is configured. */
export const DEFAULT_CHRONICLE_ENDPOINT = 'https://chronicle.onenexus.cloud';

/**
 * Construction-time configuration for {@link ChronicleClient}.
 *
 * `baseUrl` is the Chronicle service origin — either global (e.g.
 * `https://chronicle.onenexus.cloud`) or regional (e.g.
 * `https://chronicle.ric1.onenexus.cloud`). The client appends `/api/...`
 * paths against it at request time. To query multiple Chronicle locations,
 * construct one `ChronicleClient` per origin sharing the same `OneNexusSdk`
 * and `Credentials`.
 */
export type ChronicleClientConfig = ServiceClientOptions;

/** Per-call options accepted by every {@link ChronicleClient} method. */
export type ChronicleRequestOptions = PlatformRequestOptions;

/**
 * Typed client for the OneNexus Chronicle Customer Audit History API (`/api/*`).
 *
 * Both operations are tenant-scoped exclusively from the caller's validated
 * bearer access token and authorized via CAS (`Chronicle::ListAuditEvents` /
 * `Chronicle::GetAuditEvent`).
 */
export class ChronicleClient extends ClientBase {
    /** Service catalog key used to resolve the Chronicle endpoint when `baseUrl` is omitted. */
    static readonly serviceName = CHRONICLE_SERVICE_NAME;
    /** Default global Chronicle endpoint used when no override or catalog entry is configured. */
    static readonly defaultEndpoint = DEFAULT_CHRONICLE_ENDPOINT;

    private readonly api: ChronicleGeneratedClient;

    constructor(config: ChronicleClientConfig) {
        super(config, {
            name: ChronicleClient.serviceName,
            defaultEndpoint: ChronicleClient.defaultEndpoint,
        });
        this.api = createChronicleGeneratedClient(this.adapter);
    }

    /**
     * Lists one page of audit event summaries for the caller's tenant within
     * the bounded UTC time range `[from, to)`.
     *
     * Both `from` and `to` must be valid UTC ISO-8601 timestamps with
     * `from < to` spanning at most 90 days. Providing `action` requires
     * `service`. Pass the previous response's `nextCursor` unchanged to read
     * subsequent pages.
     *
     * @see POST /api/ListAuditEvents
     */
    listAuditEvents = async (
        req: ListAuditEventsRequest,
        options?: ChronicleRequestOptions,
    ): Promise<ListAuditEventsResponse> => {
        const response = await this.required<ListAuditEventsResponse>(
            this.api.api.listAuditEvents.post(req, this.requestConfig(options)),
        );
        if (!Array.isArray(response.items)) {
            throw new Error(
                'Chronicle ListAuditEvents returned a response without an items array.',
            );
        }
        return response;
    };

    /**
     * Iterates every audit event summary matching `req` across all pages.
     *
     * Always starts from the first page (ignoring any `cursor` property on
     * `req`) and follows `nextCursor` until the server returns `null`.
     */
    listAllAuditEvents = (
        req: Omit<ListAuditEventsRequest, 'cursor'>,
        options?: ChronicleRequestOptions,
    ): AsyncIterableIterator<AuditEventSummaryResponse> =>
        paginateByCursor<
            ListAuditEventsRequest,
            ListAuditEventsResponse,
            AuditEventSummaryResponse
        >({
            request: req,
            setCursor: (copy, cursor) => {
                if (cursor === undefined) {
                    delete copy.cursor;
                } else {
                    copy.cursor = cursor;
                }
            },
            readPage: (pageReq) => this.listAuditEvents(pageReq, options),
            items: (page) => page.items,
            nextCursor: (page) => page.nextCursor,
        });

    /**
     * Retrieves the full customer-visible detail envelope and JSON payload for
     * a single audit event in the caller's tenant.
     *
     * @see POST /api/GetAuditEvent
     */
    getAuditEvent = async (
        req: GetAuditEventRequest,
        options?: ChronicleRequestOptions,
    ): Promise<AuditEventDetailResponse> =>
        mapAuditEventDetailResponse(
            await this.required<GeneratedAuditEventDetailResponse>(
                this.api.api.getAuditEvent.post(req, this.requestConfig(options)),
            ),
        );
}
