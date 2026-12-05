import { describe, expect, it } from 'vitest';

import { ClientBase, idempotencyKey, type ServiceClientOptions } from '../src/client-base.js';
import { paginateByCursor, paginateByPageNumber } from '../src/paging.js';
import {
    CAS_SERVICE_NAME,
    DEFAULT_CAS_ENDPOINT,
    OneNexusSdk,
    ServiceCatalog,
    validateEndpoint,
} from '../src/sdk.js';

describe('ServiceCatalog', () => {
    it('is immutable and matches service names case-insensitively', () => {
        const base = ServiceCatalog.create().with('CAS', 'https://auth.acme.test');
        const extended = base.with('cas-support', 'https://support.acme.test');

        expect(base.tryGetEndpoint('cas')).toBe('https://auth.acme.test');
        expect(base.tryGetEndpoint('CaS')).toBe('https://auth.acme.test');
        expect(base.tryGetEndpoint('cas-support')).toBeUndefined();
        expect(extended.get('CAS-SUPPORT')).toBe('https://support.acme.test');
        expect(() => base.get('unknown')).toThrow(/No endpoint is configured/);
    });

    it('rejects non-HTTPS non-loopback URLs, queries, fragments, and embedded credentials', () => {
        expect(() => ServiceCatalog.create().with('cas', 'http://auth.acme.test')).toThrow(
            TypeError,
        );
        expect(() => ServiceCatalog.create().with('cas', 'https://auth.acme.test?x=1')).toThrow(
            TypeError,
        );
        expect(() => ServiceCatalog.create().with('cas', 'https://auth.acme.test#frag')).toThrow(
            TypeError,
        );
        expect(() =>
            ServiceCatalog.create().with('cas', 'https://user:pass@auth.acme.test'),
        ).toThrow(TypeError);
        expect(() => ServiceCatalog.create().with('   ', 'https://auth.acme.test')).toThrow(
            TypeError,
        );

        expect(validateEndpoint('http://localhost:8080', 'endpoint')).toBe('http://localhost:8080');
        expect(validateEndpoint('http://127.0.0.1:8080', 'endpoint')).toBe('http://127.0.0.1:8080');
    });

    it('supports explicit per-entry allowInsecureHttp opt-in without leaking into resolveIssuer', () => {
        const internalHttp = 'http://utility-service.platform.svc.cluster.local:8080';
        const casHttp = 'http://cas.platform.svc.cluster.local:8080';

        expect(() => validateEndpoint(internalHttp, 'endpoint')).toThrow(TypeError);
        expect(validateEndpoint(internalHttp, 'endpoint', { allowInsecureHttp: true })).toBe(
            internalHttp,
        );

        const catalog = ServiceCatalog.create()
            .with('utility', internalHttp, { allowInsecureHttp: true })
            .with('cas', casHttp, { allowInsecureHttp: true });
        expect(catalog.get('utility')).toBe(internalHttp);

        expect(() =>
            ServiceCatalog.create().with('utility', 'ftp://utility.internal', {
                allowInsecureHttp: true,
            }),
        ).toThrow(TypeError);
        expect(() =>
            ServiceCatalog.create().with('utility', 'http://user:pass@utility.internal', {
                allowInsecureHttp: true,
            }),
        ).toThrow(TypeError);
        expect(() =>
            ServiceCatalog.create().with('utility', 'http://utility.internal?q=1', {
                allowInsecureHttp: true,
            }),
        ).toThrow(TypeError);
        expect(() =>
            ServiceCatalog.create().with('utility', 'http://utility.internal#frag', {
                allowInsecureHttp: true,
            }),
        ).toThrow(TypeError);

        const sdk = new OneNexusSdk({ endpoints: catalog });
        expect(sdk.resolveEndpoint('utility')).toBe(internalHttp);
        expect(() => sdk.resolveEndpoint('other', { explicit: internalHttp })).toThrow(TypeError);
        expect(() => sdk.resolveEndpoint('other', { defaultEndpoint: internalHttp })).toThrow(
            TypeError,
        );

        // OIDC discovery NEVER inherits a plain-HTTP catalog entry for 'cas' and rejects queries.
        expect(() => sdk.resolveIssuer()).toThrow(TypeError);
        expect(() => sdk.resolveIssuer('https://auth.acme.test/?q=1')).toThrow(TypeError);
        expect(sdk.resolveIssuer('https://auth.acme.test')).toBe('https://auth.acme.test');
    });
});

