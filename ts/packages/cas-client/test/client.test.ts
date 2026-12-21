import {
    AlreadyExistsError,
    HttpResponseError,
    InvalidArgumentError,
    parseHttpError,
    OneNexusSdk,
    ServiceCatalog,
    SystemClock,
    TokenGrantCredentials,
    type AccessToken,
    type ClientContext,
    type Credentials,
} from '@onenexus-team/sdk-core';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, describe, expect, expectTypeOf, it, vi } from 'vitest';

import { CasClient } from '../src/client.js';
import {
    UserLifecycleState,
    UserLifecycleStateObject,
    type CreateUserRequest,
    type ListMyTenantsResponse,
    type ListPoliciesRequest,
    type ListUsersRequest,
    type ListUsersResponse,
    type SuspendUserResponse,
    type UnsuspendUserResponse,
} from '../src/index.js';

const BASE_URL = 'https://cas.test.invalid';
const GLOBAL_AUTH_URL = 'https://auth.onenexus.test';
const REGIONAL_AUTH_URL = 'https://auth.ric1.onenexus.test';

const TENANT_ID = '0193fabc-1234-7def-abcd-1234567890aa';
const USER_ID = '0193fabc-1234-7def-abcd-1234567890ab';
const SERVICE_CLIENT_ID = '0193fabc-1234-7def-abcd-1234567890c1';
const ASSIGNMENT_ID = '0193fabc-1234-7def-abcd-1234567890d1';
const ATTACHMENT_ID = '0193fabc-1234-7def-abcd-1234567890d2';

function unsignedAccessToken(issuer: string): string {
    const encode = (value: object) => Buffer.from(JSON.stringify(value)).toString('base64url');
    return `${encode({ alg: 'ES256' })}.${encode({ iss: issuer })}.signature`;
}

function staticCreds(label = 'static'): Credentials {
    return new TokenGrantCredentials({
        token: {
            accessToken: `at-${label}`,
            tokenType: 'Bearer',
            expiresAt: new Date('2030-01-01T00:00:00Z'),
        },
    });
}

const userResponse = (overrides?: { tenantId?: string; email?: string; displayName?: string }) => ({
    user: {
        userId: USER_ID,
        userUri: `onenexus:user/${USER_ID}`,
        tenantId: overrides?.tenantId ?? TENANT_ID,
        email: overrides?.email ?? 'a@b.c',
        displayName: overrides?.displayName ?? 'A B',
        emailConfirmed: false,
        createdAt: '2026-05-13T10:00:00Z',
    },
});

const server = setupServer();
beforeAll(() => {
    server.listen({ onUnhandledFrame: 'error' });
});
afterEach(() => {
    vi.restoreAllMocks();
    server.resetHandlers();
});
afterAll(() => {
    server.close();
});

