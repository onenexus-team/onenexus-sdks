import {
    HttpMethod,
    type Parsable,
    type ParseNode,
    RequestInformation,
    type RequestOption,
    type SerializationWriter,
} from '@microsoft/kiota-abstractions';
import type { Middleware } from '@microsoft/kiota-http-fetchlibrary';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import type { AccessToken, ClientContext, Credentials } from '../../src/credentials/credentials.js';
import { AuthenticationError, StaleCredentialsError } from '../../src/credentials/credentials.js';
import {
    AlreadyExistsError,
    HttpResponseError,
    InvalidArgumentError,
    UnavailableError,
} from '../../src/http/errors.js';
import { createKiotaAdapter } from '../../src/http/kiota-adapter.js';
import { RequestSignalOption, TokenRouteOption } from '../../src/http/options.js';
import { testContext } from '../helpers/context.js';

const BASE_URL = 'https://cas.test.invalid';
const REGIONAL_URL = 'https://cas.sg-1.test.invalid';

interface PingPayload extends Parsable {
    ok?: boolean | null | undefined;
    message?: string | null | undefined;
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
): RequestInformation {
    const info = new RequestInformation(HttpMethod.POST, `{+baseurl}${path}`);
    info.headers.tryAdd('Accept', 'application/json');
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
            retry: { limit: 1 },
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Op'),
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
            retry: { limit: 2, backoffLimitMs: 400 },
        });

        await expect(
            adapter.send<PingPayload>(
                postJsonRequest('/api/Op'),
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
            retry: { limit: 0 },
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
            retry: { limit: 2, backoffLimitMs: 0 },
        });

        const routeOption = new TokenRouteOption(() => REGIONAL_URL, [401]);
        const result = await adapter.send<PingPayload>(
            postJsonRequest('/api/Routed', { ok: true }, [routeOption]),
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
            retry: { limit: 2, backoffLimitMs: 5_000 },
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
                postJsonRequest('/api/RetryBackoff', undefined, [
                    new RequestSignalOption(backoffController.signal),
                ]),
                createPingPayloadFromDiscriminatorValue,
                undefined,
            ),
        ).rejects.toMatchObject({ name: 'AbortError' });
        expect(Date.now() - start).toBeLessThan(250);
    });

    it('supports custom fetch and extra Kiota middlewares per attempt', async () => {
        const context = testContext();
        const credentials = makeCredentials(token('custom'));
        const seenHeaders: string[] = [];

        const customMiddleware: Middleware = {
            next: undefined,
            async execute(url, init, options) {
                const headers = init.headers as Record<string, string>;
                headers['x-custom-middleware'] = 'applied';
                return this.next!.execute(url, init, options);
            },
        };

        const customFetch = vi.fn((_url: string, init: RequestInit) => {
            const headers = init.headers as Record<string, string>;
            seenHeaders.push(`${headers['authorization'] ?? ''}|${headers['x-custom-middleware'] ?? ''}`);
            return Promise.resolve(
                new Response(JSON.stringify({ ok: true }), {
                    status: 200,
                    headers: { 'content-type': 'application/json' },
                }),
            );
        });

        const adapter = createKiotaAdapter({
            baseUrl: BASE_URL,
            credentials,
            context,
            fetch: customFetch,
            middlewares: [customMiddleware],
        });

        const res = await adapter.send<PingPayload>(
            postJsonRequest('/api/Custom'),
            createPingPayloadFromDiscriminatorValue,
            undefined,
        );

        expect(res).toEqual({ ok: true });
        expect(customFetch).toHaveBeenCalledOnce();
        expect(seenHeaders).toEqual(['Bearer at-custom|applied']);
    });
});