describe('OneNexusSdk', () => {
    it('resolves endpoints in order: explicit > service > fallback > default > error', () => {
        const sdk = new OneNexusSdk({
            endpoints: ServiceCatalog.create()
                .with('cas', 'https://cas.acme.test')
                .with('billing', 'https://billing.acme.test'),
        });

        expect(
            sdk.resolveEndpoint('billing', {
                explicit: 'https://override.acme.test',
                fallbackServiceName: 'cas',
                defaultEndpoint: DEFAULT_CAS_ENDPOINT,
            }),
        ).toBe('https://override.acme.test');
        expect(
            sdk.resolveEndpoint('billing', {
                fallbackServiceName: 'cas',
                defaultEndpoint: DEFAULT_CAS_ENDPOINT,
            }),
        ).toBe('https://billing.acme.test');
        expect(
            sdk.resolveEndpoint('cas-support', {
                fallbackServiceName: CAS_SERVICE_NAME,
                defaultEndpoint: DEFAULT_CAS_ENDPOINT,
            }),
        ).toBe('https://cas.acme.test');
        expect(
            sdk.resolveEndpoint('other', {
                defaultEndpoint: 'https://default.acme.test',
            }),
        ).toBe('https://default.acme.test');
        expect(() => sdk.resolveEndpoint('other')).toThrow(/No endpoint is configured/);
    });

    it('validates numeric options and allows Infinity timeoutMs', () => {
        expect(() => new OneNexusSdk({ maxRetries: -1 })).toThrow(RangeError);
        expect(() => new OneNexusSdk({ maxRetries: 1.5 })).toThrow(RangeError);
        expect(() => new OneNexusSdk({ maxRetryDelayMs: -1 })).toThrow(RangeError);
        expect(() => new OneNexusSdk({ maxRetryDelayMs: Number.POSITIVE_INFINITY })).toThrow(
            RangeError,
        );
        expect(() => new OneNexusSdk({ timeoutMs: 0 })).toThrow(RangeError);
        expect(() => new OneNexusSdk({ timeoutMs: Number.NaN })).toThrow(RangeError);

        const unbounded = new OneNexusSdk({ timeoutMs: Number.POSITIVE_INFINITY });
        expect(unbounded.timeoutMs).toBe(Number.POSITIVE_INFINITY);
    });
});

describe('ClientBase', () => {
    it('fails fast when legacy transport options are passed on service client options', () => {
        class TestClient extends ClientBase {
            constructor(options: ServiceClientOptions) {
                super(options, { name: 'cas', defaultEndpoint: DEFAULT_CAS_ENDPOINT });
            }
        }

        const credentials = {
            resolve: () =>
                Promise.resolve({
                    accessToken: 'at',
                    tokenType: 'Bearer' as const,
                    expiresAt: new Date(2_000_000_000_000),
                }),
        };
        const legacyFetchRetry = {
            baseUrl: 'https://auth.acme.test',
            credentials,
            fetch: globalThis.fetch,
            retry: { limit: 0 },
        };
        const legacyTimeout = {
            baseUrl: 'https://auth.acme.test',
            credentials,
            timeout: 5_000,
        };
        const legacyLeeway = {
            baseUrl: 'https://auth.acme.test',
            credentials,
            refreshLeewayMs: 10_000,
        };

        expect(() => new TestClient(legacyFetchRetry as unknown as ServiceClientOptions)).toThrow(
            /'fetch' -> sdk\.fetch, 'retry' -> sdk\.maxRetries \/ sdk\.maxRetryDelayMs/,
        );
        expect(() => new TestClient(legacyTimeout as unknown as ServiceClientOptions)).toThrow(
            /'timeout' -> sdk\.timeoutMs/,
        );
        expect(() => new TestClient(legacyLeeway as unknown as ServiceClientOptions)).toThrow(
            /'refreshLeewayMs' -> sdk\.context\.refreshLeewayMs/,
        );
    });

    it('accepts catalog-opted-in HTTP endpoints while rejecting unopted HTTP baseUrl', () => {
        class InternalClient extends ClientBase {
            readonly resolvedBaseUrl: string;
            constructor(options: ServiceClientOptions) {
                super(options, { name: 'utility' });
                this.resolvedBaseUrl = this.baseUrl;
            }
        }

        const credentials = {
            resolve: () =>
                Promise.resolve({
                    accessToken: 'at',
                    tokenType: 'Bearer' as const,
                    expiresAt: new Date(2_000_000_000_000),
                }),
        };
        const sdk = new OneNexusSdk({
            endpoints: ServiceCatalog.create().with(
                'utility',
                'http://utility-service.platform.svc.cluster.local',
                { allowInsecureHttp: true },
            ),
        });

        const client = new InternalClient({ sdk, credentials });
        expect(client.resolvedBaseUrl).toBe('http://utility-service.platform.svc.cluster.local');

        // Explicit plain HTTP baseUrl is still rejected because permission comes from the catalog opt-in.
        expect(
            () =>
                new InternalClient({
                    sdk,
                    credentials,
                    baseUrl: 'http://other.platform.svc.cluster.local',
                }),
        ).toThrow(TypeError);
    });
});

