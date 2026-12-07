import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { afterEach, describe, expect, it } from 'vitest';

import {
    type AccessToken,
    AuthenticationError,
    type ClientContext,
    SystemClock,
} from '../../src/credentials/credentials.js';
import {
    isUnauthorizedError,
    TokenCache,
    toTokenGrant,
} from '../../src/credentials/internal/oidc-bridge.js';
import { TokenGrantCredentials } from '../../src/credentials/token-credentials.js';
import { PlatformTransportMiddleware } from '../../src/http/transport-middleware.js';
import { WorkloadIdentityFileCredentials } from '../../src/node/workload-identity-file.js';
import { OneNexusSdk } from '../../src/sdk.js';

type CachedEntry = { token: AccessToken; lifetimeMs: number };

function deferred<T>() {
    let resolve!: (value: T) => void;
    let reject!: (reason: unknown) => void;
    const promise = new Promise<T>((res, rej) => {
        resolve = res;
        reject = rej;
    });
    return { promise, resolve, reject };
}

function makeContext(nowMs = 1_700_000_000_000, refreshLeewayMs = 30_000): ClientContext {
    return { clock: new SystemClock(() => nowMs), refreshLeewayMs };
}

function makeEntry(accessToken: string, nowMs: number, lifetimeMs = 600_000): CachedEntry {
    return {
        token: { accessToken, tokenType: 'Bearer', expiresAt: new Date(nowMs + lifetimeMs) },
        lifetimeMs,
    };
}

describe('TokenCache single-flight resilience', () => {
    it('lets one caller abort without cancelling the shared refresh for other callers', async () => {
        const cache = new TokenCache();
        const ctx = makeContext();
        const gate = deferred<CachedEntry>();
        let calls = 0;

        const controller = new AbortController();
        const caller1 = cache.resolve(ctx, 30_000, controller.signal, () => {
            calls += 1;
            return gate.promise;
        });
        const caller2 = cache.resolve(ctx, 30_000, undefined, () => {
            calls += 1;
            return gate.promise;
        });

        controller.abort(new DOMException('caller 1 cancelled', 'AbortError'));
        await expect(caller1).rejects.toThrow(/caller 1 cancelled/);

        const entry = makeEntry('shared-fresh', ctx.clock.serverNow());
        gate.resolve(entry);

        await expect(caller2).resolves.toEqual(entry.token);
        expect(calls).toBe(1);
    });

    it('does not trigger an unhandledRejection when an abandoned refresh fails, and recovers next call', async () => {
        const unhandled: unknown[] = [];
        const onUnhandled = (reason: unknown) => {
            unhandled.push(reason);
        };
        process.on('unhandledRejection', onUnhandled);
        try {
            const cache = new TokenCache();
            const ctx = makeContext();
            const gate = deferred<CachedEntry>();
            let calls = 0;

            const controller = new AbortController();
            const caller1 = cache.resolve(ctx, 30_000, controller.signal, () => {
                calls += 1;
                return gate.promise;
            });

            controller.abort(new DOMException('cancelled', 'AbortError'));
            await expect(caller1).rejects.toThrow(/cancelled/);

            gate.reject(new Error('upstream down'));
            await new Promise((r) => setTimeout(r, 20));
            expect(unhandled).toEqual([]);

            const recovered = makeEntry('recovered', ctx.clock.serverNow());
            const result = await cache.resolve(ctx, 30_000, undefined, () => {
                calls += 1;
                return Promise.resolve(recovered);
            });
            expect(result).toEqual(recovered.token);
            expect(calls).toBe(2);
        } finally {
            process.off('unhandledRejection', onUnhandled);
        }
    });

    it('caps effective refresh leeway at lifetime / 2 for short-lived tokens', async () => {
        let nowMs = 1_700_000_000_000;
        const ctx: ClientContext = { clock: new SystemClock(() => nowMs), refreshLeewayMs: 30_000 };
        const cache = new TokenCache();
        let refreshes = 0;

        const mint = () => {
            refreshes += 1;
            return Promise.resolve(makeEntry(`tok-${refreshes}`, nowMs, 20_000));
        };

        expect((await cache.resolve(ctx, 30_000, undefined, mint)).accessToken).toBe('tok-1');

        // At +5s, 15s remain (> min(30s, 20s/2) = 10s) -> cached token stays fresh.
        nowMs += 5_000;
        const stillFresh = await cache.resolve(ctx, 30_000, undefined, () =>
            Promise.reject(new Error('should not refresh yet')),
        );
        expect(stillFresh.accessToken).toBe('tok-1');
        expect(refreshes).toBe(1);

        // At +11s, 9s remain (<= 10s) -> refreshes.
        nowMs += 6_000;
        expect((await cache.resolve(ctx, 30_000, undefined, mint)).accessToken).toBe('tok-2');
        expect(refreshes).toBe(2);
    });
});

