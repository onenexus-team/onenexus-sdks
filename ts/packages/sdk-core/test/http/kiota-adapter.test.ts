import {
    type AdditionalDataHolder,
    createUntypedObject,
    createUntypedString,
    HttpMethod,
    type ModelSerializerFunction,
    type Parsable,
    type ParseNode,
    RequestInformation,
    type RequestOption,
    type SerializationWriter,
    serializeUntypedNode,
    type UntypedNode,
} from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { ClientBase, type ServiceClientOptions } from '../../src/client-base.js';
import type { AccessToken, ClientContext, Credentials } from '../../src/credentials/credentials.js';
import { AuthenticationError, StaleCredentialsError } from '../../src/credentials/credentials.js';
import {
    AlreadyExistsError,
    HttpResponseError,
    InvalidArgumentError,
    ResourceExhaustedError,
    UnavailableError,
} from '../../src/http/errors.js';
import {
    PlatformJsonParseNodeFactory,
    PlatformJsonSerializationWriter,
    toUntypedNode,
} from '../../src/http/json-serialization.js';
import { createKiotaAdapter } from '../../src/http/kiota-adapter.js';
import {
    type PlatformMiddlewareFactory,
    RequestSignalOption,
    TokenRouteOption,
} from '../../src/http/options.js';
import { testContext } from '../helpers/context.js';

const BASE_URL = 'https://cas.test.invalid';
const REGIONAL_URL = 'https://cas.sg-1.test.invalid';

interface NestedPayload extends Parsable {
    id?: string | null | undefined;
}

interface PingPayload extends Parsable {
    ok?: boolean | null | undefined;
    message?: string | null | undefined;
    count?: number | null | undefined;
    nested?: NestedPayload | null | undefined;
}

function createNestedPayloadFromDiscriminatorValue(): (
    instance?: Parsable,
) => Record<string, (node: ParseNode) => void> {
    return (instance?: Parsable) => {
        const target = (instance ?? {}) as NestedPayload;
        return {
            id: (n) => {
                target.id = n.getStringValue();
            },
        };
    };
}

function createPingPayloadFromDiscriminatorValue(): (
    instance?: Parsable,
) => Record<string, (node: ParseNode) => void> {
    return (instance?: Parsable) => {
        const target = (instance ?? {}) as PingPayload;
        return {
            ok: (n) => {
                target.ok = n.getBooleanValue();
            },
            message: (n) => {
                target.message = n.getStringValue();
            },
            count: (n) => {
                target.count = n.getNumberValue();
            },
            nested: (n) => {
                target.nested = n.getObjectValue<NestedPayload>(
                    createNestedPayloadFromDiscriminatorValue,
                );
            },
        };
    };
}

function serializePingPayload(writer: SerializationWriter, value?: PingPayload | null): void {
    if (!value) return;
    writer.writeBooleanValue('ok', value.ok);
    writer.writeStringValue('message', value.message);
}

function postJsonRequest(
    path: string,
    body?: PingPayload,
    options?: readonly RequestOption[],
    idempotencyKey?: string,
): RequestInformation {
    const info = new RequestInformation(HttpMethod.POST, `{+baseurl}${path}`);
    info.headers.tryAdd('Accept', 'application/json');
    if (idempotencyKey !== undefined) {
        info.headers.tryAdd('X-Nx1-Idempotency-Key', idempotencyKey);
    }
    if (options !== undefined) {
        info.addRequestOptions([...options]);
    }
    if (body !== undefined) {
        info.headers.tryAdd('Content-Type', 'application/json');
        info.content = new TextEncoder().encode(JSON.stringify(body)).buffer;
    }
    return info;
}

function token(label: string): AccessToken {
    return {
        accessToken: `at-${label}`,
        tokenType: 'Bearer',
        expiresAt: new Date('2030-01-01T00:00:00Z'),
    };
}

function makeCredentials(accessToken: AccessToken): Credentials & {
    resolveSpy: ReturnType<typeof vi.fn>;
} {
    const resolveSpy = vi.fn().mockResolvedValue(accessToken);
    return {
        resolve: resolveSpy,
        resolveSpy,
    };
}

