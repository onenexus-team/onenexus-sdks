import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { http, HttpResponse } from 'msw';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest';

import { AuthenticationError } from '../../src/credentials/credentials.js';
import { WorkloadIdentityCredentials } from '../../src/credentials/workload-identity.js';
import {
    fileSubjectTokenProvider,
    WORKLOAD_IDENTITY_GRANT_TYPE,
    WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE,
    WorkloadIdentityFileCredentials,
} from '../../src/node/workload-identity-file.js';
import { OneNexusSdk } from '../../src/sdk.js';
import { advanceServerClock, testContext } from '../helpers/context.js';
import { createMockOidcServer } from '../helpers/oidc-mock.js';

const mock = createMockOidcServer();

let tokenDir: string;
let tokenPath: string;

async function writeToken(content: string): Promise<void> {
    await writeFile(tokenPath, content, 'utf-8');
}

beforeAll(async () => {
    mock.server.listen({ onUnhandledRequest: 'error' });
    tokenDir = await mkdtemp(join(tmpdir(), 'workload-identity-test-'));
    tokenPath = join(tokenDir, 'token');
});
beforeEach(async () => {
    await writeToken('initial-workload-identity-token');
});
afterEach(() => {
    mock.server.resetHandlers();
    mock.reset();
});
afterAll(async () => {
    mock.server.close();
    await rm(tokenDir, { recursive: true, force: true });
});

