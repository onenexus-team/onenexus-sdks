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
    type ListAuditEventsResponse,
} from '../src/index.js';

const BASE_URL = 'https://chronicle.test.invalid';
const REGIONAL_URL = 'https://chronicle.ric1.test.invalid';

const EVENT_ID_1 = '01a29220-1a64-7018-bda1-956cff45d659';
const EVENT_ID_2 = '01a29220-192f-766b-b50f-1a209e472468';

function staticCreds(label = 'static'): Credentials {
    return new TokenGrantCredentials({
        token: {
            accessToken: `at-${label}`,
            tokenType: 'Bearer',
            expiresAt: new Date('2030-01-01T00:00:00Z'),
        },
    });
}

function summaryFixture(
    overrides?: Partial<AuditEventSummaryResponse>,
): AuditEventSummaryResponse {
    return {
        eventId: EVENT_ID_1,
        occurredAt: '2026-12-20T06:25:07.172421Z',
        service: 'CAS',
        region: 'global',
        actorUri: 'onenexus:user/0193fabc-1234-7def-abcd-1234567890ab',
        action: 'RemoveRoleAssignment',
        resourceUri: 'onenexus:cas:global:tenant/t-1:role/AIOperator',
        outcome: AuditEventOutcome.Success,
        reasonCode: null,
        ...overrides,
    };
}

const server = setupServer();
beforeAll(() => {
    server.listen({ onUnhandledRequest: 'error' });
});
afterEach(() => {
    vi.restoreAllMocks();
    server.resetHandlers();
});
afterAll(() => {
    server.close();
});