describe('TokenCache renewal window and invalidation', () => {
    const HOUR_MS = 3_600_000;
    const START_MS = 1_700_000_000_000;
    /** Lets settled refreshes run their handlers; no real-time wait. */
    const flush = () => new Promise<void>((resolve) => setImmediate(resolve));

    /** A cache holding `tok-1` (lifetime `lifetimeMs`, stored at `START_MS`) and a settable clock. */
    async function seeded(lifetimeMs = HOUR_MS, refreshLeewayMs = 30_000) {
        const state = { nowMs: START_MS };
        const ctx: ClientContext = {
            clock: new SystemClock(() => state.nowMs),
            refreshLeewayMs,
        };
        const cache = new TokenCache();
        await cache.resolve(ctx, refreshLeewayMs, undefined, () =>
            Promise.resolve(makeEntry('tok-1', START_MS, lifetimeMs)),
        );
        let refreshes = 0;
        const counting = (next: () => Promise<CachedEntry>) => () => {
            refreshes += 1;
            return next();
        };
        return {
            ctx,
            cache,
            /** Sets the clock to `remainingMs` before `tok-1` expires. */
            leftOnToken: (remainingMs: number) => {
                state.nowMs = START_MS + lifetimeMs - remainingMs;
            },
            advance: (byMs: number) => {
                state.nowMs += byMs;
            },
            now: () => state.nowMs,
            refreshes: () => refreshes,
            resolve: (refresh: () => Promise<CachedEntry>) =>
                cache.resolve(ctx, refreshLeewayMs, undefined, counting(refresh)),
        };
    }

    it('returns the current token inside the renewal window while one background refresh runs', async () => {
        const t = await seeded();
        t.leftOnToken(4 * 60_000);
        const gate = deferred<CachedEntry>();

        const tokens = await Promise.all([
            t.resolve(() => gate.promise),
            t.resolve(() => gate.promise),
            t.resolve(() => gate.promise),
        ]);
        expect(tokens.map((token) => token.accessToken)).toEqual(['tok-1', 'tok-1', 'tok-1']);
        expect(t.refreshes()).toBe(1);

        gate.resolve(makeEntry('tok-2', t.now(), HOUR_MS));
        await flush();
        const renewed = await t.resolve(() => Promise.reject(new Error('should not refresh')));
        expect(renewed.accessToken).toBe('tok-2');
        expect(t.refreshes()).toBe(1);
    });

    it('keeps the token when a renewal fails, with no unhandled rejection, and retries only after 10 s', async () => {
        const unhandled: unknown[] = [];
        const onUnhandled = (reason: unknown) => {
            unhandled.push(reason);
        };
        process.on('unhandledRejection', onUnhandled);
        try {
            const t = await seeded();
            t.leftOnToken(4 * 60_000);
            const failing = () => Promise.reject(new Error('CAS down'));

            expect((await t.resolve(failing)).accessToken).toBe('tok-1');
            await flush();
            expect(t.refreshes()).toBe(1);
            expect(unhandled).toEqual([]);

            t.advance(9_999);
            expect((await t.resolve(failing)).accessToken).toBe('tok-1');
            await flush();
            expect(t.refreshes()).toBe(1);

            t.advance(1);
            const recovered = makeEntry('tok-2', t.now(), HOUR_MS);
            expect((await t.resolve(() => Promise.resolve(recovered))).accessToken).toBe('tok-1');
            await flush();
            expect(t.refreshes()).toBe(2);
            expect((await t.resolve(failing)).accessToken).toBe('tok-2');
            expect(unhandled).toEqual([]);
        } finally {
            process.off('unhandledRejection', onUnhandled);
        }
    });

    it('measures the 10 s hold-off after a failed renewal on the clock that saw the failure', async () => {
        const t = await seeded();
        t.leftOnToken(4 * 60_000);
        await t.resolve(() => Promise.reject(new Error('token source down')));
        await flush();
        expect(t.refreshes()).toBe(1);

        // Another context sharing the cache reads a clock 60 s ahead; the failure is still 0 s old.
        const ahead: ClientContext = {
            clock: new SystemClock(() => t.now() + 60_000),
            refreshLeewayMs: 30_000,
        };
        let attempts = 0;
        await t.cache.resolve(ahead, 30_000, undefined, () => {
            attempts += 1;
            return Promise.reject(new Error('token source down'));
        });
        await flush();
        expect(attempts).toBe(0);
    });

    it('makes every caller wait for the refresh and get its error at the leeway, even right after a failed renewal', async () => {
        const t = await seeded();
        t.leftOnToken(35_000);
        expect((await t.resolve(() => Promise.reject(new Error('first outage')))).accessToken).toBe(
            'tok-1',
        );
        await flush();

        t.advance(5_000); // 30 s left: not usable any more, the 10 s retry interval does not apply
        const gate = deferred<CachedEntry>();
        const callers = [t.resolve(() => gate.promise), t.resolve(() => gate.promise)];
        gate.reject(new Error('CAS down'));
        for (const caller of callers) await expect(caller).rejects.toThrow('CAS down');
        expect(t.refreshes()).toBe(2);
    });

    it('does not renew a short-lived token early: both windows clamp to half its lifetime', async () => {
        const t = await seeded(60_000);
        t.leftOnToken(30_001);
        expect((await t.resolve(() => Promise.reject(new Error('too early')))).accessToken).toBe(
            'tok-1',
        );
        await flush();
        expect(t.refreshes()).toBe(0);

        t.leftOnToken(30_000);
        const next = makeEntry('tok-2', t.now(), 60_000);
        expect((await t.resolve(() => Promise.resolve(next))).accessToken).toBe('tok-2');
        expect(t.refreshes()).toBe(1);
    });

    it('has no renewal window when the refresh leeway is 5 minutes or more', async () => {
        const t = await seeded(HOUR_MS, 5 * 60_000);
        t.leftOnToken(5 * 60_000 + 1);
        expect((await t.resolve(() => Promise.reject(new Error('too early')))).accessToken).toBe(
            'tok-1',
        );
        await flush();
        expect(t.refreshes()).toBe(0);
    });

    it('starts no renewal when the credential cannot refresh', async () => {
        const nowMs = START_MS;
        const ctx = makeContext(nowMs);
        const token = makeEntry('static', nowMs, 4 * 60_000).token;
        const cache = new TokenCache(token, () => false);
        let refreshes = 0;

        const resolved = await cache.resolve(ctx, 30_000, undefined, () => {
            refreshes += 1;
            return Promise.reject(new Error('cannot refresh'));
        });
        await flush();
        expect(resolved).toBe(token);
        expect(refreshes).toBe(0);
    });

    it('invalidate() drops the cached token only once it is 10 s old, never starting a refresh itself', async () => {
        const t = await seeded();
        const tok1 = makeEntry('tok-1', START_MS, HOUR_MS).token;
        const next = makeEntry('tok-2', START_MS, HOUR_MS);

        t.advance(9_999);
        t.cache.invalidate(tok1);
        expect((await t.resolve(() => Promise.resolve(next))).accessToken).toBe('tok-1');

        t.advance(1);
        t.cache.invalidate({ ...tok1, accessToken: 'another-token' });
        expect((await t.resolve(() => Promise.resolve(next))).accessToken).toBe('tok-1');

        t.cache.invalidate(tok1);
        await flush();
        expect(t.refreshes()).toBe(0);
        expect(t.cache.token?.accessToken).toBe('tok-1');
        expect((await t.resolve(() => Promise.resolve(next))).accessToken).toBe('tok-2');
        expect(t.refreshes()).toBe(1);

        // The newly stored token is young, so invalidating it right away is a no-op.
        t.cache.invalidate(next.token);
        expect((await t.resolve(() => Promise.reject(new Error('no refresh')))).accessToken).toBe(
            'tok-2',
        );
        expect(t.refreshes()).toBe(1);
    });

    it('invalidate() counts a token stored more than 10 s ahead of a clock set back as old', async () => {
        const t = await seeded();
        const tok1 = makeEntry('tok-1', START_MS, HOUR_MS).token;

        t.advance(-60_000);
        t.cache.invalidate(tok1);
        const next = makeEntry('tok-2', START_MS, HOUR_MS);
        expect((await t.resolve(() => Promise.resolve(next))).accessToken).toBe('tok-2');
    });

    it('invalidate() treats a token given at construction as old and ignores it when the credential cannot refresh', async () => {
        const ctx = makeContext(START_MS);
        const initial = makeEntry('initial', START_MS, HOUR_MS).token;
        const replacement = makeEntry('replacement', START_MS, HOUR_MS);

        const refreshable = new TokenCache(initial);
        refreshable.invalidate(initial);
        const renewed = await refreshable.resolve(ctx, 30_000, undefined, () =>
            Promise.resolve(replacement),
        );
        expect(renewed.accessToken).toBe('replacement');

        const fixed = new TokenCache(initial, () => false);
        fixed.invalidate(initial);
        expect(fixed.fresh(ctx, 30_000)).toBe(initial);
    });
});

