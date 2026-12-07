import { createServer } from 'node:http';
import type { AddressInfo } from 'node:net';

import type { RequestOption } from '@microsoft/kiota-abstractions';
import { afterEach, describe, expect, it, vi } from 'vitest';

import {
    type AccessToken,
    type ClientContext,
    type Credentials,
    SystemClock,
} from '../../src/credentials/credentials.js';
import { TokenCache } from '../../src/credentials/internal/oidc-bridge.js';
import { HttpResponseError, parseHttpError } from '../../src/http/errors.js';
import { PlatformJsonSerializationWriter } from '../../src/http/json-serialization.js';
import {
    IDEMPOTENCY_KEY_HEADER,
    TOKEN_ROUTE_OPTION_KEY,
    TokenRouteOption,
} from '../../src/http/options.js';
import { ProblemDetailsMiddleware } from '../../src/http/problem-middleware.js';
import {
    PlatformTransportMiddleware,
    type PlatformTransportMiddlewareOptions,
} from '../../src/http/transport-middleware.js';

function makeContext(nowMs = 1_700_000_000_000): ClientContext {
    return { clock: new SystemClock(() => nowMs), refreshLeewayMs: 30_000 };
}

function makeToken(accessToken: string): AccessToken {
    return {
        accessToken,
        tokenType: 'Bearer',
        expiresAt: new Date(1_900_000_000_000),
    };
}

function makeMiddleware(
    execute: (url: string, init: RequestInit) => Promise<Response>,
    overrides: Partial<PlatformTransportMiddlewareOptions> = {},
): PlatformTransportMiddleware {
    const mw = new PlatformTransportMiddleware({
        credentials: { resolve: () => Promise.resolve(makeToken('at')) },
        context: makeContext(),
        maxRetries: 2,
        sleep: () => Promise.resolve(),
        ...overrides,
    });
    mw.next = { next: undefined, execute };
    return mw;
}

