import {
    ForbiddenError,
    InvalidArgumentError,
    NotFoundError,
    OneNexusSdk,
    ServiceCatalog,
    TokenGrantCredentials,
    UnauthenticatedError,
    UnavailableError,
    type AccessToken,
    type ClientContext,
    type Credentials,
} from '@onenexus-team/sdk-core';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, describe, expect, expectTypeOf, it, vi } from 'vitest';

import {
    AuditEventOutcome,
    AuditEventOutcomeObject,
    CHRONICLE_SERVICE_NAME,
    ChronicleClient,
    DEFAULT_CHRONICLE_ENDPOINT,
    type AuditEventDetailResponse,
    type AuditEventPayload,
    type AuditEventSummaryResponse,
    type ListAuditEventsRequest,
} from '../src/index.js';

const BASE_URL = 'https://chronicle.test.invalid';
const REGIONAL_URL = 'https://chronicle.ric1.test.invalid';
const EVENT_ID_1 = '01a29220-1a64-7018-bda1-956cff45d659';
const EVENT_ID_2 = '01a29220-192f-766b-b50f-1a209e472468';
const WINDOW = { from: '2026-12-20T00:00:00Z', to: '2026-12-21T00:00:00Z' } as const;

const creds = (label = 'static'): Credentials =>
    new TokenGrantCredentials({
        token: {
            accessToken: `at-${label}`,
            tokenType: 'Bearer',
            expiresAt: new Date('2030-01-01T00:00:00Z'),
        },
    });

const makeClient = (baseUrl = BASE_URL, credentials = creds(), maxRetries = 0) =>
    new ChronicleClient({ baseUrl, credentials, sdk: new OneNexusSdk({ maxRetries }) });

const summaryFixture = (
    overrides?: Partial<AuditEventSummaryResponse>,
): AuditEventSummaryResponse => ({
    eventId: EVENT_ID_1,
    occurredAt: '2026-12-20T06:25:07.172421Z',
    service: 'CAS',
    region: 'global',
    actorUri: 'onenexus:user/u-1',
    action: 'RemoveRoleAssignment',
    resourceUri: 'onenexus:cas:global:tenant/t-1:role/AIOperator',
    outcome: AuditEventOutcome.Success,
    reasonCode: null,
    ...overrides,
});

const detailFixture = (
    overrides?: Partial<AuditEventDetailResponse>,
): AuditEventDetailResponse => ({
    ...summaryFixture(),
    receivedAt: '2026-12-20T07:03:11.004120Z',
    schemaVersion: 1,
    clientId: 'console-web',
    requestId: 'req-1',
    delegatedActors: ['onenexus:workload/tenant/t-1/agent-1'],
    payload: {},
    ...overrides,
});

const server = setupServer();
beforeAll(() => server.listen({ onUnhandledRequest: 'error' }));
afterEach(() => {
    vi.restoreAllMocks();
    server.resetHandlers();
});
afterAll(() => server.close());