const server = setupServer();

beforeAll(() => {
    server.listen({ onUnhandledRequest: 'error' });
});
afterEach(() => {
    server.resetHandlers();
    vi.restoreAllMocks();
});
afterAll(() => {
    server.close();
});

describe('createKiotaAdapter', () => {
    it('sets the Authorization header from credentials on each request and serializes/deserializes JSON', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('initial'));
        const observedAuth: string[] = [];
        const observedBodies: unknown[] = [];

        server.use(
            http.post(`${BASE_URL}/api/Ping`, async ({ request }) => {
                observedAuth.push(request.headers.get('authorization') ?? '');
                observedBodies.push(await request.json());
                return HttpResponse.json({ ok: true, message: 'pong' });
            }),
        );

        const adapter = createKiotaAdapter({ baseUrl: `${BASE_URL}/`, credentials, context });

        const req1 = new RequestInformation(HttpMethod.POST, '{+baseurl}/api/Ping');
        req1.setContentFromParsable(
            adapter,
            'application/json',
            { ok: true, message: 'hello' } satisfies PingPayload,
            serializePingPayload,
        );
        const res1 = await adapter.send<PingPayload>(
            req1,
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        const res2 = await adapter.send<PingPayload>(
            postJsonRequest('/api/Ping', { ok: false }),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(res1).toEqual({ ok: true, message: 'pong' });
        expect(res2).toEqual({ ok: true, message: 'pong' });
        expect(observedBodies).toEqual([{ ok: true, message: 'hello' }, { ok: false }]);
        expect(observedAuth).toEqual(['Bearer at-initial', 'Bearer at-initial']);
        expect(credentials.resolveSpy).toHaveBeenCalledTimes(2);
        expect(credentials.resolveSpy).toHaveBeenCalledWith(context, expect.any(AbortSignal));
    });

    it('preserves Kiota UntypedNode request bodies when serializeUntypedNode is supplied', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('untyped'));
        const observedBodies: unknown[] = [];

        server.use(
            http.post(`${BASE_URL}/api/Untyped`, async ({ request }) => {
                observedBodies.push(await request.json());
                return HttpResponse.json({ ok: true });
            }),
        );

        const adapter = createKiotaAdapter({ baseUrl: BASE_URL, credentials, context });
        const untypedSerializer = serializeUntypedNode as unknown as ModelSerializerFunction<UntypedNode>;

        const req = new RequestInformation(HttpMethod.POST, '{+baseurl}/api/Untyped');
        req.setContentFromParsable<UntypedNode>(
            adapter,
            'application/json',
            createUntypedObject({
                region: createUntypedString('west'),
                getValue: createUntypedString('monthly'),
            }),
            untypedSerializer,
        );
        const res = await adapter.send<PingPayload>(
            req,
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(res).toEqual({ ok: true });
        expect(observedBodies).toEqual([{ region: 'west', getValue: 'monthly' }]);
    });

    it('preserves explicit JSON nulls on nested objects and scalars and parses numeric strings', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('ok'));

        server.use(
            http.post(`${BASE_URL}/api/NullAndInt`, () =>
                HttpResponse.json({
                    ok: true,
                    message: null,
                    count: '42',
                    nested: null,
                }),
            ),
        );

        const adapter = createKiotaAdapter({ baseUrl: BASE_URL, credentials, context });
        const result = await adapter.send<PingPayload>(
            postJsonRequest('/api/NullAndInt'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(result).toEqual({
            ok: true,
            message: null,
            count: 42,
            nested: null,
        });
        expect(result?.message).toBeNull();
        expect(result?.nested).toBeNull();
    });

    it('handles 204 No Content via sendNoResponseContent', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('ok'));

        server.use(
            http.post(`${BASE_URL}/api/Noop`, () => new HttpResponse(null, { status: 204 })),
        );

        const adapter = createKiotaAdapter({ baseUrl: BASE_URL, credentials, context });
        await expect(
            adapter.sendNoResponseContent(postJsonRequest('/api/Noop'), undefined),
        ).resolves.toBeUndefined();
    });

    it('records the server Date header into the client context clock', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('initial'));
        const serverDate = new Date(Date.now() + 120_000);

        server.use(
            http.post(`${BASE_URL}/api/Ping`, () =>
                HttpResponse.json(
                    { ok: true },
                    { headers: { date: serverDate.toUTCString() } },
                ),
            ),
        );

        const adapter = createKiotaAdapter({ baseUrl: BASE_URL, credentials, context });
        await adapter.send<PingPayload>(
            postJsonRequest('/api/Ping'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(context.clock.serverNow()).toBeGreaterThan(Date.now() + 110_000);
    });

    it('on 401, records server time and retries; next resolve uses the updated clock', async () => {
        vi.spyOn(Math, 'random').mockReturnValue(0);
        const context = testContext();
        const stale = token('stale');
        const fresh = token('fresh');
        const cutoff = Date.now() + 60_000;
        const resolveSpy = vi.fn((resolveContext: ClientContext) =>
            Promise.resolve(resolveContext.clock.serverNow() >= cutoff ? fresh : stale),
        );
        const credentials: Credentials = { resolve: resolveSpy };

        const observedAuth: string[] = [];
        let callCount = 0;

        server.use(
            http.post(`${BASE_URL}/api/Op`, ({ request }) => {
                observedAuth.push(request.headers.get('authorization') ?? '');
                callCount += 1;
                if (callCount === 1) {
                    return HttpResponse.json(
                        { code: 'unauthenticated', detail: 'token expired' },
                        {
                            status: 401,
                            headers: {
                                'content-type': 'application/problem+json',
                                date: new Date(cutoff + 1_000).toUTCString(),
                            },
                        },
                    );
                }
                return HttpResponse.json({ ok: true });
            }),
        );

        const adapter = createKiotaAdapter({ baseUrl: BASE_URL, credentials, context });
        const result = await adapter.send<PingPayload>(
            postJsonRequest('/api/Op'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(result).toEqual({ ok: true });
        expect(observedAuth).toEqual(['Bearer at-stale', 'Bearer at-fresh']);
        expect(resolveSpy).toHaveBeenCalledTimes(2);
    });

    it('re-resolves credentials on retryable non-auth statuses and honours retry.limit', async () => {
        vi.spyOn(Math, 'random').mockReturnValue(0);
        const context = testContext();
        const credentials = makeCredentials(token('x'));
        let callCount = 0;

        server.use(
            http.post(`${BASE_URL}/api/Op`, () => {
                callCount += 1;
                return HttpResponse.json(
                    { code: 'unavailable', detail: 'down' },
                    { status: 503, headers: { 'content-type': 'application/problem+json' } },
                );
            }),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 1,
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Op', undefined, undefined, 'retry-key-1234567890'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(UnavailableError);
        expect(callCount).toBe(2);
        expect(credentials.resolveSpy).toHaveBeenCalledTimes(2);
    });

    it('uses full-jitter exponential retry delay capped by retry.backoffLimitMs', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('x'));
        const setTimeoutSpy = vi.spyOn(globalThis, 'setTimeout');
        vi.spyOn(Math, 'random').mockReturnValue(1);

        server.use(
            http.post(`${BASE_URL}/api/Op`, () =>
                HttpResponse.json(
                    { code: 'unavailable', detail: 'down' },
                    { status: 503, headers: { 'content-type': 'application/problem+json' } },
                ),
            ),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 2,
            maxRetryDelayMs: 400,
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Op', undefined, undefined, 'retry-key-1234567890'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(UnavailableError);

        const retryDelays = setTimeoutSpy.mock.calls
            .map((call) => call[1])
            .filter((delay): delay is number => typeof delay === 'number');
        expect(retryDelays).toContain(300);
        expect(retryDelays).toContain(400);
    });

    it('honors Retry-After delta-seconds and HTTP-date within backoffLimitMs, and surfaces 429 immediately when Retry-After exceeds backoffLimitMs', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('x'));
        vi.spyOn(Math, 'random').mockReturnValue(0);

        // 1) Retry-After exceeds backoffLimitMs -> surface 429 immediately without retrying
        let throttledCalls = 0;
        server.use(
            http.post(`${BASE_URL}/api/ThrottledLong`, () => {
                throttledCalls += 1;
                return HttpResponse.json(
                    { code: 'resource_exhausted', detail: 'slow down' },
                    {
                        status: 429,
                        headers: {
                            'content-type': 'application/problem+json',
                            'retry-after': '60',
                        },
                    },
                );
            }),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 2,
            maxRetryDelayMs: 5_000,
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/ThrottledLong'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(ResourceExhaustedError);
        expect(throttledCalls).toBe(1);

        // 2) Retry-After delta-seconds within backoffLimitMs -> waits for Retry-After then succeeds
        const setTimeoutSpy = vi.spyOn(globalThis, 'setTimeout');
        let shortCalls = 0;
        server.use(
            http.post(`${BASE_URL}/api/ThrottledShort`, () => {
                shortCalls += 1;
                if (shortCalls === 1) {
                    return HttpResponse.json(
                        { code: 'resource_exhausted', detail: 'try again shortly' },
                        {
                            status: 429,
                            headers: {
                                'content-type': 'application/problem+json',
                                'retry-after': '0.05',
                            },
                        },
                    );
                }
                return HttpResponse.json({ ok: true });
            }),
        );

        const shortResult = await adapter.send<PingPayload>(
            postJsonRequest('/api/ThrottledShort', undefined, undefined, 'retry-key-1234567890'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        expect(shortResult).toEqual({ ok: true });
        expect(shortCalls).toBe(2);
        const shortDelays = setTimeoutSpy.mock.calls
            .map((call) => call[1])
            .filter((delay): delay is number => typeof delay === 'number');
        expect(shortDelays).toContain(50);

        // 3) Retry-After HTTP-date exceeding backoffLimitMs -> surfaces immediately without retrying
        let dateCalls = 0;
        server.use(
            http.post(`${BASE_URL}/api/ThrottledDate`, () => {
                dateCalls += 1;
                const now = new Date('2030-01-01T00:00:00Z');
                const retryAt = new Date('2030-01-01T00:01:00Z');
                return HttpResponse.json(
                    { code: 'resource_exhausted', detail: 'wait a minute' },
                    {
                        status: 429,
                        headers: {
                            'content-type': 'application/problem+json',
                            date: now.toUTCString(),
                            'retry-after': retryAt.toUTCString(),
                        },
                    },
                );
            }),
        );

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/ThrottledDate'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(ResourceExhaustedError);
        expect(dateCalls).toBe(1);
    });

    it('retries transient credential-resolution errors for standard and routed requests', async () => {
        vi.spyOn(Math, 'random').mockReturnValue(0);
        const context = testContext();

        const standardResolve = vi
            .fn()
            .mockRejectedValueOnce(new TypeError('temporary token endpoint disconnect'))
            .mockResolvedValueOnce(token('recovered'));

        server.use(
            http.post(`${BASE_URL}/api/Op`, ({ request }) =>
                HttpResponse.json({
                    ok: true,
                    message: request.headers.get('authorization') ?? '',
                }),
            ),
            http.post(`${REGIONAL_URL}/api/Routed`, ({ request }) =>
                HttpResponse.json({
                    ok: true,
                    message: request.headers.get('authorization') ?? '',
                }),
            ),
        );

        const standardAdapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials: { resolve: standardResolve },
            context,
            maxRetries: 1,
            maxRetryDelayMs: 0,
        });
        const standardRes = await standardAdapter.send<PingPayload>(
            postJsonRequest('/api/Op'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        expect(standardRes).toEqual({ ok: true, message: 'Bearer at-recovered' });
        expect(standardResolve).toHaveBeenCalledTimes(2);

        const routedResolve = vi
            .fn()
            .mockRejectedValueOnce(new TypeError('temporary token endpoint disconnect'))
            .mockResolvedValueOnce(token('regional-recovered'));

        const routedAdapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials: { resolve: routedResolve },
            context,
            maxRetries: 1,
            maxRetryDelayMs: 0,
        });
        const routedRes = await routedAdapter.send<PingPayload>(
            postJsonRequest('/api/Routed', undefined, [new TokenRouteOption(() => REGIONAL_URL, [401])]),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        expect(routedRes).toEqual({ ok: true, message: 'Bearer at-regional-recovered' });
        expect(routedResolve).toHaveBeenCalledTimes(2);
    });

    it('fails fast when credentials throw StaleCredentialsError or AuthenticationError', async () => {
        const context = testContext();

        const staleSpy = vi.fn().mockRejectedValue(new StaleCredentialsError('stale'));
        const staleAdapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials: { resolve: staleSpy },
            context,
        });
        await expect(
            staleAdapter.send<PingPayload>(
                postJsonRequest('/api/Op'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(StaleCredentialsError);
        expect(staleSpy).toHaveBeenCalledOnce();

        const authSpy = vi.fn().mockRejectedValue(new AuthenticationError('auth failed'));
        const authAdapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials: { resolve: authSpy },
            context,
        });
        await expect(
            authAdapter.send<PingPayload>(
                postJsonRequest('/api/Op'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(AuthenticationError);
        expect(authSpy).toHaveBeenCalledOnce();
    });

    it('translates Problem Details responses into PlatformError subclasses and non-problem errors into HttpResponseError', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('ok'));

        server.use(
            http.post(`${BASE_URL}/api/AlreadyExists`, () =>
                HttpResponse.json(
                    {
                        type: 'https://onenexus.cloud/errors/already-exists',
                        title: 'Already exists',
                        status: 409,
                        detail: "Tenant 'tn_acme' already exists.",
                        instance: '/api/AlreadyExists',
                        code: 'already_exists',
                        requestId: 'trace-1',
                    },
                    { status: 409, headers: { 'content-type': 'application/problem+json' } },
                ),
            ),
            http.post(`${BASE_URL}/api/Invalid`, () =>
                HttpResponse.json(
                    {
                        code: 'invalid_argument',
                        status: 400,
                        detail: 'See errors',
                        errors: { tenantId: ['Required'] },
                    },
                    { status: 400, headers: { 'content-type': 'application/problem+json' } },
                ),
            ),
            http.post(
                `${BASE_URL}/api/ProxyError`,
                () =>
                    new HttpResponse('<html>Bad Gateway</html>', {
                        status: 502,
                        headers: { 'content-type': 'text/html' },
                    }),
            ),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 0,
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/AlreadyExists'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toMatchObject({
            code: 'already_exists',
            requestId: 'trace-1',
            detail: "Tenant 'tn_acme' already exists.",
        });
        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/AlreadyExists'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(AlreadyExistsError);

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Invalid'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toMatchObject({
            fieldErrors: { tenantId: ['Required'] },
        });
        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Invalid'),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeInstanceOf(InvalidArgumentError);

        const proxyPromise = adapter.send<PingPayload>(
            postJsonRequest('/api/ProxyError'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        await expect(proxyPromise).rejects.toBeInstanceOf(HttpResponseError);
        await proxyPromise.catch((err: unknown) => {
            expect((err as HttpResponseError).status).toBe(502);
        });
    });

    it('routes requests via TokenRouteOption with one pinned token and respects nonRetryableStatusCodes', async () => {
        vi.spyOn(Math, 'random').mockReturnValue(0);
        const context = testContext();
        const resolveSpy = vi
            .fn()
            .mockResolvedValueOnce(token('regional'))
            .mockResolvedValue(token('other'));
        const credentials: Credentials = { resolve: resolveSpy };
        const observedAuth: string[] = [];
        let calls = 0;

        server.use(
            http.post(`${REGIONAL_URL}/api/Routed`, ({ request }) => {
                observedAuth.push(request.headers.get('authorization') ?? '');
                calls += 1;
                if (calls === 1) {
                    return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                }
                return HttpResponse.json({ ok: true });
            }),
            http.post(`${REGIONAL_URL}/api/Routed401`, () => {
                calls += 1;
                return HttpResponse.json(
                    { code: 'unauthenticated', detail: 'expired' },
                    { status: 401, headers: { 'content-type': 'application/problem+json' } },
                );
            }),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 2,
            maxRetryDelayMs: 0,
        });

        const routeOption = new TokenRouteOption(() => REGIONAL_URL, [401]);
        const result = await adapter.send<PingPayload>(
            postJsonRequest('/api/Routed', { ok: true }, [routeOption], 'retry-key-1234567890'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(result).toEqual({ ok: true });
        expect(resolveSpy).toHaveBeenCalledOnce();
        expect(observedAuth).toEqual(['Bearer at-regional', 'Bearer at-regional']);

        calls = 0;
        resolveSpy.mockClear();
        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Routed401', { ok: true }, [routeOption]),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toMatchObject({ code: 'unauthenticated' });
        expect(calls).toBe(1);
        expect(resolveSpy).toHaveBeenCalledOnce();
    });

    it('aborts in-flight requests and retry backoff waits via RequestSignalOption', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('ok'));
        let slowCompleted = false;

        server.use(
            http.post(`${BASE_URL}/api/Slow`, async () => {
                await new Promise((r) => setTimeout(r, 200));
                slowCompleted = true;
                return HttpResponse.json({ ok: true });
            }),
            http.post(`${BASE_URL}/api/RetryBackoff`, () =>
                HttpResponse.json({ code: 'unavailable' }, { status: 503 }),
            ),
        );

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            maxRetries: 2,
            maxRetryDelayMs: 5_000,
        });

        // In-flight abort
        const inflightController = new AbortController();
        setTimeout(() => inflightController.abort(), 15);
        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Slow', undefined, [
                    new RequestSignalOption(inflightController.signal),
                ]),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toBeDefined();
        expect(slowCompleted).toBe(false);

        // Abort during retry backoff sleep
        vi.spyOn(Math, 'random').mockReturnValue(1);
        const backoffController = new AbortController();
        setTimeout(() => backoffController.abort(new DOMException('Cancelled', 'AbortError')), 20);
        const start = Date.now();
        await expect(
            adapter.send<PingPayload>(
                postJsonRequest(
                    '/api/RetryBackoff',
                    undefined,
                    [new RequestSignalOption(backoffController.signal)],
                    'retry-key-1234567890',
                ),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toMatchObject({ name: 'AbortError' });
        expect(Date.now() - start).toBeLessThan(250);
    });

    it('supports custom fetch and extra Kiota middleware factories without cross-wiring shared configs', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('custom'));
        const seenHeadersA: string[] = [];
        const seenHeadersB: string[] = [];

        const makeHeaderMiddleware: PlatformMiddlewareFactory = (): Middleware => ({
            next: undefined,
            async execute(url, init, options) {
                const headers = init.headers as Record<string, string>;
                headers['x-custom-middleware'] = 'applied';
                return this.next!.execute(url, init, options);
            },
        });

        const fetchA = vi.fn((_url: string, init: RequestInit) => {
            const headers = init.headers as Record<string, string>;
            seenHeadersA.push(`${headers['authorization'] ?? ''}|${headers['x-custom-middleware'] ?? ''}`);
            return Promise.resolve(
                new Response(JSON.stringify({ ok: true, message: 'from-A' }), {
                    status: 200,
                    headers: { 'content-type': 'application/json' },
                }),
            );
        });

        const fetchB = vi.fn((_url: string, init: RequestInit) => {
            const headers = init.headers as Record<string, string>;
            seenHeadersB.push(`${headers['authorization'] ?? ''}|${headers['x-custom-middleware'] ?? ''}`);
            return Promise.resolve(
                new Response(JSON.stringify({ ok: true, message: 'from-B' }), {
                    status: 200,
                    headers: { 'content-type': 'application/json' },
                }),
            );
        });

        const sharedConfig = {
            baseUrl: BASE_URL,
            credentials,
            context,
            middlewares: [makeHeaderMiddleware],
        };

        const adapterA = createKiotaAdapter({ ...sharedConfig, fetch: fetchA });
        const adapterB = createKiotaAdapter({ ...sharedConfig, fetch: fetchB });

        const resA = await adapterA.send<PingPayload>(
            postJsonRequest('/api/Custom'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );
        const resB = await adapterB.send<PingPayload>(
            postJsonRequest('/api/Custom'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(resA).toEqual({ ok: true, message: 'from-A' });
        expect(resB).toEqual({ ok: true, message: 'from-B' });
        expect(fetchA).toHaveBeenCalledOnce();
        expect(fetchB).toHaveBeenCalledOnce();
        expect(seenHeadersA).toEqual(['Bearer at-custom|applied']);
        expect(seenHeadersB).toEqual(['Bearer at-custom|applied']);
    });
});