describe('CasClient', () => {
    describe('happy path', () => {
        it('createUser POSTs to /api/CreateUser with the request body and Bearer auth, parses the response', async () => {
            let observedBody: unknown;
            let observedAuth: string | null = null;

            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, async ({ request }) => {
                    observedAuth = request.headers.get('authorization');
                    observedBody = await request.json();
                    return HttpResponse.json(userResponse());
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds('happy') });
            const result = await cas.createUser({
                email: 'a@b.c',
                displayName: 'A B',
            });

            expect(result.user.email).toBe('a@b.c');
            expect(result.user.tenantId).toBe(TENANT_ID);
            expect(result.user.createdAt).toEqual(new Date('2026-05-13T10:00:00Z'));
            expect(observedAuth).toBe('Bearer at-happy');
            expect(observedBody).toEqual({
                email: 'a@b.c',
                displayName: 'A B',
            });
        });

        it('listUsers sends the search query and returns lifecycle status with pagination', async () => {
            const createdAtIso = '2026-05-13T10:00:00Z';
            const wireResponse = {
                items: [
                    {
                        userId: USER_ID,
                        userUri: `onenexus:user/${USER_ID}`,
                        email: 'an.nguyen@acme.test',
                        displayName: 'Nguyễn Văn An',
                        kind: 'Member',
                        emailConfirmed: true,
                        managedDomain: 'acme.test',
                        status: 'Suspended',
                        createdAt: createdAtIso,
                    },
                ],
                before: USER_ID,
                after: null,
            };
            const expected: ListUsersResponse = {
                items: [
                    {
                        userId: USER_ID,
                        userUri: `onenexus:user/${USER_ID}`,
                        email: 'an.nguyen@acme.test',
                        displayName: 'Nguyễn Văn An',
                        kind: 'Member',
                        emailConfirmed: true,
                        managedDomain: 'acme.test',
                        status: UserLifecycleState.Suspended,
                        createdAt: new Date(createdAtIso),
                    },
                ],
                before: USER_ID,
                after: null,
            };
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/api/ListUsers`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json(wireResponse);
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const req = { query: 'nguyễn an', limit: 20, after: USER_ID };

            expect(await cas.listUsers(req)).toEqual(expected);
            expect(observedBody).toEqual(req);
        });

        it('listUsers accepts quoted string page limits and serializes them cleanly', async () => {
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/api/ListUsers`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json({ items: [], before: null, after: null });
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const result = await cas.listUsers({ limit: '20' });

            expect(result).toEqual({ items: [], before: null, after: null });
            expect(observedBody).toEqual({ limit: '20' });
            expectTypeOf<ListUsersRequest['limit']>().toEqualTypeOf<
                number | string | undefined
            >();
            expectTypeOf<ListPoliciesRequest['limit']>().toEqualTypeOf<
                number | string | undefined
            >();
        });

        it.each([
            ['suspendUser', 'SuspendUser', 'Suspended'],
            ['unsuspendUser', 'UnsuspendUser', 'Active'],
        ] as const)(
            '%s creates one key per call and reuses it across retries',
            async (method, operation, status) => {
                const firstKey = '0193fabc-1234-7def-abcd-1234567890ab';
                const secondKey = '0193fabc-1234-7def-abcd-1234567890ac';
                const randomUUID = vi
                    .spyOn(globalThis.crypto, 'randomUUID')
                    .mockReturnValueOnce(firstKey)
                    .mockReturnValueOnce(secondKey);
                const req = { userId: '0193fabc-1234-7def-abcd-1234567890ad' };
                const response: SuspendUserResponse | UnsuspendUserResponse = {
                    userId: req.userId,
                    status,
                };
                const observedKeys: (string | null)[] = [];
                const observedBodies: unknown[] = [];
                const observedAuth: (string | null)[] = [];
                server.use(
                    http.post(`${BASE_URL}/api/${operation}`, async ({ request }) => {
                        observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                        observedBodies.push(await request.json());
                        observedAuth.push(request.headers.get('authorization'));
                        if (observedKeys.length % 2 === 1) {
                            return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                        }
                        return HttpResponse.json(response);
                    }),
                );

                const cas = new CasClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                    sdk: new OneNexusSdk({ maxRetries: 1, maxRetryDelayMs: 0 }),
                });
                const call = cas[method];

                expect(await call(req)).toEqual(response);
                expect(randomUUID).toHaveBeenCalledTimes(1);
                expect(await call(req)).toEqual(response);
                expect(randomUUID).toHaveBeenCalledTimes(2);
                expect(observedKeys).toEqual([firstKey, firstKey, secondKey, secondKey]);
                for (const key of observedKeys) {
                    expect(key).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
                }
                expect(observedBodies).toEqual([req, req, req, req]);
                expect(observedAuth).toEqual(Array<string>(4).fill('Bearer at-static'));
            },
        );

        it('updateProfile adds one idempotency key and reuses it across retries', async () => {
            const idempotencyKey = '0193fabc-1234-7def-abcd-1234567890ab';
            const randomUUID = vi
                .spyOn(globalThis.crypto, 'randomUUID')
                .mockReturnValue(idempotencyKey);
            const observedKeys: string[] = [];
            let requestCount = 0;

            server.use(
                http.post(`${BASE_URL}/account/profile`, ({ request }) => {
                    observedKeys.push(request.headers.get('x-nx1-idempotency-key') ?? '');
                    requestCount += 1;
                    if (requestCount < 3) {
                        return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                    }
                    return HttpResponse.json({ displayName: 'Updated Name' });
                }),
            );

            const cas = new CasClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 2, maxRetryDelayMs: 0 }),
            });
            const result = await cas.updateProfile({
                updateMask: ['displayName'],
                displayName: 'Updated Name',
            });

            expect(result.displayName).toBe('Updated Name');
            expect(idempotencyKey).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
            expect(observedKeys).toEqual([idempotencyKey, idempotencyKey, idempotencyKey]);
            expect(randomUUID).toHaveBeenCalledTimes(1);
        });

        it('routes AssumeS3Role with one pinned token and does not retry unkeyed 503', async () => {
            vi.spyOn(Math, 'random').mockReturnValue(0);
            const regionalAccessToken = unsignedAccessToken(REGIONAL_AUTH_URL);
            const globalAccessToken = unsignedAccessToken(GLOBAL_AUTH_URL);
            const regionalToken: AccessToken = {
                accessToken: regionalAccessToken,
                tokenType: 'Bearer',
                expiresAt: new Date('2030-01-01T00:00:00Z'),
            };
            const globalToken: AccessToken = {
                ...regionalToken,
                accessToken: globalAccessToken,
            };
            const resolve = vi
                .fn()
                .mockResolvedValueOnce(regionalToken)
                .mockResolvedValue(globalToken);
            const credentials: Credentials = { resolve };
            const observedAuthorization: string[] = [];
            let requestCount = 0;

            server.use(
                http.post(`${REGIONAL_AUTH_URL}/api/AssumeS3Role`, ({ request }) => {
                    observedAuthorization.push(request.headers.get('authorization') ?? '');
                    requestCount += 1;
                    if (requestCount === 1) {
                        return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                    }
                    return HttpResponse.json({
                        accessKeyId: 'AKIAEXAMPLE',
                        secretAccessKey: 'secret',
                        sessionToken: 'session-token',
                        expiration: '2030-01-01T00:00:00Z',
                    });
                }),
            );

            const cas = new CasClient({
                baseUrl: GLOBAL_AUTH_URL,
                credentials,
                sdk: new OneNexusSdk({ maxRetries: 2, maxRetryDelayMs: 0 }),
            });
            await expect(
                cas.assumeS3Role({ roleName: 'S3ObjectFullAccess' }),
            ).rejects.toMatchObject({ status: 503 });

            expect(resolve).toHaveBeenCalledOnce();
            expect(requestCount).toBe(1);
            expect(observedAuthorization).toEqual([`Bearer ${regionalAccessToken}`]);
        });

        it('does not retry a routed AssumeS3Role request on 401', async () => {
            const regionalAccessToken = unsignedAccessToken(REGIONAL_AUTH_URL);
            const token: AccessToken = {
                accessToken: regionalAccessToken,
                tokenType: 'Bearer',
                expiresAt: new Date('2030-01-01T00:00:00Z'),
            };
            const resolve = vi.fn().mockResolvedValue(token);
            const credentials: Credentials = { resolve };
            let requestCount = 0;

            server.use(
                http.post(`${REGIONAL_AUTH_URL}/api/AssumeS3Role`, () => {
                    requestCount += 1;
                    return HttpResponse.json(
                        { code: 'unauthenticated', detail: 'token expired' },
                        { status: 401, headers: { 'content-type': 'application/problem+json' } },
                    );
                }),
            );

            const cas = new CasClient({
                baseUrl: GLOBAL_AUTH_URL,
                credentials,
                sdk: new OneNexusSdk({ maxRetries: 2, maxRetryDelayMs: 0 }),
            });

            await expect(
                cas.assumeS3Role({ roleName: 'S3ObjectFullAccess' }),
            ).rejects.toBeDefined();
            expect(resolve).toHaveBeenCalledOnce();
            expect(requestCount).toBe(1);
        });

        it('passes client-level refreshLeewayMs through ClientBase context', async () => {
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, () => HttpResponse.json(userResponse())),
            );

            const token: AccessToken = {
                accessToken: 'at-soon-stale',
                tokenType: 'Bearer',
                expiresAt: new Date(Date.now() + 60_000),
            };
            const credentials = new TokenGrantCredentials({ token });
            const cas = new CasClient({
                baseUrl: BASE_URL,
                credentials,
                sdk: new OneNexusSdk({ context: { clock: new SystemClock(), refreshLeewayMs: 120_000 } }),
            });

            await expect(
                cas.createUser({
                    email: 'a@b.c',
                    displayName: 'A B',
                }),
            ).rejects.toThrow(/stale/i);
        });

        it('wraps service-client key management and invitation resend operations', async () => {
            const observedBodies = new Map<string, unknown>();
            const serviceClient = {
                id: SERVICE_CLIENT_ID,
                uri: `onenexus:service-client/${SERVICE_CLIENT_ID}`,
                clientId: 'client-id-1',
                displayName: 'Automation',
                keys: [],
                lifecycleState: 'Active',
            };

            server.use(
                http.post(`${BASE_URL}/api/RemoveServiceClientKey`, async ({ request }) => {
                    observedBodies.set('removeKey', await request.json());
                    return HttpResponse.json({ serviceClient });
                }),
                http.post(`${BASE_URL}/api/DisableServiceClient`, async ({ request }) => {
                    observedBodies.set('disable', await request.json());
                    return HttpResponse.json({
                        serviceClient: { ...serviceClient, lifecycleState: 'Disabled' },
                    });
                }),
                http.post(`${BASE_URL}/api/ResendUserInvitation`, async ({ request }) => {
                    observedBodies.set('resendInvitation', await request.json());
                    return new HttpResponse(null, { status: 204 });
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            await expect(
                cas.removeServiceClientKey({ serviceClientId: SERVICE_CLIENT_ID, kid: 'key-1' }),
            ).resolves.toMatchObject({ serviceClient });
            await expect(
                cas.disableServiceClient({ serviceClientId: SERVICE_CLIENT_ID }),
            ).resolves.toMatchObject({
                serviceClient: { lifecycleState: 'Disabled' },
            });
            await expect(
                cas.resendUserInvitation({ userId: USER_ID }),
            ).resolves.toBeUndefined();

            expect(observedBodies).toEqual(
                new Map<string, unknown>([
                    ['removeKey', { serviceClientId: SERVICE_CLIENT_ID, kid: 'key-1' }],
                    ['disable', { serviceClientId: SERVICE_CLIENT_ID }],
                    ['resendInvitation', { userId: USER_ID }],
                ]),
            );
        });

        it('listMyTenants posts an empty body and returns the tenants with ownership', async () => {
            const response: ListMyTenantsResponse = {
                tenants: [
                    {
                        tenantId: '0193fabc-1234-7def-abcd-1234567890a1',
                        displayName: 'Acme',
                        isOwner: true,
                    },
                    {
                        tenantId: '0193fabc-1234-7def-abcd-1234567890a2',
                        displayName: 'Beta',
                        isOwner: false,
                    },
                ],
            };
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/api/ListMyTenants`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json(response);
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });

            expect(await cas.listMyTenants()).toEqual(response);
            expect(observedBody).toEqual({});
        });

        it('removeUser creates one key per call, reuses it across retries, and resolves on 204', async () => {
            const firstKey = '0193fabc-1234-7def-abcd-1234567890ab';
            const secondKey = '0193fabc-1234-7def-abcd-1234567890ac';
            const randomUUID = vi
                .spyOn(globalThis.crypto, 'randomUUID')
                .mockReturnValueOnce(firstKey)
                .mockReturnValueOnce(secondKey);
            const req = { userId: '0193fabc-1234-7def-abcd-1234567890ad' };
            const observedKeys: (string | null)[] = [];
            const observedBodies: unknown[] = [];
            server.use(
                http.post(`${BASE_URL}/api/RemoveUser`, async ({ request }) => {
                    observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                    observedBodies.push(await request.json());
                    if (observedKeys.length % 2 === 1) {
                        return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                    }
                    return new HttpResponse(null, { status: 204 });
                }),
            );

            const cas = new CasClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 1, maxRetryDelayMs: 0 }),
            });

            await expect(cas.removeUser(req)).resolves.toBeUndefined();
            // A repeat is a new call with a new key; CAS answers 204 again.
            await expect(cas.removeUser(req)).resolves.toBeUndefined();
            expect(randomUUID).toHaveBeenCalledTimes(2);
            expect(observedKeys).toEqual([firstKey, firstKey, secondKey, secondKey]);
            expect(observedBodies).toEqual([req, req, req, req]);
        });

        it('binds owner-change methods to their generated RPC operations', async () => {
            const changeId = '0193fabc-1234-7def-abcd-1234567890ae';
            const userId = '0193fabc-1234-7def-abcd-1234567890af';
            const expiresAtIso = '2026-12-02T10:10:00Z';
            const wireChange = {
                changeId,
                description: 'Make Bob an owner of Acme?',
                expiresAt: expiresAtIso,
                passkeyRequest: { challenge: 'passkey-challenge-1', rpId: 'auth.onenexus.test' },
            };
            const expectedChange = {
                changeId,
                description: 'Make Bob an owner of Acme?',
                expiresAt: new Date(expiresAtIso),
                passkeyRequest: { challenge: 'passkey-challenge-1', rpId: 'auth.onenexus.test' },
            };
            const wireChangeNullPasskey = {
                changeId,
                description: 'Remove Bob as an owner of Acme?',
                expiresAt: expiresAtIso,
                passkeyRequest: null,
            };
            const expectedChangeNullPasskey = {
                changeId,
                description: 'Remove Bob as an owner of Acme?',
                expiresAt: new Date(expiresAtIso),
                passkeyRequest: null,
            };
            const observed: string[] = [];
            const handle = (operation: string, reply: () => Response) =>
                http.post(`${BASE_URL}/api/${operation}`, async ({ request }) => {
                    observed.push(`${operation}:${JSON.stringify(await request.json())}`);
                    return reply();
                });
            server.use(
                handle('AddTenantOwner', () => HttpResponse.json(wireChange)),
                handle('RemoveTenantOwner', () => HttpResponse.json(wireChangeNullPasskey)),
                handle('SendChangeCode', () => new HttpResponse(null, { status: 204 })),
                handle('ConfirmChange', () => new HttpResponse(null, { status: 204 })),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            expect(await cas.addTenantOwner({ userId })).toEqual(expectedChange);
            expect(await cas.removeTenantOwner({ userId })).toEqual(expectedChangeNullPasskey);
            await expect(cas.sendChangeCode({ changeId })).resolves.toBeUndefined();
            await expect(
                cas.confirmChange({
                    changeId,
                    code: '035790',
                }),
            ).resolves.toBeUndefined();
            await expect(
                cas.confirmChange({
                    changeId,
                    passkeyAnswer: {
                        id: 'cred-1',
                        response: { clientDataJSON: 'eyJ0eXBlIjoid2ViYXV0aG4uZ2V0In0=' },
                    },
                }),
            ).resolves.toBeUndefined();
            expect(observed).toEqual([
                `AddTenantOwner:{"userId":"${userId}"}`,
                `RemoveTenantOwner:{"userId":"${userId}"}`,
                `SendChangeCode:{"changeId":"${changeId}"}`,
                `ConfirmChange:{"changeId":"${changeId}","code":"035790"}`,
                `ConfirmChange:{"changeId":"${changeId}","passkeyAnswer":{"id":"cred-1","response":{"clientDataJSON":"eyJ0eXBlIjoid2ViYXV0aG4uZ2V0In0="}}}`,
            ]);
        });

        it('binds company sign-in methods to their generated RPC operations', async () => {
            const changeId = '0193fabc-1234-7def-abcd-1234567890b0';
            const userId = '0193fabc-1234-7def-abcd-1234567890b1';
            const organizationId = '0193fabc-1234-7def-abcd-1234567890b2';
            const identity = `microsoft:3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01:${userId}`;
            const expiresAtIso = '2026-12-03T10:10:00Z';
            const continueAt = `https://auth.onenexus.test/t/confirm-change/${changeId}`;
            const wireChange = {
                changeId,
                description: 'Take Acme Prod out of the organization Acme?',
                expiresAt: expiresAtIso,
                passkeyRequest: null,
                continueAt,
            };
            const expectedChange = {
                changeId,
                description: 'Take Acme Prod out of the organization Acme?',
                expiresAt: new Date(expiresAtIso),
                passkeyRequest: null,
                continueAt,
            };
            const pinnedAtIso = '2026-12-03T09:00:00Z';
            const wireLinks = {
                organization: {
                    id: organizationId,
                    name: 'Acme',
                    directory: {
                        provider: 'microsoft',
                        id: '3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01',
                        name: 'acme.example',
                    },
                    canManage: true,
                },
                ownersManagedElsewhere: true,
                deviceSignIn: {
                    available: true,
                    enabled: false,
                },
                items: [
                    {
                        userId,
                        displayName: 'Bob Tran',
                        email: 'bob@acme.example',
                        kind: 'Member',
                        status: 'Active',
                        identity,
                        directoryAddress: 'bob@acme.example',
                        pinnedAt: pinnedAtIso,
                    },
                ],
                after: 'cursor-2',
                before: null,
            };
            const observed: string[] = [];
            const keys: (string | null)[] = [];
            const handle = (operation: string, reply: () => Response) =>
                http.post(`${BASE_URL}/api/${operation}`, async ({ request }) => {
                    keys.push(request.headers.get('x-nx1-idempotency-key'));
                    observed.push(`${operation}:${JSON.stringify(await request.json())}`);
                    return reply();
                });
            server.use(
                ...[
                    'SetTenantDeviceSignIn',
                    'LeaveOrganization',
                    'ApproveDirectoryLink',
                    'RejectDirectoryLink',
                    'ClearDirectoryPin',
                ].map((operation) => handle(operation, () => HttpResponse.json(wireChange))),
                handle('ListDirectoryLinks', () => HttpResponse.json(wireLinks)),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const link = { userId, identity };
            expect(await cas.setTenantDeviceSignIn({ enabled: true })).toEqual(expectedChange);
            expect(await cas.leaveOrganization({ organizationId })).toEqual(expectedChange);
            expect(await cas.approveDirectoryLink(link)).toEqual(expectedChange);
            expect(await cas.rejectDirectoryLink(link)).toEqual(expectedChange);
            expect(await cas.clearDirectoryPin(link)).toEqual(expectedChange);
            const links = await cas.listDirectoryLinks({ limit: 50 });
            expect(links.organization?.id).toBe(organizationId);
            expect(links.organization?.directory.id).toBe('3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01');
            expect(links.organization?.canManage).toBe(true);
            expect(links.ownersManagedElsewhere).toBe(true);
            expect(links.deviceSignIn).toEqual({ available: true, enabled: false });
            expect(links.items[0]?.identity).toBe(identity);
            expect(links.items[0]?.pinnedAt).toEqual(new Date(pinnedAtIso));
            expect(links.after).toBe('cursor-2');
            expect(observed).toEqual([
                'SetTenantDeviceSignIn:{"enabled":true}',
                `LeaveOrganization:{"organizationId":"${organizationId}"}`,
                `ApproveDirectoryLink:{"identity":"${identity}","userId":"${userId}"}`,
                `RejectDirectoryLink:{"identity":"${identity}","userId":"${userId}"}`,
                `ClearDirectoryPin:{"identity":"${identity}","userId":"${userId}"}`,
                'ListDirectoryLinks:{"limit":50}',
            ]);
            // Every change carries its own key; the read carries none.
            expect(new Set(keys.slice(0, 5)).size).toBe(5);
            expect(keys.slice(0, 5).every((key) => key !== null)).toBe(true);
            expect(keys[5]).toBeNull();
        });

        it('binds authorization policy methods to their generated RPC operations', async () => {
            const observedBodies = new Map<string, unknown>();
            const summary = {
                kind: 'TenantManaged',
                name: 'ReadOnly',
                description: 'Read-only access',
                status: 'Published',
                documentHash: 'sha256:abc',
                contentStateToken: 'state-1',
            };

            server.use(
                http.post(`${BASE_URL}/api/PublishPolicy`, async ({ request }) => {
                    observedBodies.set('publish', await request.json());
                    return HttpResponse.json({
                        kind: 'TenantManaged',
                        disposition: 'Published',
                        reasonCode: 'published',
                        diagnostics: [],
                        contentStateToken: 'state-1',
                    });
                }),
                http.post(`${BASE_URL}/api/ListPolicies`, async ({ request }) => {
                    observedBodies.set('list', await request.json());
                    return HttpResponse.json({ items: [summary] });
                }),
                http.post(`${BASE_URL}/api/GetPolicy`, async ({ request }) => {
                    observedBodies.set('get', await request.json());
                    return HttpResponse.json({
                        policy: {
                            ...summary,
                            document: { Version: '2012-10-17' },
                            createdByUri: 'onenexus:user/user-1',
                            updatedByUri: 'onenexus:user/user-1',
                        },
                    });
                }),
                http.post(`${BASE_URL}/api/UpdatePolicy`, async ({ request }) => {
                    observedBodies.set('update', await request.json());
                    return HttpResponse.json({
                        kind: 'TenantManaged',
                        disposition: 'Published',
                        reasonCode: 'updated',
                        diagnostics: [],
                        contentStateToken: 'state-2',
                    });
                }),
                http.post(`${BASE_URL}/api/DeletePolicy`, async ({ request }) => {
                    observedBodies.set('delete', await request.json());
                    return HttpResponse.json({ name: 'ReadOnly' });
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const publishRequest = {
                name: 'ReadOnly',
                description: 'Read-only access',
                document: { Version: '2012-10-17' },
            };

            const published = await cas.publishPolicy(publishRequest);
            const listed = await cas.listPolicies({ limit: 25, after: 'policy-previous' });
            const fetched = await cas.getPolicy({ kind: 'TenantManaged', name: 'ReadOnly' });
            const updated = await cas.updatePolicy({
                ...publishRequest,
                expectedContentStateToken: 'state-1',
            });
            const deleted = await cas.deletePolicy({
                name: 'ReadOnly',
                expectedContentStateToken: 'state-2',
            });

            expect(published.contentStateToken).toBe('state-1');
            expect(listed.items).toEqual([summary]);
            expect(fetched.policy.createdByUri).toBe('onenexus:user/user-1');
            expect(fetched.policy.document).toEqual({ Version: '2012-10-17' });
            expect(updated.contentStateToken).toBe('state-2');
            expect(deleted.name).toBe('ReadOnly');
            expect(observedBodies).toEqual(
                new Map<string, unknown>([
                    [
                        'publish',
                        {
                            name: 'ReadOnly',
                            description: 'Read-only access',
                            document: { Version: '2012-10-17' },
                        },
                    ],
                    ['list', { limit: 25, after: 'policy-previous' }],
                    ['get', { kind: 'TenantManaged', name: 'ReadOnly' }],
                    [
                        'update',
                        {
                            name: 'ReadOnly',
                            description: 'Read-only access',
                            document: { Version: '2012-10-17' },
                            expectedContentStateToken: 'state-1',
                        },
                    ],
                    [
                        'delete',
                        {
                            name: 'ReadOnly',
                            expectedContentStateToken: 'state-2',
                        },
                    ],
                ]),
            );
        });

        it('preserves explicit null contentStateToken on rejected publishPolicy and updatePolicy responses', async () => {
            server.use(
                http.post(`${BASE_URL}/api/PublishPolicy`, () =>
                    HttpResponse.json({
                        kind: 'TenantManaged',
                        disposition: 'Rejected',
                        reasonCode: 'invalid_document',
                        diagnostics: ['Statement array is required.'],
                        contentStateToken: null,
                    }),
                ),
                http.post(`${BASE_URL}/api/UpdatePolicy`, () =>
                    HttpResponse.json({
                        kind: 'TenantManaged',
                        disposition: 'Rejected',
                        reasonCode: 'invalid_document',
                        diagnostics: ['Statement array is required.'],
                        contentStateToken: null,
                    }),
                ),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const published = await cas.publishPolicy({
                name: 'Broken',
                document: { Version: '2012-10-17' },
            });
            const updated = await cas.updatePolicy({
                name: 'Broken',
                document: { Version: '2012-10-17' },
                expectedContentStateToken: 'state-1',
            });

            expect(published.disposition).toBe('Rejected');
            expect(published.diagnostics).toEqual(['Statement array is required.']);
            expect(published.contentStateToken).toBeNull();
            expect(updated.disposition).toBe('Rejected');
            expect(updated.diagnostics).toEqual(['Statement array is required.']);
            expect(updated.contentStateToken).toBeNull();
        });

        it('binds role, relationship, and user-list methods to generated RPC operations', async () => {
            const roleUri = 'onenexus:role/Reader';
            const assignee = { kind: 'User' as const, uri: 'onenexus:user/user-1' };
            const policy = { kind: 'TenantManaged' as const, name: 'ReadOnly' };
            const role = { roleUri, name: 'Reader' };
            const timestampIso = '2026-07-18T10:00:00Z';
            const wireAssignment = {
                assignmentId: ASSIGNMENT_ID,
                roleUri,
                assignee,
                stateToken: 'assignment-state-1',
                assignedByUri: 'onenexus:user/admin-1',
                assignedAtUtc: timestampIso,
            };
            const expectedAssignment = {
                ...wireAssignment,
                assignedAtUtc: new Date(timestampIso),
            };
            const wireAttachment = {
                attachmentId: ATTACHMENT_ID,
                policy,
                roleUri,
                stateToken: 'attachment-state-1',
                attachedByUri: 'onenexus:user/admin-1',
                attachedAtUtc: timestampIso,
            };
            const expectedAttachment = {
                ...wireAttachment,
                attachedAtUtc: new Date(timestampIso),
            };
            const observedOperations: string[] = [];
            const respond = (operation: string, body: object) => {
                observedOperations.push(operation);
                return HttpResponse.json(body);
            };

            server.use(
                http.post(`${BASE_URL}/api/CreateRole`, () =>
                    respond('CreateRole', { created: true, role }),
                ),
                http.post(`${BASE_URL}/api/UpdateRoleDescription`, async ({ request }) => {
                    observedOperations.push(
                        `UpdateRoleDescription:${JSON.stringify(await request.json())}`,
                    );
                    return HttpResponse.json({
                        role: { ...role, description: 'Read-only access' },
                    });
                }),
                http.post(`${BASE_URL}/api/ListRoles`, () =>
                    respond('ListRoles', { items: [role] }),
                ),
                http.post(`${BASE_URL}/api/DeleteRole`, () =>
                    respond('DeleteRole', { removed: true, roleUri }),
                ),
                http.post(`${BASE_URL}/api/AssignRole`, () =>
                    respond('AssignRole', { created: true, assignment: wireAssignment }),
                ),
                http.post(`${BASE_URL}/api/RemoveRoleAssignment`, () =>
                    respond('RemoveRoleAssignment', { removed: true }),
                ),
                http.post(`${BASE_URL}/api/ListRoleAssignments`, () =>
                    respond('ListRoleAssignments', { items: [wireAssignment] }),
                ),
                http.post(`${BASE_URL}/api/AttachPolicyToRole`, () =>
                    respond('AttachPolicyToRole', { created: true, attachment: wireAttachment }),
                ),
                http.post(`${BASE_URL}/api/DetachPolicyFromRole`, () =>
                    respond('DetachPolicyFromRole', { removed: true }),
                ),
                http.post(`${BASE_URL}/api/ListPolicyAttachments`, () =>
                    respond('ListPolicyAttachments', { items: [wireAttachment] }),
                ),
                http.post(`${BASE_URL}/api/ListRolePolicies`, () =>
                    respond('ListRolePolicies', { items: [wireAttachment] }),
                ),
                http.post(`${BASE_URL}/api/ListUsers`, () =>
                    respond('ListUsers', {
                        items: [
                            {
                                userId: USER_ID,
                                userUri: 'onenexus:user/user-1',
                                email: 'a@b.c',
                                displayName: 'A B',
                                kind: 'Member',
                                emailConfirmed: true,
                                status: 'Active',
                                createdAt: timestampIso,
                            },
                        ],
                    }),
                ),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            expect(await cas.createRole({ name: 'Reader' })).toMatchObject({ created: true, role });
            expect(
                await cas.updateRoleDescription({
                    roleUri,
                    description: 'Read-only access',
                }),
            ).toMatchObject({ role: { ...role, description: 'Read-only access' } });
            expect((await cas.listRoles()).items).toEqual([role]);
            expect(await cas.deleteRole({ roleUri })).toMatchObject({ removed: true, roleUri });
            expect(await cas.assignRole({ roleUri, assignee })).toMatchObject({
                created: true,
                assignment: expectedAssignment,
            });
            expect(
                await cas.removeRoleAssignment({
                    roleUri,
                    assignee,
                    expectedStateToken: 'assignment-state-1',
                }),
            ).toEqual({ removed: true });
            expect((await cas.listRoleAssignments({ roleUri })).items).toEqual([
                expectedAssignment,
            ]);
            expect(await cas.attachPolicyToRole({ policy, roleUri })).toMatchObject({
                created: true,
                attachment: expectedAttachment,
            });
            expect(
                await cas.detachPolicyFromRole({
                    policy,
                    roleUri,
                    expectedStateToken: 'attachment-state-1',
                }),
            ).toEqual({ removed: true });
            expect((await cas.listPolicyAttachments({ policy })).items).toEqual([
                expectedAttachment,
            ]);
            expect((await cas.listRolePolicies({ roleUri })).items).toEqual([expectedAttachment]);
            expect((await cas.listUsers({ limit: 10 })).items[0]?.userUri).toBe(
                'onenexus:user/user-1',
            );
            expect(observedOperations).toEqual([
                'CreateRole',
                'UpdateRoleDescription:{"description":"Read-only access","roleUri":"onenexus:role/Reader"}',
                'ListRoles',
                'DeleteRole',
                'AssignRole',
                'RemoveRoleAssignment',
                'ListRoleAssignments',
                'AttachPolicyToRole',
                'DetachPolicyFromRole',
                'ListPolicyAttachments',
                'ListRolePolicies',
                'ListUsers',
            ]);
        });
    });

    describe('error mapping', () => {
        it('rejects a 200 response with a top-level JSON null body', async () => {
            server.use(
                http.post(
                    `${BASE_URL}/api/ListUsers`,
                    () =>
                        new HttpResponse('null', {
                            status: 200,
                            headers: { 'content-type': 'application/json' },
                        }),
                ),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            await expect(cas.listUsers()).rejects.toThrow(/empty or null response body/);
        });

        it('translates a 409 with already_exists into AlreadyExistsError', async () => {
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, () =>
                    HttpResponse.json(
                        {
                            type: 'https://onenexus.cloud/errors/already-exists',
                            title: 'User already exists',
                            status: 409,
                            detail: "User 'a@b.c' already exists.",
                            instance: '/api/CreateUser',
                            code: 'already_exists',
                            requestId: 'trace-conflict',
                        },
                        { status: 409, headers: { 'content-type': 'application/problem+json' } },
                    ),
                ),
            );

            const cas = new CasClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 0 }),
            });

            const promise = cas.createUser({
                email: 'a@b.c',
                displayName: 'A B',
            });

            await expect(promise).rejects.toBeInstanceOf(AlreadyExistsError);
            await promise.catch((error: unknown) => {
                const e = error as AlreadyExistsError;
                expect(e.code).toBe('already_exists');
                expect(e.requestId).toBe('trace-conflict');
                expect(e.detail).toBe("User 'a@b.c' already exists.");
            });
        });

        it('translates a 400 with field errors into InvalidArgumentError with fieldErrors populated', async () => {
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, () =>
                    HttpResponse.json(
                        {
                            code: 'invalid_argument',
                            status: 400,
                            detail: 'See errors for per-field details.',
                            errors: { email: ['Required.'], displayName: ['Required.'] },
                        },
                        { status: 400, headers: { 'content-type': 'application/problem+json' } },
                    ),
                ),
            );

            const cas = new CasClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 0 }),
            });

            const promise = cas.createUser({
                email: '',
                displayName: '',
            });

            await expect(promise).rejects.toBeInstanceOf(InvalidArgumentError);
            await promise.catch((error: unknown) => {
                const e = error as InvalidArgumentError;
                expect(e.fieldErrors).toEqual({
                    email: ['Required.'],
                    displayName: ['Required.'],
                });
            });
        });
    });

    describe('401 retry with server-clock update', () => {
        it('end-to-end through CasClient: first 401 records server time; retry resolves fresh token and succeeds', async () => {
            vi.spyOn(Math, 'random').mockReturnValue(0);
            const stale: AccessToken = {
                accessToken: 'at-stale',
                tokenType: 'Bearer',
                expiresAt: new Date('2030-01-01T00:00:00Z'),
            };
            const fresh: AccessToken = { ...stale, accessToken: 'at-fresh' };
            const cutoff = Date.now() + 60_000;

            const resolve = vi.fn((context: ClientContext) =>
                Promise.resolve(context.clock.serverNow() >= cutoff ? fresh : stale),
            );
            const credentials: Credentials = { resolve };

            const observedAuth: string[] = [];
            let serverCallCount = 0;

            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, ({ request }) => {
                    observedAuth.push(request.headers.get('authorization') ?? '');
                    serverCallCount += 1;
                    if (serverCallCount === 1) {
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
                    return HttpResponse.json(userResponse());
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials });
            const result = await cas.createUser({
                email: 'a@b.c',
                displayName: 'A B',
            });

            expect(result.user.email).toBe('a@b.c');
            expect(observedAuth).toEqual(['Bearer at-stale', 'Bearer at-fresh']);
            expect(resolve).toHaveBeenCalledTimes(2);
        });
    });

    describe('cancellation', () => {
        it('aborts an in-flight request when the caller-supplied signal fires', async () => {
            let serverResolved = false;
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, async () => {
                    await new Promise((r) => setTimeout(r, 250));
                    serverResolved = true;
                    return HttpResponse.json(userResponse());
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const controller = new AbortController();
            setTimeout(() => controller.abort(), 10);

            await expect(
                cas.createUser(
                    {
                        email: 'a@b.c',
                        displayName: 'A B',
                    },
                    { signal: controller.signal },
                ),
            ).rejects.toBeDefined();
            expect(serverResolved).toBe(false);
        });
    });

    describe('instance isolation', () => {
        it('two clients with different credentials do not share auth state', async () => {
            const observed: string[] = [];

            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, ({ request }) => {
                    observed.push(request.headers.get('authorization') ?? '');
                    return HttpResponse.json(userResponse());
                }),
            );

            const casA = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds('userA') });
            const casB = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds('userB') });

            // Issue concurrently to ensure no module-level state can leak
            // between them under race conditions.
            await Promise.all([
                casA.createUser({
                    email: 'a@a.c',
                    displayName: 'A',
                }),
                casB.createUser({
                    email: 'b@b.c',
                    displayName: 'B',
                }),
            ]);

            expect(observed).toHaveLength(2);
            expect(new Set(observed)).toEqual(new Set(['Bearer at-userA', 'Bearer at-userB']));
        });
    });

    describe('method binding ergonomics', () => {
        it('methods are auto-bound — destructuring keeps `this`', async () => {
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, () =>
                    HttpResponse.json(userResponse({ email: 'x@x.c', displayName: 'X' })),
                ),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const { createUser } = cas;

            const result = await createUser({
                email: 'x@x.c',
                displayName: 'X',
            });
            expect(result.user.email).toBe('x@x.c');
        });
    });

    describe('strict public models and enum companions', () => {
        it('exports strict non-nullable required fields and enum value maps', () => {
            expect(UserLifecycleState.Active).toBe('Active');
            expect(UserLifecycleStateObject.Suspended).toBe('Suspended');
            const status: UserLifecycleState = UserLifecycleState.Active;
            expect(status).toBe('Active');
            expectTypeOf<CreateUserRequest['email']>().toEqualTypeOf<string>();
            expectTypeOf<CreateUserRequest['displayName']>().toEqualTypeOf<string>();
        });
    });

    describe('OneNexusSdk, caller idempotencyKey, and listAllUsers paging', () => {
        it('uses caller-supplied idempotencyKey across retries and rejects invalid keys before calling fetch', async () => {
            const observedKeys: (string | null)[] = [];
            server.use(
                http.post(`${BASE_URL}/api/CreateUser`, ({ request }) => {
                    observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                    if (observedKeys.length === 1) {
                        return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                    }
                    return HttpResponse.json(userResponse());
                }),
            );

            const sdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with('cas', BASE_URL),
                maxRetries: 1,
                maxRetryDelayMs: 0,
            });
            const cas = new CasClient({ sdk, credentials: staticCreds() });

            await expect(
                cas.createUser({ email: 'a@b.c', displayName: 'A' }, { idempotencyKey: 'short' }),
            ).rejects.toThrow(TypeError);
            expect(observedKeys).toEqual([]);

            const callerKey = 'caller_key_2026-12-04.01';
            await cas.createUser({ email: 'a@b.c', displayName: 'A' }, { idempotencyKey: callerKey });
            expect(observedKeys).toEqual([callerKey, callerKey]);
        });

        it('listAllUsers pages across cursors without mutating request and throws on repeated cursor', async () => {
            const observedAfter: (string | null | undefined)[] = [];
            server.use(
                http.post(`${BASE_URL}/api/ListUsers`, async ({ request }) => {
                    const body = (await request.json()) as { after?: string | null };
                    observedAfter.push(body.after);
                    if (!body.after) {
                        return HttpResponse.json({
                            items: [{ userId: '0193fabc-1234-7def-abcd-123456789001', email: 'a@b.c', displayName: 'A', status: 'Active' }],
                            after: 'cursor-1',
                            before: null,
                        });
                    }
                    return HttpResponse.json({
                        items: [{ userId: '0193fabc-1234-7def-abcd-123456789002', email: 'b@b.c', displayName: 'B', status: 'Active' }],
                        after: null,
                        before: 'cursor-1',
                    });
                }),
            );

            const cas = new CasClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const req = { limit: 1, after: 'untouched' as string | null };
            const users: string[] = [];
            for await (const user of cas.listAllUsers(req)) {
                users.push(user.userId);
            }
            expect(users).toEqual(['0193fabc-1234-7def-abcd-123456789001', '0193fabc-1234-7def-abcd-123456789002']);
            expect(req.after).toBe('untouched');
            expect(observedAfter).toEqual([null, 'cursor-1']);
        });

        it('listMyTenants enforces timeoutMs when custom fetch returns headers immediately and delays JSON body', async () => {
            const encoder = new TextEncoder();
            let bodyCancelled = false;
            let bodyTimer: ReturnType<typeof setTimeout> | undefined;
            const sdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with('cas', BASE_URL),
                timeoutMs: 25,
                maxRetries: 0,
                fetch: () => {
                    const stream = new ReadableStream<Uint8Array>({
                        start(controller) {
                            bodyTimer = setTimeout(() => {
                                controller.enqueue(encoder.encode(JSON.stringify({ tenants: [] })));
                                controller.close();
                            }, 200);
                        },
                        cancel() {
                            bodyCancelled = true;
                            if (bodyTimer !== undefined) clearTimeout(bodyTimer);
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
            const cas = new CasClient({ sdk, credentials: staticCreds() });

            const started = Date.now();
            await expect(cas.listMyTenants()).rejects.toMatchObject({ name: 'TimeoutError' });
            expect(Date.now() - started).toBeLessThan(150);
            expect(bodyCancelled).toBe(true);
        });

        it('listMyTenants propagates a caller-supplied Error abort reason while reading a streamed 422 problem body', async () => {
            const controller = new AbortController();
            const reason = new Error('route changed');
            let bodyCancelled = false;

            const sdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with('cas', BASE_URL),
                maxRetries: 0,
                fetch: () => {
                    const stream = new ReadableStream<Uint8Array>({
                        cancel() {
                            bodyCancelled = true;
                        },
                    });
                    setTimeout(() => controller.abort(reason), 10);
                    return Promise.resolve(
                        new Response(stream, {
                            status: 422,
                            headers: { 'content-type': 'application/problem+json' },
                        }),
                    );
                },
            });
            const cas = new CasClient({ sdk, credentials: staticCreds() });

            await expect(cas.listMyTenants({ signal: controller.signal })).rejects.toBe(reason);
            expect(bodyCancelled).toBe(true);
        });

        it('listMyTenants keeps a completed 502 HttpResponseError stable in parseHttpError after abort', async () => {
            const controller = new AbortController();
            const sdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with('cas', BASE_URL),
                timeoutMs: 80,
                maxRetries: 0,
                fetch: () =>
                    Promise.resolve(
                        new Response('<html>bad gateway</html>', {
                            status: 502,
                            headers: { 'content-type': 'text/html' },
                        }),
                    ),
            });
            const cas = new CasClient({ sdk, credentials: staticCreds() });

            let caught: unknown;
            try {
                await cas.listMyTenants({ signal: controller.signal });
            } catch (error) {
                caught = error;
            }

            expect(caught).toBeInstanceOf(HttpResponseError);
            const httpErr = caught as HttpResponseError;
            expect(await httpErr.response.text()).toBe('<html>bad gateway</html>');
            expect(await parseHttpError(httpErr)).toBe(httpErr);

            controller.abort();
            expect(await parseHttpError(httpErr)).toBe(httpErr);
        });
    });
});