describe('ChronicleClient', () => {
    it('listAuditEvents sends filters, preserves microsecond timestamps and nulls', async () => {
        let observedBody: unknown;
        let observedAuth: string | null = null;
        const wire = {
            items: [
                summaryFixture(),
                summaryFixture({
                    eventId: EVENT_ID_2,
                    actorUri: null,
                    resourceUri: null,
                    outcome: AuditEventOutcome.Denied,
                    reasonCode: 'permission_denied',
                }),
            ],
            nextCursor: 'opaque-1',
        };
        server.use(
            http.post(`${BASE_URL}/api/ListAuditEvents`, async ({ request }) => {
                observedAuth = request.headers.get('authorization');
                observedBody = await request.json();
                return HttpResponse.json(wire);
            }),
        );

        const req: ListAuditEventsRequest = {
            ...WINDOW,
            service: 'CAS',
            action: 'RemoveRoleAssignment',
            outcome: AuditEventOutcome.Success,
            requestId: 'req-123',
            pageSize: 25,
            cursor: 'prev',
        };
        const res = await makeClient(BASE_URL, creds('list')).listAuditEvents(req);

        expect(observedAuth).toBe('Bearer at-list');
        expect(observedBody).toEqual(req);
        expect(res).toEqual(wire);
        expect(AuditEventOutcome).toBe(AuditEventOutcomeObject);
        expectTypeOf<AuditEventSummaryResponse['outcome']>().toEqualTypeOf<AuditEventOutcome>();
    });

    it('listAllAuditEvents walks cursor pages (including empty page), detects repeats, honors AbortSignal', async () => {
        const bodies: unknown[] = [];
        const pages = [
            { items: [], nextCursor: 'c-2' },
            { items: [summaryFixture({ eventId: EVENT_ID_1 })], nextCursor: 'c-3' },
            { items: [summaryFixture({ eventId: EVENT_ID_2 })], nextCursor: null },
        ];
        server.use(
            http.post(`${BASE_URL}/api/ListAuditEvents`, async ({ request }) => {
                bodies.push(await request.json());
                return HttpResponse.json(pages.shift());
            }),
        );

        const req: Omit<ListAuditEventsRequest, 'cursor'> = {
            ...WINDOW,
            service: 'CAS',
            pageSize: 1,
        };
        const ids: string[] = [];
        for await (const item of makeClient().listAllAuditEvents(req)) {
            ids.push(item.eventId);
        }
        expect(ids).toEqual([EVENT_ID_1, EVENT_ID_2]);
        expect(bodies).toEqual([req, { ...req, cursor: 'c-2' }, { ...req, cursor: 'c-3' }]);

        server.use(
            http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                HttpResponse.json({ items: [summaryFixture()], nextCursor: 'stuck' }),
            ),
        );
        await expect(async () => {
            for await (const _item of makeClient().listAllAuditEvents(WINDOW)) {
                // consume
            }
        }).rejects.toThrow('repeated a pagination cursor');

        const controller = new AbortController();
        await expect(async () => {
            for await (const _item of makeClient().listAllAuditEvents(WINDOW, {
                signal: controller.signal,
            })) {
                controller.abort(new Error('cancelled'));
            }
        }).rejects.toThrow('cancelled');
    });

    it('getAuditEvent unwraps nested payloads, prototype keys, and empty objects safely', async () => {
        const nestedPayload: AuditEventPayload = {
            roleName: 'AIOperator',
            removedCount: 1,
            metadata: { nested: ['a', 2, true, null] },
            toString: 'plain-toString',
            constructor: 'plain-constructor',
        };
        const wire = detailFixture({ payload: nestedPayload });
        let observedBody: unknown;
        server.use(
            http.post(`${BASE_URL}/api/GetAuditEvent`, async ({ request }) => {
                observedBody = await request.json();
                return HttpResponse.json(wire);
            }),
            http.post(`${REGIONAL_URL}/api/GetAuditEvent`, () =>
                HttpResponse.json(detailFixture({ region: 'ric1', delegatedActors: [], payload: {} })),
            ),
        );

        const detail = await makeClient().getAuditEvent({ eventId: EVENT_ID_1 });
        expect(observedBody).toEqual({ eventId: EVENT_ID_1 });
        expect(detail).toEqual(wire);
        expect(Object.getOwnPropertyDescriptor(detail.payload, 'toString')?.value).toBe(
            'plain-toString',
        );
        expect(Object.getOwnPropertyDescriptor(detail.payload, 'constructor')?.value).toBe(
            'plain-constructor',
        );
        expectTypeOf<AuditEventDetailResponse['payload']>().toEqualTypeOf<AuditEventPayload>();

        const empty = await makeClient(REGIONAL_URL).getAuditEvent({ eventId: EVENT_ID_2 });
        expect(empty.payload).toEqual({});
        expect(empty.delegatedActors).toEqual([]);
    });

    it('resolves endpoint from ServiceCatalog and falls back to DEFAULT_CHRONICLE_ENDPOINT', async () => {
        const seen: string[] = [];
        server.use(
            http.post(`${REGIONAL_URL}/api/ListAuditEvents`, ({ request }) => {
                seen.push(request.url);
                return HttpResponse.json({ items: [], nextCursor: null });
            }),
            http.post(`${DEFAULT_CHRONICLE_ENDPOINT}/api/ListAuditEvents`, ({ request }) => {
                seen.push(request.url);
                return HttpResponse.json({ items: [], nextCursor: null });
            }),
        );

        const sdk = new OneNexusSdk({
            endpoints: ServiceCatalog.create().with(CHRONICLE_SERVICE_NAME, REGIONAL_URL),
        });
        await new ChronicleClient({ sdk, credentials: creds() }).listAuditEvents(WINDOW);
        await new ChronicleClient({ credentials: creds() }).listAuditEvents(WINDOW);

        expect(seen).toEqual([
            `${REGIONAL_URL}/api/ListAuditEvents`,
            `${DEFAULT_CHRONICLE_ENDPOINT}/api/ListAuditEvents`,
        ]);
        expect(ChronicleClient.serviceName).toBe('chronicle');
        expect(ChronicleClient.defaultEndpoint).toBe('https://chronicle.onenexus.cloud');
    });

    it.each([
        [400, InvalidArgumentError],
        [401, UnauthenticatedError],
        [403, ForbiddenError],
        [404, NotFoundError],
        [503, UnavailableError],
    ] as const)('maps RFC 9457 %i ProblemDetails without code to PlatformError', async (status, Cls) => {
        const type = `https://onenexus.dev/problems/chronicle/err-${status}`;
        server.use(
            http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                HttpResponse.json(
                    { type, title: 'Problem title', status },
                    { status, headers: { 'content-type': 'application/problem+json' } },
                ),
            ),
        );

        let caught: unknown;
        try {
            await makeClient().listAuditEvents(WINDOW);
        } catch (err) {
            caught = err;
        }
        expect(caught).toBeInstanceOf(Cls);
        if (caught instanceof Cls) {
            expect(caught.status).toBe(status);
            expect(caught.problemType).toBe(type);
            expect(caught.detail).toBe('Problem title');
        }
    });

    it('invalidates refused token on 401 and retries once with refreshed token', async () => {
        const seenAuth: (string | null)[] = [];
        const invalidated: string[] = [];
        let current = 'stale-token';
        const refreshing: Credentials = {
            resolve: (_ctx: ClientContext): Promise<AccessToken> =>
                Promise.resolve({
                    accessToken: current,
                    tokenType: 'Bearer',
                    expiresAt: new Date('2030-01-01T00:00:00Z'),
                }),
            invalidate: (refused: AccessToken): void => {
                invalidated.push(refused.accessToken);
                current = 'fresh-token';
            },
        };
        server.use(
            http.post(`${BASE_URL}/api/GetAuditEvent`, ({ request }) => {
                const auth = request.headers.get('authorization');
                seenAuth.push(auth);
                if (auth === 'Bearer stale-token') {
                    return HttpResponse.json(
                        { type: 'https://onenexus.dev/problems/chronicle/unauthenticated', status: 401 },
                        { status: 401, headers: { 'content-type': 'application/problem+json' } },
                    );
                }
                return HttpResponse.json(detailFixture());
            }),
        );

        const detail = await new ChronicleClient({
            baseUrl: BASE_URL,
            credentials: refreshing,
        }).getAuditEvent({ eventId: EVENT_ID_1 });

        expect(detail.eventId).toBe(EVENT_ID_1);
        expect(invalidated).toEqual(['stale-token']);
        expect(seenAuth).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
    });

    it.each([
        ['204 empty body', () => new HttpResponse(null, { status: 204 }), 'empty or null'],
        ['missing items', () => HttpResponse.json({}), 'without an items array'],
        ['null items', () => HttpResponse.json({ items: null }), 'without an items array'],
        ['non-array items', () => HttpResponse.json({ items: 'bad' }), 'without an items array'],
    ] as const)('rejects malformed ListAuditEvents (%s)', async (_label, responder, expected) => {
        server.use(http.post(`${BASE_URL}/api/ListAuditEvents`, responder));
        await expect(makeClient().listAuditEvents(WINDOW)).rejects.toThrow(expected);
    });

    it.each([undefined, null, [], 'unexpected'] as const)(
        'rejects malformed GetAuditEvent payload (%s)',
        async (badPayload) => {
            const body: Record<string, unknown> = { ...detailFixture() };
            if (badPayload === undefined) {
                delete body['payload'];
            } else {
                body['payload'] = badPayload;
            }
            server.use(http.post(`${BASE_URL}/api/GetAuditEvent`, () => HttpResponse.json(body)));
            await expect(makeClient().getAuditEvent({ eventId: EVENT_ID_1 })).rejects.toThrow(
                'without a payload object',
            );
        },
    );
});