describe('WorkloadIdentityFileCredentials', () => {
    it('resolve() reads the token from disk and presents it under the workload-identity grant', async () => {
        mock.queueTokenResponse({
            access_token: 'wif-at-1',
            expires_in: 3600,
            scope: 'inference:invoke',
        });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            audience: 'inference-api',
            scopes: ['inference:invoke'],
            tokenPath,
        });
        expect(credentials).toBeInstanceOf(WorkloadIdentityCredentials);

        const token = await credentials.resolve(context);
        expect(token.accessToken).toBe('wif-at-1');

        expect(mock.tokenRequests).toHaveLength(1);
        const form = mock.tokenRequests[0]!.form;
        expect(form['grant_type']).toBe(WORKLOAD_IDENTITY_GRANT_TYPE);
        expect(form['client_id']).toBe('notebook-runner');
        expect(form['subject_token']).toBe('initial-workload-identity-token');
        expect(form['subject_token_type']).toBe(WORKLOAD_IDENTITY_SUBJECT_TOKEN_TYPE);
        expect(form['audience']).toBe('inference-api');
        expect(form['scope']).toBe('inference:invoke');
    });

    it('omits client_id by default', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-default', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({ issuer: mock.issuer, tokenPath });

        await credentials.resolve(context);
        expect(mock.tokenRequests[0]!.form['client_id']).toBeUndefined();
    });

    it('caches the CAS access token across resolve() calls', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-cached', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            tokenPath,
        });

        const first = await credentials.resolve(context);
        const second = await credentials.resolve(context);
        expect(first).toBe(second);
        expect(mock.tokenRequests).toHaveLength(1);
    });

    it('re-reads the token from disk when the cached token is stale', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-1', expires_in: 3600 });
        mock.queueTokenResponse({ access_token: 'wif-at-2', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            tokenPath,
        });

        await credentials.resolve(context);
        expect(mock.tokenRequests[0]!.form['subject_token']).toBe('initial-workload-identity-token');

        await writeToken('rotated-workload-identity-token');
        advanceServerClock(context, 3_700_000);

        await credentials.resolve(context);
        expect(mock.tokenRequests[1]!.form['subject_token']).toBe('rotated-workload-identity-token');
    });

    it('invalidate() drops a cached token at least 10 s old so the next resolve exchanges again', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-refused', expires_in: 3600 });
        mock.queueTokenResponse({ access_token: 'wif-at-replacement', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            tokenPath,
        });

        const refused = await credentials.resolve(context);
        advanceServerClock(context, 60_000);
        credentials.invalidate(refused);
        expect(mock.tokenRequests).toHaveLength(1);

        const replacement = await credentials.resolve(context);
        expect(replacement.accessToken).toBe('wif-at-replacement');
        expect(mock.tokenRequests).toHaveLength(2);
    });

    it('trims trailing whitespace/newlines from the file (common in projected tokens)', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-trim', expires_in: 3600 });
        await writeToken('token-with-trailing-newline\n');

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            tokenPath,
        });
        await credentials.resolve(context);
        expect(mock.tokenRequests[0]!.form['subject_token']).toBe('token-with-trailing-newline');
    });

    it('single-flights concurrent first-call resolves into one token request', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-single', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            tokenPath,
        });

        const [a, b, c] = await Promise.all([
            credentials.resolve(context),
            credentials.resolve(context),
            credentials.resolve(context),
        ]);
        expect(a).toBe(b);
        expect(b).toBe(c);
        expect(mock.tokenRequests).toHaveLength(1);
    });

    it('propagates filesystem errors when the token path does not exist', async () => {
        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'notebook-runner',
            tokenPath: join(tokenDir, 'does-not-exist'),
        });
        await expect(credentials.resolve(context)).rejects.toThrow(/ENOENT/);
    });

    it('omits `scope` and `audience` when not configured', async () => {
        mock.queueTokenResponse({ access_token: 'wif-at-min', expires_in: 3600 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'minimal-workload',
            tokenPath,
        });

        await credentials.resolve(context);
        const form = mock.tokenRequests[0]!.form;
        expect(form['audience']).toBeUndefined();
        expect(form['scope']).toBeUndefined();
    });

    it('maps token endpoint 401s to AuthenticationError', async () => {
        mock.queueTokenResponse({ error: 'invalid_client', status: 401 });

        const context = testContext();
        const credentials = new WorkloadIdentityFileCredentials({
            issuer: mock.issuer,
            clientId: 'minimal-workload',
            tokenPath,
        });

        await expect(credentials.resolve(context)).rejects.toBeInstanceOf(AuthenticationError);
    });

    it('works with fileSubjectTokenProvider and sdk.createWorkloadIdentityCredentials', async () => {
        mock.queueTokenResponse({ access_token: 'wif-factory-at', expires_in: 3600 });

        const context = testContext();
        const sdk = new OneNexusSdk({ context });
        const credentials = sdk.createWorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: fileSubjectTokenProvider(tokenPath),
        });

        const token = await credentials.resolve(context);
        expect(token.accessToken).toBe('wif-factory-at');
        expect(mock.tokenRequests[0]!.form['subject_token']).toBe('initial-workload-identity-token');
    });
});