describe('toTokenGrant strict validation', () => {
    const clock = new SystemClock(() => 1_700_000_000_000);

    it('distinguishes omitted vs explicit null fields and enforces exact case-sensitive names', () => {
        const prior = { refreshToken: 'rt-1', idToken: 'id-1', scopes: ['openid', 'cas'] };

        const carried = toTokenGrant({ access_token: 'at-1' }, clock, prior);
        expect(carried).toMatchObject({
            token: { accessToken: 'at-1', tokenType: 'Bearer' },
            lifetimeMs: 3_600_000,
            refreshToken: 'rt-1',
            idToken: 'id-1',
            scopes: ['openid', 'cas'],
        });

        const cleared = toTokenGrant(
            {
                access_token: 'at-2',
                token_type: 'bearer',
                expires_in: 120,
                refresh_token: null,
                id_token: null,
                scope: null,
            },
            clock,
            prior,
        );
        expect(cleared.refreshToken).toBeUndefined();
        expect(cleared.idToken).toBeUndefined();
        expect(cleared.scopes).toEqual([]);
        expect(cleared.lifetimeMs).toBe(120_000);

        const invalidCases: Array<[Record<string, unknown>, RegExp]> = [
            [{ access_token: 'at', expires_in: null }, /expires_in/],
            [{ access_token: 'at', expires_in: Number.NaN }, /expires_in/],
            [{ access_token: 'at', expires_in: 0 }, /expires_in/],
            [{ access_token: 'at', expires_in: '3600' }, /expires_in/],
            [{ access_token: 'at', token_type: null }, /token_type/],
            [{ access_token: 'at', token_type: 'DPoP' }, /token_type/],
            [{ access_token: '   ' }, /access_token/],
            [{ ACCESS_TOKEN: 'at' }, /access_token/],
        ];
        for (const [payload, pattern] of invalidCases) {
            expect(() => toTokenGrant(payload, clock)).toThrow(pattern);
        }
    });

    it('classifies OAuth 400 invalid_grant / invalid_client as unauthorized', () => {
        expect(isUnauthorizedError({ status: 400, error: 'invalid_grant' })).toBe(true);
        expect(isUnauthorizedError({ status: 400, error: 'INVALID_CLIENT' })).toBe(true);
        expect(isUnauthorizedError({ status: 500, error: 'server_error' })).toBe(false);
    });
});