describe('PlatformTransportMiddleware resilience', () => {
    afterEach(() => {
        vi.restoreAllMocks();
    });

    it('uses random * min(base * 2^attempt, maxRetryDelayMs) full jitter', async () => {
        vi.spyOn(Math, 'random').mockReturnValue(0.5);
        const sleeps: number[] = [];
        const mw = makeMiddleware(() => Promise.resolve(new Response('unavailable', { status: 503 })), {
            maxRetries: 3,
            maxRetryDelayMs: 400,
            sleep: (ms) => {
                sleeps.push(ms);
                return Promise.resolve();
            },
        });

        const res = await mw.execute('https://api.acme.test/op', { method: 'GET' });
        expect(res.status).toBe(503);
        // attempt 0: 0.5 * min(300, 400) = 150; attempt 1,2: 0.5 * 400 = 200
        expect(sleeps).toEqual([150, 200, 200]);
    });

    it('retries 401 at most once per call and only when credentials.resolve returns a different token', async () => {
        let sendCount = 0;
        const resolveSame = vi.fn(() => Promise.resolve(makeToken('same-token')));
        const mwSame = makeMiddleware(
            () => {
                sendCount += 1;
                return Promise.resolve(new Response('unauthorized', { status: 401 }));
            },
            { credentials: { resolve: resolveSame } },
        );

        const resSame = await mwSame.execute('https://api.acme.test/op', { method: 'GET' });
        expect(resSame.status).toBe(401);
        expect(sendCount).toBe(1);
        expect(resolveSame).toHaveBeenCalledTimes(2);

        const rotatedCreds: Credentials = {
            resolve: vi
                .fn()
                .mockResolvedValueOnce(makeToken('old-token'))
                .mockResolvedValueOnce(makeToken('new-token')),
        };
        const authHeaders: string[] = [];
        const mwRotated = makeMiddleware(
            (_url, init) => {
                const auth = new Headers(init.headers).get('authorization') ?? '';
                authHeaders.push(auth);
                return Promise.resolve(
                    auth === 'Bearer new-token'
                        ? new Response('ok', { status: 200 })
                        : new Response('unauthorized', { status: 401 }),
                );
            },
            { credentials: rotatedCreds },
        );

        const resRotated = await mwRotated.execute('https://api.acme.test/op', { method: 'GET' });
        expect(resRotated.status).toBe(200);
        expect(authHeaders).toEqual(['Bearer old-token', 'Bearer new-token']);

        // Even when credentials mint a distinct token on every call and maxRetries >= 2,
        // 401 recovery is capped at a single replacement attempt.
        let tokenNumber = 0;
        const resolveFresh = vi.fn(() => {
            tokenNumber += 1;
            return Promise.resolve(makeToken(`tok-${tokenNumber}`));
        });
        const alwaysFreshCreds: Credentials = { resolve: resolveFresh };
        const always401Headers: string[] = [];
        const mwAlways401 = makeMiddleware(
            (_url, init) => {
                always401Headers.push(new Headers(init.headers).get('authorization') ?? '');
                return Promise.resolve(new Response('unauthorized', { status: 401 }));
            },
            { credentials: alwaysFreshCreds, maxRetries: 3 },
        );

        const resAlways401 = await mwAlways401.execute('https://api.acme.test/op', { method: 'GET' });
        expect(resAlways401.status).toBe(401);
        expect(always401Headers).toEqual(['Bearer tok-1', 'Bearer tok-2']);
        expect(resolveFresh).toHaveBeenCalledTimes(2);
    });

    it('invalidates the refused token on 401 so the one retry carries a new token', async () => {
        const cache = new TokenCache(makeToken('old-token'));
        let minted = 0;
        const credentials: Credentials = {
            resolve: (context, signal) =>
                cache.resolve(context, context.refreshLeewayMs, signal, () => {
                    minted += 1;
                    return Promise.resolve({ token: makeToken(`new-token-${minted.toString()}`) });
                }),
            invalidate: (token) => {
                cache.invalidate(token);
            },
        };
        const authHeaders: string[] = [];
        let rejectNewToken = false;
        const mw = makeMiddleware(
            (_url, init) => {
                const auth = new Headers(init.headers).get('authorization') ?? '';
                authHeaders.push(auth);
                const refused = auth === 'Bearer old-token' || rejectNewToken;
                return Promise.resolve(new Response(null, { status: refused ? 401 : 200 }));
            },
            { credentials },
        );

        const res = await mw.execute('https://api.acme.test/op', { method: 'GET' });
        expect(res.status).toBe(200);
        expect(authHeaders).toEqual(['Bearer old-token', 'Bearer new-token-1']);
        expect(minted).toBe(1);

        // The new token is younger than 10 s: invalidating it is a no-op, so the 401 is returned.
        rejectNewToken = true;
        const refused = await mw.execute('https://api.acme.test/op', { method: 'GET' });
        expect(refused.status).toBe(401);
        expect(authHeaders.slice(2)).toEqual(['Bearer new-token-1']);
        expect(minted).toBe(1);
    });

    it('invalidates on every 401, including exhausted retries, non-retryable statuses and routed calls', async () => {
        const scenarios: Array<{
            readonly options: Partial<PlatformTransportMiddlewareOptions>;
            readonly requestOptions?: Record<string, RequestOption>;
        }> = [
            { options: { maxRetries: 0 } },
            { options: { nonRetryableStatusCodes: [401] } },
            {
                options: {},
                requestOptions: {
                    [TOKEN_ROUTE_OPTION_KEY]: new TokenRouteOption(() => 'https://eu.acme.test'),
                },
            },
        ];
        for (const { options, requestOptions } of scenarios) {
            const invalidate = vi.fn();
            let sends = 0;
            const mw = makeMiddleware(
                () => {
                    sends += 1;
                    return Promise.resolve(new Response(null, { status: 401 }));
                },
                {
                    credentials: { resolve: () => Promise.resolve(makeToken('at')), invalidate },
                    ...options,
                },
            );

            const res = await mw.execute(
                'https://api.acme.test/op',
                { method: 'GET' },
                requestOptions,
            );
            expect(res.status).toBe(401);
            expect(sends).toBe(1);
            expect(invalidate).toHaveBeenCalledExactlyOnceWith(makeToken('at'));
        }

        const notInvalidated = vi.fn();
        const mw403 = makeMiddleware(() => Promise.resolve(new Response(null, { status: 403 })), {
            credentials: {
                resolve: () => Promise.resolve(makeToken('at')),
                invalidate: notInvalidated,
            },
        });
        const res403 = await mw403.execute('https://api.acme.test/op', { method: 'GET' });
        expect(res403.status).toBe(403);
        expect(notInvalidated).not.toHaveBeenCalled();
    });

    it('does not retry network errors or retryable statuses on unkeyed POST, but retries GET and keyed POST', async () => {
        let unkeyedNetworkAttempts = 0;
        const mwUnkeyedNet = makeMiddleware(() => {
            unkeyedNetworkAttempts += 1;
            return Promise.reject(new TypeError('network reset'));
        });
        await expect(
            mwUnkeyedNet.execute('https://api.acme.test/mutate', { method: 'POST' }),
        ).rejects.toThrow(/network reset/);
        expect(unkeyedNetworkAttempts).toBe(1);

        for (const status of [429, 502, 503, 504]) {
            let unkeyedStatusAttempts = 0;
            const mwUnkeyedStatus = makeMiddleware(() => {
                unkeyedStatusAttempts += 1;
                return Promise.resolve(new Response('retryable', { status }));
            });
            const res = await mwUnkeyedStatus.execute('https://api.acme.test/mutate', {
                method: 'POST',
            });
            expect(res.status).toBe(status);
            expect(unkeyedStatusAttempts).toBe(1);
        }

        for (const [url, init] of [
            [
                'https://api.acme.test/mutate',
                { method: 'POST', headers: { [IDEMPOTENCY_KEY_HEADER]: 'valid-idempotency-key-1234' } },
            ],
            ['https://api.acme.test/read', { method: 'GET' }],
        ] as const) {
            let netAttempts = 0;
            const mwNet = makeMiddleware(() => {
                netAttempts += 1;
                if (netAttempts < 2) return Promise.reject(new TypeError('network reset'));
                return Promise.resolve(new Response('ok', { status: 200 }));
            });
            const netRes = await mwNet.execute(url, init);
            expect(netRes.status).toBe(200);
            expect(netAttempts).toBe(2);

            let statusAttempts = 0;
            const mwStatus = makeMiddleware(() => {
                statusAttempts += 1;
                if (statusAttempts < 2) return Promise.resolve(new Response('down', { status: 503 }));
                return Promise.resolve(new Response('ok', { status: 200 }));
            });
            const statusRes = await mwStatus.execute(url, init);
            expect(statusRes.status).toBe(200);
            expect(statusAttempts).toBe(2);
        }
    });

    it('honors Retry-After HTTP-date header and caps against maxRetryDelayMs', async () => {
        const nowMs = Date.parse('2026-01-01T00:00:00Z');
        const sleeps: number[] = [];
        let calls = 0;
        const mw = makeMiddleware(
            () => {
                calls += 1;
                if (calls === 1) {
                    return Promise.resolve(
                        new Response('slow down', {
                            status: 429,
                            headers: {
                                Date: new Date(nowMs).toUTCString(),
                                'Retry-After': new Date(nowMs + 2_000).toUTCString(),
                            },
                        }),
                    );
                }
                return Promise.resolve(new Response('ok', { status: 200 }));
            },
            {
                context: makeContext(nowMs),
                maxRetries: 1,
                maxRetryDelayMs: 5_000,
                sleep: (ms) => {
                    sleeps.push(ms);
                    return Promise.resolve();
                },
            },
        );

        const res = await mw.execute('https://api.acme.test/op', { method: 'GET' });
        expect(res.status).toBe(200);
        expect(sleeps).toEqual([2_000]);
    });

    it('enforces one logical total timeout even when custom credentials or fetch ignore AbortSignal', async () => {
        // Initial credential resolution ignores signal
        const mwInitial = makeMiddleware(() => Promise.resolve(new Response('ok', { status: 200 })), {
            credentials: {
                resolve: () => new Promise<AccessToken>(() => {}),
            },
            timeoutMs: 40,
        });

        await expect(
            mwInitial.execute('https://api.acme.test/op', { method: 'GET' }),
        ).rejects.toMatchObject({
            name: 'TimeoutError',
        });

        // 401 replacement credential resolution ignores signal
        let resolveCount = 0;
        const mw401 = makeMiddleware(() => Promise.resolve(new Response('unauth', { status: 401 })), {
            credentials: {
                resolve: () => {
                    resolveCount += 1;
                    if (resolveCount === 1) return Promise.resolve(makeToken('first'));
                    return new Promise<AccessToken>(() => {});
                },
            },
            timeoutMs: 40,
        });

        await expect(
            mw401.execute('https://api.acme.test/op', { method: 'GET' }),
        ).rejects.toMatchObject({
            name: 'TimeoutError',
        });

        // Downstream fetch / middleware ignores signal and resolves late -> times out & cancels late body
        let bodyCancelled = false;
        let releaseLateResponse!: () => void;
        const lateBodyCancelled = new Promise<void>((resolve) => {
            releaseLateResponse = resolve;
        });
        const mwSlowFetch = makeMiddleware(
            () =>
                new Promise<Response>((resolve) => {
                    setTimeout(() => {
                        const stream = new ReadableStream({
                            cancel() {
                                bodyCancelled = true;
                                releaseLateResponse();
                            },
                        });
                        resolve(new Response(stream, { status: 200 }));
                    }, 180);
                }),
            { timeoutMs: 20, maxRetries: 0 },
        );

        const started = Date.now();
        await expect(
            mwSlowFetch.execute('https://api.acme.test/op', { method: 'GET' }),
        ).rejects.toMatchObject({
            name: 'TimeoutError',
        });
        expect(Date.now() - started).toBeLessThan(140);
        await lateBodyCancelled;
        expect(bodyCancelled).toBe(true);
    });

    it('keeps the deadline active through response body consumption and cancels stalled bodies', async () => {
        const encoder = new TextEncoder();

        // 1. 200 response with immediate headers and delayed JSON body
        let okCancelled = false;
        let okTimer: ReturnType<typeof setTimeout> | undefined;
        const mwSlowBody = makeMiddleware(
            () => {
                const stream = new ReadableStream<Uint8Array>({
                    start(controller) {
                        okTimer = setTimeout(() => {
                            controller.enqueue(encoder.encode('{"ok":true}'));
                            controller.close();
                        }, 200);
                    },
                    cancel() {
                        okCancelled = true;
                        if (okTimer !== undefined) clearTimeout(okTimer);
                    },
                });
                return Promise.resolve(
                    new Response(stream, {
                        status: 200,
                        headers: { 'content-type': 'application/json' },
                    }),
                );
            },
            { timeoutMs: 25, maxRetries: 0 },
        );

        const okStarted = Date.now();
        const okRes = await mwSlowBody.execute('https://api.acme.test/op', { method: 'GET' });
        await expect(okRes.json()).rejects.toMatchObject({ name: 'TimeoutError' });
        expect(Date.now() - okStarted).toBeLessThan(150);
        expect(okCancelled).toBe(true);

        // 2. Non-2xx JSON response through ProblemDetailsMiddleware also times out instead of returning HttpResponseError
        let errCancelled = false;
        let errTimer: ReturnType<typeof setTimeout> | undefined;
        const problemMw = new ProblemDetailsMiddleware();
        problemMw.next = makeMiddleware(
            () => {
                const stream = new ReadableStream<Uint8Array>({
                    start(controller) {
                        errTimer = setTimeout(() => {
                            controller.enqueue(
                                encoder.encode('{"code":"internal","detail":"late error"}'),
                            );
                            controller.close();
                        }, 200);
                    },
                    cancel() {
                        errCancelled = true;
                        if (errTimer !== undefined) clearTimeout(errTimer);
                    },
                });
                return Promise.resolve(
                    new Response(stream, {
                        status: 500,
                        headers: { 'content-type': 'application/problem+json' },
                    }),
                );
            },
            { timeoutMs: 25, maxRetries: 0 },
        );

        const errStarted = Date.now();
        await expect(
            problemMw.execute('https://api.acme.test/op', { method: 'GET' }),
        ).rejects.toMatchObject({ name: 'TimeoutError' });
        expect(Date.now() - errStarted).toBeLessThan(150);
        expect(errCancelled).toBe(true);
    });

    it('preserves Fetch response url, redirected, and type metadata through finite timeouts and HttpResponseError', async () => {
        const server = createServer((req, res) => {
            if (req.url === '/redirect') {
                res.writeHead(302, { Location: '/final' });
                res.end();
                return;
            }
            if (req.url === '/final') {
                res.writeHead(200, { 'Content-Type': 'application/json' });
                res.end('{"ok":true}');
                return;
            }
            res.writeHead(502, { 'Content-Type': 'text/html' });
            res.end('<html>bad gateway</html>');
        });
        await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
        const { port } = server.address() as AddressInfo;
        const baseUrl = `http://127.0.0.1:${port.toString()}`;

        try {
            const transportMw = makeMiddleware((url, init) => fetch(url, init), {
                timeoutMs: 5_000,
                maxRetries: 0,
            });

            const res = await transportMw.execute(`${baseUrl}/redirect`, { method: 'GET' });
            expect(res.url).toBe(`${baseUrl}/final`);
            expect(res.redirected).toBe(true);
            expect(res.type).toBe('basic');

            const cloned = res.clone();
            expect(cloned.url).toBe(`${baseUrl}/final`);
            expect(cloned.redirected).toBe(true);
            expect(cloned.type).toBe('basic');
            expect(await cloned.json()).toEqual({ ok: true });
            expect(await res.json()).toEqual({ ok: true });

            const problemMw = new ProblemDetailsMiddleware();
            problemMw.next = transportMw;
            let caught: unknown;
            try {
                await problemMw.execute(`${baseUrl}/bad-gateway`, { method: 'GET' });
            } catch (error) {
                caught = error;
            }
            expect(caught).toBeInstanceOf(HttpResponseError);
            const httpErr = caught as HttpResponseError;
            expect(httpErr.response.url).toBe(`${baseUrl}/bad-gateway`);
            expect(httpErr.response.type).toBe('basic');
            expect(httpErr.response.redirected).toBe(false);
            expect(await httpErr.response.text()).toBe('<html>bad gateway</html>');
        } finally {
            await new Promise<void>((resolve, reject) =>
                server.close((err) => (err ? reject(err) : resolve())),
            );
        }
    });

    it('propagates a caller-supplied Error abort reason while reading a streamed JSON error body', async () => {
        const controller = new AbortController();
        const reason = new Error('route changed');
        let bodyCancelled = false;

        const problemMw = new ProblemDetailsMiddleware();
        problemMw.next = makeMiddleware(
            () => {
                const stream = new ReadableStream<Uint8Array>({
                    cancel() {
                        bodyCancelled = true;
                    },
                });
                queueMicrotask(() => controller.abort(reason));
                return Promise.resolve(
                    new Response(stream, {
                        status: 422,
                        headers: { 'content-type': 'application/problem+json' },
                    }),
                );
            },
            { timeoutMs: Number.POSITIVE_INFINITY, maxRetries: 0 },
        );

        await expect(
            problemMw.execute('https://api.acme.test/op', {
                method: 'POST',
                signal: controller.signal,
            }),
        ).rejects.toBe(reason);
        expect(bodyCancelled).toBe(true);
    });

    it('keeps a completed HttpResponseError stable in parseHttpError after abort or deadline expiry', async () => {
        for (const scenario of [
            {
                contentType: 'text/html',
                body: '<html>bad gateway</html>',
                readBody: true,
            },
            {
                contentType: 'application/json',
                body: '{"ok":false}',
                readBody: true,
            },
            {
                contentType: 'application/json',
                body: 'not valid json',
                readBody: false,
            },
        ]) {
            const controller = new AbortController();
            const problemMw = new ProblemDetailsMiddleware();
            problemMw.next = makeMiddleware(
                () =>
                    Promise.resolve(
                        new Response(scenario.body, {
                            status: 502,
                            headers: { 'content-type': scenario.contentType },
                        }),
                    ),
                { timeoutMs: 30, maxRetries: 0 },
            );

            let caught: unknown;
            try {
                await problemMw.execute('https://api.acme.test/op', {
                    method: 'POST',
                    signal: controller.signal,
                });
            } catch (error) {
                caught = error;
            }

            expect(caught).toBeInstanceOf(HttpResponseError);
            const httpErr = caught as HttpResponseError;
            if (scenario.readBody) {
                expect(await httpErr.response.text()).toBe(scenario.body);
            }
            expect(await parseHttpError(httpErr)).toBe(httpErr);

            controller.abort(new Error('late abort'));
            expect(await parseHttpError(httpErr)).toBe(httpErr);
        }
    });

    it('PlatformJsonSerializationWriter rejects NaN and Infinity scalars and nested untyped numbers', () => {
        const writer = new PlatformJsonSerializationWriter();
        expect(() => writer.writeNumberValue('x', Number.NaN)).toThrow(RangeError);
        expect(() => writer.writeNumberValue('x', Number.POSITIVE_INFINITY)).toThrow(RangeError);
        expect(() => writer.writeNumberValue('x', Number.NEGATIVE_INFINITY)).toThrow(RangeError);

        expect(() =>
            writer.writeObjectValue('document', {
                value: { threshold: Number.NaN },
            } as unknown as never),
        ).toThrow(RangeError);
        expect(() =>
            writer.writeObjectValue('document', {
                list: [1, Number.POSITIVE_INFINITY],
            } as unknown as never),
        ).toThrow(RangeError);
        expect(() =>
            writer.writeAdditionalData({
                nested: { limit: Number.NEGATIVE_INFINITY },
            }),
        ).toThrow(RangeError);
    });
});
