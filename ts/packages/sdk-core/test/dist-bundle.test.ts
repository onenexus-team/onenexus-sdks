import { existsSync } from 'node:fs';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { HttpMethod, RequestInformation } from '@microsoft/kiota-abstractions';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const packageRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const distRootEntry = join(packageRoot, 'dist/index.js');
const distNodeEntry = join(packageRoot, 'dist/node/index.js');

interface DistRootModule {
    readonly AuthenticationError: new (...args: never[]) => Error;
    readonly OneNexusSdk: new (config?: {
        readonly fetch?: typeof fetch;
        readonly maxRetries?: number;
        readonly maxRetryDelayMs?: number;
    }) => {
        readonly context: unknown;
        readonly fetch: typeof fetch;
        readonly maxRetries: number;
        readonly maxRetryDelayMs: number;
    };
    readonly createKiotaAdapter: (config: {
        readonly baseUrl: string;
        readonly credentials?: unknown;
        readonly fetch?: typeof fetch;
        readonly context?: unknown;
        readonly maxRetries?: number;
        readonly maxRetryDelayMs?: number;
    }) => {
        sendNoResponseContent(
            requestInfo: RequestInformation,
            errorMapping?: unknown,
        ): Promise<void>;
    };
    readonly WORKLOAD_IDENTITY_GRANT_TYPE: string;
    readonly WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE: string;
    readonly WorkloadIdentityCredentials: new (...args: never[]) => unknown;
}

interface DistNodeModule {
    readonly WORKLOAD_IDENTITY_GRANT_TYPE: string;
    readonly WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE: string;
    readonly WorkloadIdentityFileCredentials: new (config: {
        readonly issuer: string;
        readonly tokenPath: string;
        readonly sdk?: unknown;
    }) => {
        resolve(context: unknown): Promise<unknown>;
    };
}

/** Collect all local relative JS chunk files reachable from an ESM bundle entry. */
async function collectReachableChunkSources(entryPath: string): Promise<Map<string, string>> {
    const visited = new Map<string, string>();
    const queue: string[] = [resolve(entryPath)];
    const importRe = /(?:from|import)\s*['"](\.\.?\/[^'"]+\.js)['"]/g;

    while (queue.length > 0) {
        const current = queue.shift()!;
        if (visited.has(current)) continue;
        const source = await readFile(current, 'utf-8');
        visited.set(current, source);
        for (const match of source.matchAll(importRe)) {
            const target = resolve(dirname(current), match[1]!);
            if (!visited.has(target)) queue.push(target);
        }
    }
    return visited;
}

describe('built dist artifacts (shared ESM chunks across root and ./node)', () => {
    let tokenDir: string;
    let tokenPath: string;

    beforeAll(async () => {
        tokenDir = await mkdtemp(join(tmpdir(), 'sdk-core-dist-test-'));
        tokenPath = join(tokenDir, 'token');
        await writeFile(tokenPath, 'built-artifact-svid', 'utf-8');
    });

    afterAll(async () => {
        await rm(tokenDir, { recursive: true, force: true });
    });

    it('shares class identity, AuthenticationError detection, and star-export bindings without leaking node:* into root', async () => {
        expect(existsSync(distRootEntry)).toBe(true);
        expect(existsSync(distNodeEntry)).toBe(true);

        // 1. Root entrypoint and every chunk it imports must remain free of node:* builtins.
        const rootChunks = await collectReachableChunkSources(distRootEntry);
        for (const [chunkPath, source] of rootChunks) {
            expect(source, `root bundle chunk ${chunkPath} must not import node:*`).not.toMatch(
                /['"]node:/,
            );
        }

        // 2. Import both built ESM entrypoints and verify shared identity.
        const rootMod = (await import(pathToFileURL(distRootEntry).href)) as DistRootModule;
        const nodeMod = (await import(pathToFileURL(distNodeEntry).href)) as DistNodeModule;

        expect(nodeMod.WORKLOAD_IDENTITY_GRANT_TYPE).toBe(rootMod.WORKLOAD_IDENTITY_GRANT_TYPE);
        expect(nodeMod.WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE).toBe(
            rootMod.WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
        );

        // 3. Re-exporting `export *` from both built entrypoints must link without ambiguous duplicates.
        const barrelPath = join(tokenDir, 'barrel.mjs');
        await writeFile(
            barrelPath,
            `export * from ${JSON.stringify(pathToFileURL(distRootEntry).href)};\n` +
                `export * from ${JSON.stringify(pathToFileURL(distNodeEntry).href)};\n`,
            'utf-8',
        );
        const barrel = (await import(pathToFileURL(barrelPath).href)) as {
            readonly WORKLOAD_IDENTITY_GRANT_TYPE: string;
            readonly WorkloadIdentityFileCredentials: unknown;
            readonly WorkloadIdentityCredentials: unknown;
        };
        expect(barrel.WORKLOAD_IDENTITY_GRANT_TYPE).toBe(rootMod.WORKLOAD_IDENTITY_GRANT_TYPE);
        expect(barrel.WorkloadIdentityFileCredentials).toBe(
            nodeMod.WorkloadIdentityFileCredentials,
        );
        expect(barrel.WorkloadIdentityCredentials).toBe(rootMod.WorkloadIdentityCredentials);

        // 4. instanceof WorkloadIdentityCredentials and instanceof AuthenticationError hold across entrypoints,
        //    and transport does not retry 401 token failures under maxRetries: 2.
        let tokenHits = 0;
        const mockFetch: typeof fetch = (input) => {
            const url =
                typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
            if (url.endsWith('/.well-known/openid-configuration')) {
                return Promise.resolve(
                    new Response(
                        JSON.stringify({
                            issuer: 'https://cas.dist.test',
                            token_endpoint: 'https://cas.dist.test/token',
                        }),
                        { status: 200, headers: { 'content-type': 'application/json' } },
                    ),
                );
            }
            if (url === 'https://cas.dist.test/token') {
                tokenHits++;
                return Promise.resolve(
                    new Response(JSON.stringify({ error: 'invalid_client' }), {
                        status: 401,
                        headers: { 'content-type': 'application/json' },
                    }),
                );
            }
            return Promise.resolve(new Response(null, { status: 404 }));
        };

        const sdk = new rootMod.OneNexusSdk({
            fetch: mockFetch,
            maxRetries: 2,
            maxRetryDelayMs: 0,
        });
        const creds = new nodeMod.WorkloadIdentityFileCredentials({
            issuer: 'https://cas.dist.test',
            tokenPath,
            sdk,
        });
        expect(creds).toBeInstanceOf(rootMod.WorkloadIdentityCredentials);

        const adapter = rootMod.createKiotaAdapter({
            baseUrl: 'https://service.dist.test',
            credentials: creds,
            fetch: sdk.fetch,
            context: sdk.context,
            maxRetries: sdk.maxRetries,
            maxRetryDelayMs: sdk.maxRetryDelayMs,
        });
        const requestInfo = new RequestInformation();
        requestInfo.httpMethod = HttpMethod.GET;
        requestInfo.urlTemplate = '{+baseurl}/v1/items';

        const err: unknown = await adapter
            .sendNoResponseContent(requestInfo)
            .catch((e: unknown) => e);
        expect(err).toBeInstanceOf(rootMod.AuthenticationError);
        expect(tokenHits).toBe(1);
    });
});