describe('ChronicleClient', () => {
    describe('listAuditEvents', () => {
        it('POSTs to /api/ListAuditEvents with filters and Bearer auth, preserving microsecond timestamps and nulls', async () => {
            let observedBody: unknown;
            let observedAuth: string | null = null;
            const summary = summaryFixture();
            const wireResponse: ListAuditEventsResponse = {
                items: [summary],
                nextCursor: 'opaque-cursor-1',
            };

            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, async ({ request }) => {
                    observedAuth = request.headers.get('authorization');
                    observedBody = await request.json();
                    return HttpResponse.json(wireResponse);
                }),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds('list'),
            });
            const req: ListAuditEventsRequest = {
                from: '2026-12-19T00:00:00Z',
                to: '2026-12-20T23:59:59Z',
                service: 'CAS',
                action: 'RemoveRoleAssignment',
                actorUri: 'onenexus:user/0193fabc-1234-7def-abcd-1234567890ab',
                resourceUri: 'onenexus:cas:global:tenant/t-1:role/AIOperator',
                outcome: AuditEventOutcome.Success,
                requestId: 'req-123',
                pageSize: 25,
                cursor: 'prev-cursor',
            };

            const response = await client.listAuditEvents(req);

            expect(observedAuth).toBe('Bearer at-list');
            expect(observedBody).toEqual(req);
            expect(response).toEqual(wireResponse);
            expect(response.items[0]?.occurredAt).toBe('2026-12-20T06:25:07.172421Z');
            expect(response.items[0]?.reasonCode).toBeNull();
            expect(AuditEventOutcome).toBe(AuditEventOutcomeObject);
            expectTypeOf<AuditEventSummaryResponse['outcome']>().toEqualTypeOf<AuditEventOutcome>();
        });

        it('preserves null actorUri, resourceUri, and nextCursor when redacted or at end of list', async () => {
            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                    HttpResponse.json({
                        items: [
                            summaryFixture({
                                actorUri: null,
                                resourceUri: null,
                                outcome: AuditEventOutcome.Denied,
                                reasonCode: 'permission_denied',
                            }),
                        ],
                        nextCursor: null,
                    }),
                ),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });

            const response = await client.listAuditEvents({
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
            });

            expect(response.nextCursor).toBeNull();
            expect(response.items[0]?.actorUri).toBeNull();
            expect(response.items[0]?.resourceUri).toBeNull();
            expect(response.items[0]?.outcome).toBe(AuditEventOutcome.Denied);
            expect(response.items[0]?.reasonCode).toBe('permission_denied');
        });
    });

    describe('listAllAuditEvents', () => {
        it('walks cursor pages without mutating the caller request and omits cursor on the first page', async () => {
            const observedBodies: unknown[] = [];
            const page1Item = summaryFixture({ eventId: EVENT_ID_1 });
            const page2Item = summaryFixture({
                eventId: EVENT_ID_2,
                occurredAt: '2026-12-20T06:25:06.100000Z',
            });

            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, async ({ request }) => {
                    const body = (await request.json()) as Record<string, unknown>;
                    observedBodies.push(body);
                    if (body['cursor'] === undefined) {
                        return HttpResponse.json({
                            items: [page1Item],
                            nextCursor: 'cursor-page-2',
                        });
                    }
                    return HttpResponse.json({
                        items: [page2Item],
                        nextCursor: null,
                    });
                }),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });
            const req: Omit<ListAuditEventsRequest, 'cursor'> = {
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
                service: 'CAS',
                pageSize: 1,
            };

            const collected: AuditEventSummaryResponse[] = [];
            for await (const item of client.listAllAuditEvents(req)) {
                collected.push(item);
            }

            expect(collected).toEqual([page1Item, page2Item]);
            expect(observedBodies).toEqual([
                {
                    from: '2026-12-20T00:00:00Z',
                    to: '2026-12-21T00:00:00Z',
                    service: 'CAS',
                    pageSize: 1,
                },
                {
                    from: '2026-12-20T00:00:00Z',
                    to: '2026-12-21T00:00:00Z',
                    service: 'CAS',
                    pageSize: 1,
                    cursor: 'cursor-page-2',
                },
            ]);
            expect(req).toEqual({
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
                service: 'CAS',
                pageSize: 1,
            });
        });

        it('throws if the server repeats a pagination cursor', async () => {
            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                    HttpResponse.json({
                        items: [summaryFixture()],
                        nextCursor: 'stuck-cursor',
                    }),
                ),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });

            await expect(async () => {
                for await (const _item of client.listAllAuditEvents({
                    from: '2026-12-20T00:00:00Z',
                    to: '2026-12-21T00:00:00Z',
                })) {
                    // consume
                }
            }).rejects.toThrow('repeated a pagination cursor');
        });

        it('honors AbortSignal across pages', async () => {
            const controller = new AbortController();
            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                    HttpResponse.json({
                        items: [summaryFixture()],
                        nextCursor: 'cursor-page-2',
                    }),
                ),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });

            await expect(async () => {
                for await (const _item of client.listAllAuditEvents(
                    {
                        from: '2026-12-20T00:00:00Z',
                        to: '2026-12-21T00:00:00Z',
                    },
                    { signal: controller.signal },
                )) {
                    controller.abort(new Error('user-cancelled'));
                }
            }).rejects.toThrow('user-cancelled');
        });
    });

    describe('getAuditEvent', () => {
        it('POSTs to /api/GetAuditEvent and unwraps nested JSON payload safely', async () => {
            let observedBody: unknown;
            const nestedPayload: AuditEventPayload = {
                roleName: 'AIOperator',
                assigneeUri: 'onenexus:user/0193fabc-1234-7def-abcd-1234567890ef',
                removedCount: 1,
                force: false,
                previousDescription: null,
                metadata: {
                    nested: ['a', 2, true, null],
                },
                toString: 'plain-string-value',
                constructor: 'plain-constructor-value',
            };
            const wireDetail: AuditEventDetailResponse = {
                eventId: EVENT_ID_1,
                occurredAt: '2026-12-20T06:25:07.172421Z',
                receivedAt: '2026-12-20T07:03:11.004120Z',
                service: 'CAS',
                region: 'global',
                actorUri: 'onenexus:user/0193fabc-1234-7def-abcd-1234567890ab',
                action: 'RemoveRoleAssignment',
                resourceUri: 'onenexus:cas:global:tenant/t-1:role/AIOperator',
                outcome: AuditEventOutcome.Success,
                reasonCode: null,
                schemaVersion: 1,
                clientId: 'console-web',
                requestId: '0HNQUCSLS6KEB:00000001',
                delegatedActors: ['onenexus:workload/tenant/t-1/agent-1'],
                payload: nestedPayload,
            };

            server.use(
                http.post(`${BASE_URL}/api/GetAuditEvent`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json(wireDetail);
                }),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds('detail'),
            });
            const detail = await client.getAuditEvent({ eventId: EVENT_ID_1 });

            expect(observedBody).toEqual({ eventId: EVENT_ID_1 });
            expect(detail).toEqual(wireDetail);
            expect(Object.getOwnPropertyDescriptor(detail.payload, 'toString')?.value).toBe(
                'plain-string-value',
            );
            expect(Object.getOwnPropertyDescriptor(detail.payload, 'constructor')?.value).toBe(
                'plain-constructor-value',
            );
            expectTypeOf<AuditEventDetailResponse['payload']>().toEqualTypeOf<AuditEventPayload>();
        });

        it('maps an empty payload object to {}', async () => {
            server.use(
                http.post(`${REGIONAL_URL}/api/GetAuditEvent`, () =>
                    HttpResponse.json({
                        eventId: EVENT_ID_2,
                        occurredAt: '2026-12-20T06:25:06Z',
                        receivedAt: '2026-12-20T06:25:07Z',
                        service: 'CAS',
                        region: 'ric1',
                        actorUri: null,
                        action: 'SignIn',
                        resourceUri: null,
                        outcome: AuditEventOutcome.Success,
                        reasonCode: null,
                        schemaVersion: 1,
                        clientId: null,
                        requestId: null,
                        delegatedActors: [],
                        payload: {},
                    }),
                ),
            );

            const client = new ChronicleClient({
                baseUrl: REGIONAL_URL,
                credentials: staticCreds(),
            });
            const detail = await client.getAuditEvent({ eventId: EVENT_ID_2 });

            expect(detail.payload).toEqual({});
            expect(detail.delegatedActors).toEqual([]);
            expect(detail.clientId).toBeNull();
            expect(detail.requestId).toBeNull();
        });
    });

    describe('endpoint resolution', () => {
        it('resolves baseUrl from ServiceCatalog under the chronicle key and falls back to DEFAULT_CHRONICLE_ENDPOINT', async () => {
            const seenUrls: string[] = [];
            server.use(
                http.post(`${REGIONAL_URL}/api/ListAuditEvents`, ({ request }) => {
                    seenUrls.push(request.url);
                    return HttpResponse.json({ items: [], nextCursor: null });
                }),
                http.post(`${DEFAULT_CHRONICLE_ENDPOINT}/api/ListAuditEvents`, ({ request }) => {
                    seenUrls.push(request.url);
                    return HttpResponse.json({ items: [], nextCursor: null });
                }),
            );

            const catalogSdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with(CHRONICLE_SERVICE_NAME, REGIONAL_URL),
            });
            const catalogClient = new ChronicleClient({
                sdk: catalogSdk,
                credentials: staticCreds(),
            });
            await catalogClient.listAuditEvents({
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
            });

            const defaultClient = new ChronicleClient({
                credentials: staticCreds(),
            });
            await defaultClient.listAuditEvents({
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
            });

            expect(seenUrls).toEqual([
                `${REGIONAL_URL}/api/ListAuditEvents`,
                `${DEFAULT_CHRONICLE_ENDPOINT}/api/ListAuditEvents`,
            ]);
            expect(ChronicleClient.serviceName).toBe('chronicle');
            expect(ChronicleClient.defaultEndpoint).toBe('https://chronicle.onenexus.cloud');
        });
    });

    describe('error handling and auth refresh', () => {
        it.each([
            [
                400,
                'https://onenexus.dev/problems/chronicle/invalid-filter',
                'Both from and to must be valid UTC ISO-8601 timestamps.',
                InvalidArgumentError,
            ],
            [
                401,
                'https://onenexus.dev/problems/chronicle/unauthenticated',
                'Authentication is required.',
                UnauthenticatedError,
            ],
            [
                403,
                'https://onenexus.dev/problems/chronicle/forbidden',
                'Caller is not authorized to read audit events.',
                ForbiddenError,
            ],
            [
                404,
                'https://onenexus.dev/problems/chronicle/not-found',
                'Audit event was not found.',
                NotFoundError,
            ],
            [
                503,
                'https://onenexus.dev/problems/chronicle/unavailable',
                'Chronicle is temporarily unavailable.',
                UnavailableError,
            ],
        ] as const)(
            'maps Chronicle RFC 9457 %i ProblemDetails without a code extension to the typed PlatformError subclass',
            async (status, problemType, title, ErrorClass) => {
                server.use(
                    http.post(`${BASE_URL}/api/ListAuditEvents`, () =>
                        HttpResponse.json(
                            {
                                type: problemType,
                                title,
                                status,
                                correlationId: '0HNQUCSLS6KEB:00000001',
                                traceId: '00-3840eb09390f7465e47b075b9c25f7b2-df0d7a2178ee4405-00',
                            },
                            {
                                status,
                                headers: { 'content-type': 'application/problem+json' },
                            },
                        ),
                    ),
                );

                const client = new ChronicleClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                    sdk: new OneNexusSdk({ maxRetries: 0 }),
                });

                let caught: unknown;
                try {
                    await client.listAuditEvents({
                        from: '2026-12-20T00:00:00Z',
                        to: '2026-12-21T00:00:00Z',
                    });
                } catch (err) {
                    caught = err;
                }

                expect(caught).toBeInstanceOf(ErrorClass);
                if (caught instanceof ErrorClass) {
                    expect(caught.status).toBe(status);
                    expect(caught.problemType).toBe(problemType);
                    expect(caught.title).toBe(title);
                    expect(caught.detail).toBe(title);
                }
            },
        );

        it('invalidates the refused token on 401 and retries once with the refreshed token', async () => {
            const seenAuth: (string | null)[] = [];
            const invalidated: string[] = [];
            let currentToken = 'stale-token';

            const refreshingCreds: Credentials = {
                resolve(_ctx: ClientContext): Promise<AccessToken> {
                    return Promise.resolve({
                        accessToken: currentToken,
                        tokenType: 'Bearer',
                        expiresAt: new Date('2030-01-01T00:00:00Z'),
                    });
                },
                invalidate(refused: AccessToken): void {
                    invalidated.push(refused.accessToken);
                    currentToken = 'fresh-token';
                },
            };

            server.use(
                http.post(`${BASE_URL}/api/GetAuditEvent`, ({ request }) => {
                    const auth = request.headers.get('authorization');
                    seenAuth.push(auth);
                    if (auth === 'Bearer stale-token') {
                        return HttpResponse.json(
                            {
                                type: 'https://onenexus.dev/problems/chronicle/unauthenticated',
                                title: 'Expired token',
                                status: 401,
                            },
                            {
                                status: 401,
                                headers: { 'content-type': 'application/problem+json' },
                            },
                        );
                    }
                    return HttpResponse.json({
                        eventId: EVENT_ID_1,
                        occurredAt: '2026-12-20T06:25:07Z',
                        receivedAt: '2026-12-20T06:25:08Z',
                        service: 'CAS',
                        region: 'global',
                        actorUri: null,
                        action: 'SignIn',
                        resourceUri: null,
                        outcome: AuditEventOutcome.Success,
                        reasonCode: null,
                        schemaVersion: 1,
                        clientId: null,
                        requestId: null,
                        delegatedActors: [],
                        payload: {},
                    });
                }),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: refreshingCreds,
            });
            const detail = await client.getAuditEvent({ eventId: EVENT_ID_1 });

            expect(detail.eventId).toBe(EVENT_ID_1);
            expect(invalidated).toEqual(['stale-token']);
            expect(seenAuth).toEqual(['Bearer stale-token', 'Bearer fresh-token']);
        });

        it('rejects when the server returns an empty 200 body for a required response', async () => {
            server.use(
                http.post(
                    `${BASE_URL}/api/ListAuditEvents`,
                    () => new HttpResponse(null, { status: 204 }),
                ),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });

            await expect(
                client.listAuditEvents({
                    from: '2026-12-20T00:00:00Z',
                    to: '2026-12-21T00:00:00Z',
                }),
            ).rejects.toThrow('empty or null response body');
        });

        it.each([
            ['missing items', {}],
            ['null items', { items: null, nextCursor: null }],
            ['non-array items', { items: 'not-an-array', nextCursor: null }],
        ] as const)(
            'rejects malformed ListAuditEvents responses (%s) instead of returning an empty history',
            async (_label, body) => {
                server.use(
                    http.post(`${BASE_URL}/api/ListAuditEvents`, () => HttpResponse.json(body)),
                );

                const client = new ChronicleClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                });

                await expect(
                    client.listAuditEvents({
                        from: '2026-12-20T00:00:00Z',
                        to: '2026-12-21T00:00:00Z',
                    }),
                ).rejects.toThrow('without an items array');

                await expect(async () => {
                    for await (const _item of client.listAllAuditEvents({
                        from: '2026-12-20T00:00:00Z',
                        to: '2026-12-21T00:00:00Z',
                    })) {
                        // consume
                    }
                }).rejects.toThrow('without an items array');
            },
        );

        it('continues pagination when a valid page has empty items with a nextCursor', async () => {
            const page2Item = summaryFixture({ eventId: EVENT_ID_2 });
            let calls = 0;
            server.use(
                http.post(`${BASE_URL}/api/ListAuditEvents`, () => {
                    calls += 1;
                    if (calls === 1) {
                        return HttpResponse.json({ items: [], nextCursor: 'cursor-page-2' });
                    }
                    return HttpResponse.json({ items: [page2Item], nextCursor: null });
                }),
            );

            const client = new ChronicleClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
            });

            const collected: AuditEventSummaryResponse[] = [];
            for await (const item of client.listAllAuditEvents({
                from: '2026-12-20T00:00:00Z',
                to: '2026-12-21T00:00:00Z',
            })) {
                collected.push(item);
            }
            expect(collected).toEqual([page2Item]);
        });

        it.each([
            ['missing payload', undefined],
            ['null payload', null],
            ['array payload', []],
            ['scalar payload', 'unexpected'],
        ] as const)(
            'rejects malformed GetAuditEvent responses (%s) with a descriptive contract error',
            async (_label, badPayload) => {
                const body: Record<string, unknown> = {
                    eventId: EVENT_ID_1,
                    occurredAt: '2026-12-20T06:25:07Z',
                    receivedAt: '2026-12-20T06:25:08Z',
                    service: 'CAS',
                    region: 'global',
                    action: 'SignIn',
                    outcome: 'success',
                    schemaVersion: 1,
                    delegatedActors: [],
                };
                if (badPayload !== undefined) {
                    body['payload'] = badPayload;
                }
                server.use(
                    http.post(`${BASE_URL}/api/GetAuditEvent`, () => HttpResponse.json(body)),
                );

                const client = new ChronicleClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                });

                await expect(client.getAuditEvent({ eventId: EVENT_ID_1 })).rejects.toThrow(
                    'without a payload object',
                );
            },
        );
    });
});