describe('OIDC discovery recovery, OAuth 400 fail-fast, and Date skew correction', () => {
    const tempDirs: string[] = [];

    afterEach(async () => {
        await Promise.all(tempDirs.splice(0).map((dir) => rm(dir, { recursive: true, force: true })));
    });

    it('recovers after a failed discovery and corrects clock skew from a rejected exchange Date header', async () => {
        const keyPair = await crypto.subtle.generateKey(
            { name: 'ECDSA', namedCurve: 'P-256' },
            true,
            ['sign', 'verify'],
        );
        let discoveryAttempts = 0;
        let tokenAttempts = 0;
        const assertionIats: number[] = [];

        const localNowMs = Date.parse('2026-01-01T00:00:00Z');
        const serverNowMs = Date.parse('2026-01-01T00:10:00Z');
        const context = makeContext(localNowMs);

        const sdk = new OneNexusSdk({
            context,
            fetch: (url, init) => {
                if (url.endsWith('/.well-known/openid-configuration')) {
                    discoveryAttempts += 1;
                    if (discoveryAttempts === 1) {
                        return Promise.resolve(new Response('down', { status: 503 }));
                    }
                    return Promise.resolve(
                        Response.json({
                            issuer: 'https://auth.acme.test',
                            token_endpoint: 'https://auth.acme.test/oauth/token',
                        }),
                    );
                }
                tokenAttempts += 1;
                const rawBody =
                    typeof init.body === 'string'
                        ? init.body
                        : init.body instanceof URLSearchParams
                          ? init.body.toString()
                          : '';
                const assertion = new URLSearchParams(rawBody).get('client_assertion') ?? '';
                const payload = JSON.parse(
                    Buffer.from(assertion.split('.')[1] ?? '', 'base64url').toString('utf8'),
                ) as { iat: number };
                assertionIats.push(payload.iat);

                if (tokenAttempts === 1) {
                    return Promise.resolve(
                        Response.json(
                            { error: 'invalid_client', error_description: 'clock skewed' },
                            {
                                status: 400,
                                headers: { Date: new Date(serverNowMs).toUTCString() },
                            },
                        ),
                    );
                }
                return Promise.resolve(
                    Response.json(
                        { access_token: 'at-ok', token_type: 'Bearer', expires_in: 300 },
                        { status: 200, headers: { Date: new Date(serverNowMs).toUTCString() } },
                    ),
                );
            },
        });

        const creds = sdk.createPrivateKeyJwtCredentials({
            issuer: 'https://auth.acme.test',
            clientId: 'client-1',
            signingKey: keyPair.privateKey,
            signingKeyId: 'kid-1',
        });

        await expect(creds.resolve(context)).rejects.toThrow();
        expect(discoveryAttempts).toBe(1);

        await expect(creds.resolve(context)).rejects.toBeInstanceOf(AuthenticationError);
        expect(discoveryAttempts).toBe(2);
        expect(assertionIats[0]).toBe(Math.floor(localNowMs / 1_000));

        const tok = await creds.resolve(context);
        expect(tok.accessToken).toBe('at-ok');
        expect(discoveryAttempts).toBe(2);
        expect(assertionIats[1]).toBe(Math.floor(serverNowMs / 1_000));
    });

    it('does not retry OAuth 400 invalid_grant in PlatformTransportMiddleware', async () => {
        let tokenCalls = 0;
        const sdk = new OneNexusSdk({
            fetch: () => {
                tokenCalls += 1;
                return Promise.resolve(
                    Response.json(
                        { error: 'invalid_grant', error_description: 'revoked' },
                        { status: 400 },
                    ),
                );
            },
        });

        const creds = new TokenGrantCredentials({
            sdk,
            clientId: 'client-1',
            refreshToken: 'rt-revoked',
            serverMetadata: {
                issuer: 'https://auth.acme.test',
                token_endpoint: 'https://auth.acme.test/oauth/token',
            },
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });

        const mw = new PlatformTransportMiddleware({
            credentials: creds,
            context: sdk.context,
            maxRetries: 2,
            sleep: () => Promise.resolve(),
        });
        mw.next = { next: undefined, execute: () => Promise.resolve(new Response('ok', { status: 200 })) };

        await expect(mw.execute('https://api.acme.test/op', { method: 'GET' })).rejects.toBeInstanceOf(
            AuthenticationError,
        );
        expect(tokenCalls).toBe(1);
    });

    it('WorkloadIdentityFileCredentials rejects empty token file, mismatched issuer, and bad token_endpoint', async () => {
        const dir = await mkdtemp(join(tmpdir(), 'nx-wi-'));
        tempDirs.push(dir);
        const emptyPath = join(dir, 'empty');
        await writeFile(emptyPath, '   \n');
        const validPath = join(dir, 'token');
        await writeFile(validPath, 'eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrbG9hZCJ9.sig');

        const ctx = makeContext();

        const emptyCreds = new WorkloadIdentityFileCredentials({
            tokenPath: emptyPath,
            serverMetadata: {
                issuer: 'https://auth.acme.test',
                token_endpoint: 'https://auth.acme.test/oauth/token',
            },
        });
        await expect(emptyCreds.resolve(ctx)).rejects.toThrow(/empty/i);

        let discoveryCalls = 0;
        const mismatchSdk = new OneNexusSdk({
            fetch: () => {
                discoveryCalls += 1;
                return Promise.resolve(
                    Response.json(
                        discoveryCalls === 1
                            ? {
                                  issuer: 'https://evil.other.test',
                                  token_endpoint: 'https://evil.other.test/oauth/token',
                              }
                            : {
                                  issuer: 'https://auth.acme.test',
                                  token_endpoint: 'http://insecure.acme.test/oauth/token',
                              },
                    ),
                );
            },
        });
        const wiCreds = new WorkloadIdentityFileCredentials({
            sdk: mismatchSdk,
            issuer: 'https://auth.acme.test',
            tokenPath: validPath,
        });
        await expect(wiCreds.resolve(ctx)).rejects.toThrow(/issuer does not match/i);
        await expect(wiCreds.resolve(ctx)).rejects.toThrow(/HTTPS URL/);
        expect(discoveryCalls).toBe(2);
    });

    it('validates raw refreshTokenGrant payloads: clears explicit null refresh_token and rejects string expires_in', async () => {
        const context = makeContext();

        // Explicit null clears prior refreshToken, idToken, and scopes.
        const clearSdk = new OneNexusSdk({
            context,
            fetch: () =>
                Promise.resolve(
                    Response.json({
                        access_token: 'at-refreshed',
                        token_type: 'Bearer',
                        expires_in: 300,
                        refresh_token: null,
                        id_token: null,
                        scope: null,
                    }),
                ),
        });
        const clearingCreds = clearSdk.createTokenGrantCredentials({
            clientId: 'client-1',
            refreshToken: 'rt-old',
            idToken: 'id-old',
            scopes: ['openid'],
            serverMetadata: {
                issuer: 'https://auth.acme.test',
                token_endpoint: 'https://auth.acme.test/oauth/token',
            },
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        const refreshed = await clearingCreds.resolve(context);
        expect(refreshed.accessToken).toBe('at-refreshed');
        expect(clearingCreds.snapshot().refreshToken).toBeUndefined();
        expect(clearingCreds.idToken).toBeUndefined();
        expect(clearingCreds.scopes).toEqual([]);

        // String expires_in must be rejected instead of silently coerced by openid-client.
        const coercedSdk = new OneNexusSdk({
            context,
            fetch: () =>
                Promise.resolve(
                    Response.json({
                        access_token: 'at-coerced',
                        token_type: 'Bearer',
                        expires_in: '300',
                    }),
                ),
        });
        const strictCreds = coercedSdk.createTokenGrantCredentials({
            clientId: 'client-1',
            refreshToken: 'rt-1',
            serverMetadata: {
                issuer: 'https://auth.acme.test',
                token_endpoint: 'https://auth.acme.test/oauth/token',
            },
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        await expect(strictCreds.resolve(context)).rejects.toThrow(/expires_in/);
    });

    it('defaults omitted token_type to Bearer consistently across token-grant, private-key-jwt, and workload-identity flows', async () => {
        const context = makeContext();
        const serverMetadata = {
            issuer: 'https://auth.acme.test',
            token_endpoint: 'https://auth.acme.test/oauth/token',
        };
        const sdk = new OneNexusSdk({
            context,
            fetch: () =>
                Promise.resolve(
                    Response.json({
                        access_token: 'at-no-type',
                        expires_in: 300,
                    }),
                ),
        });

        // 1. TokenGrantCredentials
        const tokenGrant = sdk.createTokenGrantCredentials({
            clientId: 'client-1',
            refreshToken: 'rt-1',
            serverMetadata,
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        await expect(tokenGrant.resolve(context)).resolves.toMatchObject({
            accessToken: 'at-no-type',
            tokenType: 'Bearer',
        });

        // 2. PrivateKeyJwtCredentials
        const keyPair = await crypto.subtle.generateKey(
            { name: 'ECDSA', namedCurve: 'P-256' },
            true,
            ['sign', 'verify'],
        );
        const pkJwt = sdk.createPrivateKeyJwtCredentials({
            clientId: 'client-1',
            signingKey: keyPair.privateKey,
            signingKeyId: 'kid-1',
            serverMetadata,
        });
        await expect(pkJwt.resolve(context)).resolves.toMatchObject({
            accessToken: 'at-no-type',
            tokenType: 'Bearer',
        });

        // 3. WorkloadIdentityFileCredentials
        const dir = await mkdtemp(join(tmpdir(), 'nx-wi-type-'));
        tempDirs.push(dir);
        const tokenPath = join(dir, 'token');
        await writeFile(tokenPath, 'eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrbG9hZCJ9.sig');
        const wi = new WorkloadIdentityFileCredentials({
            sdk,
            tokenPath,
            serverMetadata,
        });
        await expect(wi.resolve(context)).resolves.toMatchObject({
            accessToken: 'at-no-type',
            tokenType: 'Bearer',
        });

        // Explicit invalid token_type (null / non-Bearer) is still rejected across flows.
        for (const invalidTokenType of [null, 'MAC']) {
            const badSdk = new OneNexusSdk({
                context,
                fetch: () =>
                    Promise.resolve(
                        Response.json({
                            access_token: 'at-bad',
                            token_type: invalidTokenType,
                            expires_in: 300,
                        }),
                    ),
            });
            const badGrant = badSdk.createTokenGrantCredentials({
                clientId: 'client-1',
                refreshToken: 'rt-1',
                serverMetadata,
                token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
            });
            await expect(badGrant.resolve(context)).rejects.toThrow();

            const badWi = new WorkloadIdentityFileCredentials({
                sdk: badSdk,
                tokenPath,
                serverMetadata,
            });
            await expect(badWi.resolve(context)).rejects.toThrow(/token_type/);
        }
    });

    it('enforces timeoutMs through delayed JSON body consumption in token-grant and workload-identity resolve()', async () => {
        const context = makeContext();
        const encoder = new TextEncoder();
        const serverMetadata = {
            issuer: 'https://auth.acme.test',
            token_endpoint: 'https://auth.acme.test/oauth/token',
        };

        let grantCancelled = false;
        let grantTimer: ReturnType<typeof setTimeout> | undefined;
        const slowGrantSdk = new OneNexusSdk({
            context,
            timeoutMs: 25,
            fetch: () => {
                const stream = new ReadableStream<Uint8Array>({
                    start(controller) {
                        grantTimer = setTimeout(() => {
                            controller.enqueue(
                                encoder.encode(
                                    JSON.stringify({
                                        access_token: 'late-token',
                                        token_type: 'Bearer',
                                        expires_in: 300,
                                    }),
                                ),
                            );
                            controller.close();
                        }, 200);
                    },
                    cancel() {
                        grantCancelled = true;
                        if (grantTimer !== undefined) clearTimeout(grantTimer);
                    },
                });
                return Promise.resolve(
                    new Response(stream, {
                        status: 200,
                        headers: { 'content-type': 'application/json' },
                    }),
                );
            },
        });
        const slowGrant = slowGrantSdk.createTokenGrantCredentials({
            clientId: 'client-1',
            refreshToken: 'rt-1',
            serverMetadata,
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        const grantStarted = Date.now();
        await expect(slowGrant.resolve(context)).rejects.toMatchObject({ name: 'TimeoutError' });
        expect(Date.now() - grantStarted).toBeLessThan(150);
        expect(grantCancelled).toBe(true);

        // WorkloadIdentityFileCredentials non-2xx JSON error body also honors timeoutMs.
        const dir = await mkdtemp(join(tmpdir(), 'nx-wi-body-'));
        tempDirs.push(dir);
        const tokenPath = join(dir, 'token');
        await writeFile(tokenPath, 'eyJhbGciOiJFUzI1NiJ9.eyJzdWIiOiJ3b3JrbG9hZCJ9.sig');

        let wiCancelled = false;
        let wiTimer: ReturnType<typeof setTimeout> | undefined;
        const slowWiSdk = new OneNexusSdk({
            context,
            timeoutMs: 25,
            fetch: () => {
                const stream = new ReadableStream<Uint8Array>({
                    start(controller) {
                        wiTimer = setTimeout(() => {
                            controller.enqueue(encoder.encode('{"error":"invalid_grant"}'));
                            controller.close();
                        }, 200);
                    },
                    cancel() {
                        wiCancelled = true;
                        if (wiTimer !== undefined) clearTimeout(wiTimer);
                    },
                });
                return Promise.resolve(
                    new Response(stream, {
                        status: 400,
                        headers: { 'content-type': 'application/json' },
                    }),
                );
            },
        });
        const slowWi = new WorkloadIdentityFileCredentials({
            sdk: slowWiSdk,
            tokenPath,
            serverMetadata,
        });
        const wiStarted = Date.now();
        await expect(slowWi.resolve(context)).rejects.toMatchObject({ name: 'TimeoutError' });
        expect(Date.now() - wiStarted).toBeLessThan(150);
        expect(wiCancelled).toBe(true);
    });

    it('supports loopback HTTP issuers in OIDC discovery while still rejecting non-loopback HTTP token endpoints', async () => {
        const context = makeContext();
        const loopbackIssuer = 'http://127.0.0.1:18080';

        const loopbackSdk = new OneNexusSdk({
            context,
            fetch: (url) => {
                if (url === `${loopbackIssuer}/.well-known/openid-configuration`) {
                    return Promise.resolve(
                        Response.json({
                            issuer: loopbackIssuer,
                            token_endpoint: `${loopbackIssuer}/oauth/token`,
                        }),
                    );
                }
                if (url === `${loopbackIssuer}/oauth/token`) {
                    return Promise.resolve(
                        Response.json({
                            access_token: 'at-loopback',
                            token_type: 'Bearer',
                            expires_in: 300,
                        }),
                    );
                }
                return Promise.resolve(new Response('not found', { status: 404 }));
            },
        });
        const loopbackCreds = loopbackSdk.createTokenGrantCredentials({
            issuer: loopbackIssuer,
            clientId: 'local-client',
            refreshToken: 'rt-local',
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        const tok = await loopbackCreds.resolve(context);
        expect(tok.accessToken).toBe('at-loopback');

        // Non-loopback HTTP token_endpoint advertised by a loopback issuer must be rejected.
        const badEndpointSdk = new OneNexusSdk({
            context,
            fetch: () =>
                Promise.resolve(
                    Response.json({
                        issuer: loopbackIssuer,
                        token_endpoint: 'http://evil.acme.test/oauth/token',
                    }),
                ),
        });
        const badCreds = badEndpointSdk.createTokenGrantCredentials({
            issuer: loopbackIssuer,
            clientId: 'local-client',
            refreshToken: 'rt-local',
            token: { accessToken: 'expired', tokenType: 'Bearer', expiresAt: new Date(0) },
        });
        await expect(badCreds.resolve(context)).rejects.toThrow(/HTTPS URL/);
    });
});