describe('idempotencyKey', () => {
    it('generates a valid key when omitted and validates caller-supplied keys', () => {
        const generated = idempotencyKey();
        expect(generated).toMatch(/^[A-Za-z0-9_.-]{16,128}$/);

        const custom = 'order_2026-12-04.001';
        expect(idempotencyKey(custom)).toBe(custom);

        expect(() => idempotencyKey('too-short')).toThrow(TypeError);
        expect(() => idempotencyKey('a'.repeat(129))).toThrow(TypeError);
        expect(() => idempotencyKey('invalid key with spaces!')).toThrow(TypeError);
    });
});

describe('paging helpers', () => {
    it('paginateByCursor copies request, yields all pages, and throws on repeated cursor', async () => {
        const original = { filter: 'active', after: 'initial-untouched' as string | null };
        const seenRequests: Array<{ filter: string; after: string | null }> = [];
        const pages = new Map<string | null, { items: string[]; after: string | null }>([
            [null, { items: ['a', 'b'], after: 'c1' }],
            ['c1', { items: [], after: 'c2' }],
            ['c2', { items: ['c'], after: null }],
        ]);

        const collected: string[] = [];
        for await (const item of paginateByCursor({
            request: original,
            setCursor: (req, cursor) => {
                req.after = cursor ?? null;
            },
            readPage: (req) => {
                seenRequests.push({ ...req });
                return Promise.resolve(pages.get(req.after) ?? { items: [], after: null });
            },
            items: (page) => page.items,
            nextCursor: (page) => page.after,
        })) {
            collected.push(item);
        }

        expect(collected).toEqual(['a', 'b', 'c']);
        expect(original.after).toBe('initial-untouched');
        expect(seenRequests.map((r) => r.after)).toEqual([null, 'c1', 'c2']);

        // Repeated cursor throws
        const iter = paginateByCursor({
            request: { after: null as string | null },
            setCursor: (req, cursor) => {
                req.after = cursor ?? null;
            },
            readPage: (req) =>
                Promise.resolve(
                    req.after === null
                        ? { items: ['x'], after: 'loop' }
                        : { items: ['y'], after: 'loop' },
                ),
            items: (page) => page.items,
            nextCursor: (page) => page.after,
        });
        const beforeLoop: string[] = [];
        await expect(
            (async () => {
                for await (const item of iter) {
                    beforeLoop.push(item);
                }
            })(),
        ).rejects.toThrow(/repeated a pagination cursor/i);
        expect(beforeLoop).toEqual(['x', 'y']);
    });

    it('paginateByPageNumber copies request and stops at totalPages or empty page', async () => {
        const original = { page: 99 };
        const collected: number[] = [];
        for await (const item of paginateByPageNumber({
            request: original,
            setPage: (req, page) => {
                req.page = page;
            },
            readPage: (req) =>
                Promise.resolve({
                    items: req.page === 1 ? [1, 2] : [3],
                    totalPages: 2,
                }),
            items: (page) => page.items,
            totalPages: (page) => page.totalPages,
        })) {
            collected.push(item);
        }
        expect(collected).toEqual([1, 2, 3]);
        expect(original.page).toBe(99);
    });
});
