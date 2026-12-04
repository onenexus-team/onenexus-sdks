import { afterEach, describe, expect, it, vi } from 'vitest';

import {
    type AccessToken,
    type ClientContext,
    type Credentials,
    SystemClock,
} from '../../src/credentials/credentials.js';
import { PlatformJsonSerializationWriter } from '../../src/http/json-serialization.js';
import { IDEMPOTENCY_KEY_HEADER } from '../../src/http/options.js';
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

    it('retries 401 only when credentials.resolve returns a different token', async () => {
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
    });

    it('does not retry network errors on POST without an idempotency key, but retries GET and keyed POST', async () => {
        let unkeyedPostAttempts = 0;
        const mwUnkeyed = makeMiddleware(() => {
            unkeyedPostAttempts += 1;
            return Promise.reject(new TypeError('network reset'));
        });
        await expect(
            mwUnkeyed.execute('https://api.acme.test/mutate', { method: 'POST' }),
        ).rejects.toThrow(/network reset/);
        expect(unkeyedPostAttempts).toBe(1);

        for (const [url, init] of [
            [
                'https://api.acme.test/mutate',
                { method: 'POST', headers: { [IDEMPOTENCY_KEY_HEADER]: 'valid-idempotency-key-1234' } },
            ],
            ['https://api.acme.test/read', { method: 'GET' }],
        ] as const) {
            let attempts = 0;
            const mw = makeMiddleware(() => {
                attempts += 1;
                if (attempts < 2) return Promise.reject(new TypeError('network reset'));
                return Promise.resolve(new Response('ok', { status: 200 }));
            });
            const res = await mw.execute(url, init);
            expect(res.status).toBe(200);
            expect(attempts).toBe(2);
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

    it('enforces one logical total timeout across credential resolution and HTTP attempts', async () => {
        const mw = makeMiddleware(() => Promise.resolve(new Response('ok', { status: 200 })), {
            credentials: {
                resolve: (_ctx, signal) =>
                    new Promise((_resolve, reject) => {
                        signal?.addEventListener(
                            'abort',
                            () => {
                                const reason: unknown = signal.reason;
                                reject(
                                    reason instanceof Error
                                        ? reason
                                        : new DOMException('Timed out', 'TimeoutError'),
                                );
                            },
                            { once: true },
                        );
                    }),
            },
            timeoutMs: 40,
        });

        await expect(mw.execute('https://api.acme.test/op', { method: 'GET' })).rejects.toMatchObject({
            name: 'TimeoutError',
        });
    });

    it('PlatformJsonSerializationWriter rejects NaN and Infinity numbers', () => {
        const writer = new PlatformJsonSerializationWriter();
        expect(() => writer.writeNumberValue('x', Number.NaN)).toThrow(RangeError);
        expect(() => writer.writeNumberValue('x', Number.POSITIVE_INFINITY)).toThrow(RangeError);
        expect(() => writer.writeNumberValue('x', Number.NEGATIVE_INFINITY)).toThrow(RangeError);
    });
});