describe('PlatformJsonSerializationWriter & PlatformJsonParseNode', () => {
    it('escapes arbitrary property keys, handles getValue plain objects, and writes numeric strings cleanly', () => {
        const writer = new PlatformJsonSerializationWriter();
        const untypedSerializer = serializeUntypedNode as unknown as ModelSerializerFunction<UntypedNode>;
        const plainContext: Record<string, unknown> = {
            getValue: 'monthly',
            'quote"key': 'ok',
            '': 'empty',
        };
        const wrappedContext = toUntypedNode(plainContext);
        writer.writeObjectValue(undefined, { context: plainContext }, (w) => {
            w.writeObjectValue('context', plainContext);
            w.writeObjectValue('wrapped', wrappedContext);
            w.writeObjectValue('wrappedWithSerializer', wrappedContext, untypedSerializer);
            w.writeNumberValue('limit', '20' as unknown as number);
            w.writeAdditionalData({ 'a"b\\c': true, '': 1 });
        });

        const parsed = JSON.parse(new TextDecoder().decode(writer.getSerializedContent())) as Record<
            string,
            unknown
        >;
        expect(parsed).toEqual({
            context: { getValue: 'monthly', 'quote"key': 'ok', '': 'empty' },
            wrapped: { getValue: 'monthly', 'quote"key': 'ok', '': 'empty' },
            wrappedWithSerializer: { getValue: 'monthly', 'quote"key': 'ok', '': 'empty' },
            limit: '20',
            'a"b\\c': true,
            '': 1,
        });
    });

    it('uses own-property deserializer lookup so Object.prototype keys land safely in additionalData', () => {
        interface MapHolder extends Parsable, AdditionalDataHolder {}
        const factory = () => () => ({});
        const factoryNode = new PlatformJsonParseNodeFactory();
        const rawJson = '{"region":{"kind":"string","value":"ric1"},"toString":{"kind":"string","value":"custom"},"__proto__":{"kind":"string","value":"proto-val"}}';
        const parseNode = factoryNode.getRootParseNode(
            'application/json',
            new TextEncoder().encode(rawJson).buffer,
        );

        const result = parseNode.getObjectValue<MapHolder>(factory);
        const toStringKey = 'toString';
        expect(result.additionalData).toBeDefined();
        expect(Object.getPrototypeOf(result.additionalData)).toBeNull();
        expect(result.additionalData?.['region']).toEqual({ kind: 'string', value: 'ric1' });
        expect(Object.getOwnPropertyDescriptor(result.additionalData, toStringKey)?.value).toEqual({
            kind: 'string',
            value: 'custom',
        });
        expect(Object.getOwnPropertyDescriptor(result.additionalData, '__proto__')?.value).toEqual({
            kind: 'string',
            value: 'proto-val',
        });
    });

    it('ClientBase.required rejects both undefined and top-level JSON null responses', async () => {
        class TestClient extends ClientBase {
            constructor(config: ServiceClientOptions) {
                super(config, { name: 'test' });
            }

            check<T extends Parsable>(value: T | null | undefined): Promise<T> {
                return this.required<T>(Promise.resolve(value as Parsable | undefined));
            }
        }

        const client = new TestClient({
            baseUrl: BASE_URL,
            credentials: makeCredentials(token('ok')),
        });
        await expect(client.check<PingPayload>({ ok: true })).resolves.toEqual({ ok: true });
        await expect(client.check<PingPayload>(undefined)).rejects.toThrow(
            /empty or null response body/,
        );
        await expect(client.check<PingPayload>(null)).rejects.toThrow(
            /empty or null response body/,
        );
    });
});