describe('WorkloadIdentityCredentials', () => {
    it('invokes a pluggable subjectTokenProvider on every refresh via OneNexusSdk', async () => {
        mock.queueTokenResponse({ access_token: 'svid-cas-1', expires_in: 3600 });
        mock.queueTokenResponse({ access_token: 'svid-cas-2', expires_in: 3600 });

        let count = 0;
        let sawSignal = false;
        const context = testContext();
        const sdk = new OneNexusSdk({ context });
        const credentials = sdk.createWorkloadIdentityCredentials({
            issuer: mock.issuer,
            audience: 'internal-api',
            scopes: ['read'],
            subjectTokenProvider: ({ signal }) => {
                sawSignal = signal !== undefined;
                return Promise.resolve(`  svid-${++count}\n`);
            },
        });

        expect(credentials).toBeInstanceOf(WorkloadIdentityCredentials);
        const first = await credentials.resolve(context);
        expect(first.accessToken).toBe('svid-cas-1');
        expect(sawSignal).toBe(true);

        advanceServerClock(context, 3_700_000);
        const second = await credentials.resolve(context);
        expect(second.accessToken).toBe('svid-cas-2');
        expect(mock.tokenRequests[0]!.form['subject_token']).toBe('svid-1');
        expect(mock.tokenRequests[1]!.form['subject_token']).toBe('svid-2');
        expect(mock.tokenRequests[0]!.form['audience']).toBe('internal-api');
        expect(mock.tokenRequests[0]!.form['scope']).toBe('read');
    });

    it('bounds hung subjectTokenProvider by sdk.timeoutMs, aborts its signal, and retries on the next resolve()', async () => {
        mock.queueTokenResponse({ access_token: 'recovered-at', expires_in: 3600 });

        let calls = 0;
        let firstSignal: AbortSignal | undefined;
        const context = testContext();
        const sdk = new OneNexusSdk({ context, timeoutMs: 40 });
        const credentials = sdk.createWorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: ({ signal }) => {
                calls++;
                if (calls === 1) {
                    firstSignal = signal;
                    // Intentionally ignores signal and never settles.
                    return new Promise<string>(() => {});
                }
                return 'recovered-svid';
            },
        });

        await expect(credentials.resolve(context)).rejects.toMatchObject({ name: 'TimeoutError' });
        expect(firstSignal).toBeDefined();
        expect(firstSignal?.aborted).toBe(true);

        const recovered = await credentials.resolve(context);
        expect(recovered.accessToken).toBe('recovered-at');
        expect(calls).toBe(2);
    });

    it('does not invoke subjectTokenProvider when OIDC discovery fails', async () => {
        mock.server.use(
            http.get(`${mock.issuer}/.well-known/openid-configuration`, () =>
                HttpResponse.json({
                    issuer: 'https://evil-issuer.test.invalid',
                    token_endpoint: `${mock.issuer}/token`,
                }),
            ),
        );

        let providerCalls = 0;
        const context = testContext();
        const credentials = new WorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: () => {
                providerCalls++;
                return 'should-never-be-minted';
            },
        });

        await expect(credentials.resolve(context)).rejects.toThrow(/issuer does not match/i);
        expect(providerCalls).toBe(0);
    });

    it('rejects non-OK/401 discovery responses with a plain Error (not AuthenticationError)', async () => {
        mock.server.use(
            http.get(`${mock.issuer}/.well-known/openid-configuration`, () =>
                HttpResponse.json({ error: 'unauthorized' }, { status: 401 }),
            ),
        );

        let providerCalls = 0;
        const context = testContext();
        const credentials = new WorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: () => {
                providerCalls++;
                return 'should-never-be-minted';
            },
        });

        const err: unknown = await credentials.resolve(context).catch((e: unknown) => e);
        expect(err).toBeInstanceOf(Error);
        expect(err).not.toBeInstanceOf(AuthenticationError);
        expect((err as Error).message).toMatch(/discovery failed with HTTP 401/i);
        expect(providerCalls).toBe(0);
    });

    it('rejects non-object discovery JSON responses', async () => {
        mock.server.use(
            http.get(`${mock.issuer}/.well-known/openid-configuration`, () =>
                HttpResponse.json('not-an-object'),
            ),
        );

        let providerCalls = 0;
        const context = testContext();
        const credentials = new WorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: () => {
                providerCalls++;
                return 'should-never-be-minted';
            },
        });

        await expect(credentials.resolve(context)).rejects.toThrow(/not a JSON object/i);
        expect(providerCalls).toBe(0);
    });

    it('validates issuer eagerly in constructor and rejects empty or non-string tokens', async () => {
        expect(
            () =>
                new WorkloadIdentityCredentials({
                    issuer: 'http://insecure.example.test',
                    subjectTokenProvider: () => 'tok',
                }),
        ).toThrow(TypeError);

        const context = testContext();
        const emptyCredentials = new WorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: () => '   ',
        });
        await expect(emptyCredentials.resolve(context)).rejects.toThrow(/empty/i);

        const badTypeCredentials = new WorkloadIdentityCredentials({
            issuer: mock.issuer,
            subjectTokenProvider: () => ({ token: 'oops' }) as unknown as string,
        });
        await expect(badTypeCredentials.resolve(context)).rejects.toThrow(TypeError);
    });
});
