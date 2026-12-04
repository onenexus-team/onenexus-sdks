import {
    AlreadyExistsError,
    InvalidArgumentError,
    NotFoundError,
    OneNexusSdk,
    ServiceCatalog,
    TokenGrantCredentials,
    type AccessToken,
    type ClientContext,
    type Credentials,
} from '@onenexus-team/sdk-core';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { afterAll, afterEach, beforeAll, describe, expect, expectTypeOf, it, vi } from 'vitest';

import { CasSupportClient } from '../src/client.js';
import {
    TenantStatus,
    TenantStatusObject,
    type CedarDiagnosticEntity,
    type CedarDiagnosticValue,
    type CreateTenantRequest,
    type EvaluateAuthorizationRequest,
    type ListTenantsRequest,
    type ListTenantUsersRequest,
    type ListTenantUsersResponse,
    type SearchUsersRequest,
    type SearchUsersResponse,
} from '../src/index.js';

const BASE_URL = 'https://cas.test.invalid';
const TENANT_ID = '0193fabc-1234-7def-abcd-1234567890aa';
const USER_ID = '0193fabc-1234-7def-abcd-1234567890ab';

function staticCreds(label = 'static'): Credentials {
    return new TokenGrantCredentials({
        token: {
            accessToken: `at-${label}`,
            tokenType: 'Bearer',
            expiresAt: new Date('2030-01-01T00:00:00Z'),
        },
    });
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

describe('CasSupportClient', () => {
    describe('happy path', () => {
        it('createTenant POSTs to /support-api/CreateTenant with the request body and Bearer auth, parses the response', async () => {
            let observedBody: unknown;
            let observedAuth: string | null = null;
            let observedIdempotencyKey: string | null = null;

            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, async ({ request }) => {
                    observedAuth = request.headers.get('authorization');
                    observedIdempotencyKey = request.headers.get('x-nx1-idempotency-key');
                    observedBody = await request.json();
                    return HttpResponse.json({
                        tenantId: TENANT_ID,
                    });
                }),
            );

            const support = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds('happy'),
            });
            const result = await support.createTenant({
                displayName: 'Acme Inc',
                rootEmail: 'admin@acme.test',
                rootDisplayName: 'Acme Admin',
            });

            expect(result.tenantId).toBe(TENANT_ID);
            expect(observedAuth).toBe('Bearer at-happy');
            expect(observedIdempotencyKey).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
            expect(observedBody).toEqual({
                displayName: 'Acme Inc',
                rootEmail: 'admin@acme.test',
                rootDisplayName: 'Acme Admin',
            });
        });

        it('describeTenant and addTenantUser bind through the same transport', async () => {
            server.use(
                http.post(`${BASE_URL}/support-api/DescribeTenant`, () =>
                    HttpResponse.json({
                        data: {
                            tenantId: '0193fabc-1234-7def-abcd-1234567890ab',
                            displayName: 'Acme Inc',
                            status: 'Active',
                            createdAt: '2026-05-13T10:00:00Z',
                        },
                    }),
                ),
                http.post(`${BASE_URL}/support-api/AddTenantUser`, () =>
                    HttpResponse.json({
                        user: {
                            userId: '0193fabc-1234-7def-abcd-1234567890ab',
                            userUri: 'onenexus:user/0193fabc-1234-7def-abcd-1234567890ab',
                            tenantId: '0193fabc-1234-7def-abcd-1234567890ac',
                            email: 'a@b.c',
                            displayName: 'A B',
                            emailConfirmed: false,
                            createdAt: '2026-05-13T10:00:00Z',
                        },
                    }),
                ),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });

            const tenant = await support.describeTenant({
                tenantId: '0193fabc-1234-7def-abcd-1234567890ab',
            });
            expect(tenant.data.displayName).toBe('Acme Inc');
            expect(tenant.data.status).toBe(TenantStatus.Active);
            expect(tenant.data.createdAt).toEqual(new Date('2026-05-13T10:00:00Z'));

            const created = await support.addTenantUser({
                tenantId: '0193fabc-1234-7def-abcd-1234567890ac',
                email: 'a@b.c',
                displayName: 'A B',
            });
            expect(created.user.email).toBe('a@b.c');
        });

        it.each([undefined, null, 'nguyễn an'])(
            'listTenantUsers accepts query %s and returns lifecycle status',
            async (query) => {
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
                            status: 'Suspended',
                            createdAt: createdAtIso,
                        },
                    ],
                    before: USER_ID,
                    after: null,
                };
                const expected: ListTenantUsersResponse = {
                    items: [
                        {
                            userId: USER_ID,
                            userUri: `onenexus:user/${USER_ID}`,
                            email: 'an.nguyen@acme.test',
                            displayName: 'Nguyễn Văn An',
                            kind: 'Member',
                            emailConfirmed: true,
                            status: 'Suspended',
                            createdAt: new Date(createdAtIso),
                        },
                    ],
                    before: USER_ID,
                    after: null,
                };
                let observedBody: unknown;
                server.use(
                    http.post(`${BASE_URL}/support-api/ListTenantUsers`, async ({ request }) => {
                        observedBody = await request.json();
                        return HttpResponse.json(wireResponse);
                    }),
                );

                const support = new CasSupportClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                });
                const req = {
                    tenantId: '0193fabc-1234-7def-abcd-1234567890ac',
                    limit: 20,
                    after: USER_ID,
                    ...(query !== undefined && { query }),
                };

                expect(await support.listTenantUsers(req)).toEqual(expected);
                expect(observedBody).toEqual(req);
            },
        );

        it('searchUsers sends the query and cursor and returns users with tenant details', async () => {
            const wireResponse = {
                items: [
                    {
                        userId: USER_ID,
                        userUri: `onenexus:user/${USER_ID}`,
                        email: 'an.nguyen@acme.test',
                        displayName: 'Nguyễn Văn An',
                        status: 'Deleted',
                        tenantId: '0193fabc-1234-7def-abcd-1234567890ac',
                        tenantName: 'Acme',
                    },
                ],
                before: USER_ID,
                after: null,
            };
            const expected: SearchUsersResponse = {
                items: [
                    {
                        userId: USER_ID,
                        userUri: `onenexus:user/${USER_ID}`,
                        email: 'an.nguyen@acme.test',
                        displayName: 'Nguyễn Văn An',
                        status: 'Deleted',
                        tenantId: '0193fabc-1234-7def-abcd-1234567890ac',
                        tenantName: 'Acme',
                    },
                ],
                before: USER_ID,
                after: null,
            };
            let observedBody: unknown;
            let observedAuth: string | null = null;
            server.use(
                http.post(`${BASE_URL}/support-api/SearchUsers`, async ({ request }) => {
                    observedBody = await request.json();
                    observedAuth = request.headers.get('authorization');
                    return HttpResponse.json(wireResponse);
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const { searchUsers } = support;
            const req: SearchUsersRequest = { query: 'nguyễn an', limit: 20, after: USER_ID };

            expect(await searchUsers(req)).toEqual(expected);
            expect(observedBody).toEqual(req);
            expect(observedAuth).toBe('Bearer at-static');
        });

        it('accepts quoted string page limits on listTenants, listTenantUsers, and searchUsers', async () => {
            const observed = new Map<string, unknown>();
            server.use(
                http.post(`${BASE_URL}/support-api/ListTenants`, async ({ request }) => {
                    observed.set('listTenants', await request.json());
                    return HttpResponse.json({ items: [] });
                }),
                http.post(`${BASE_URL}/support-api/ListTenantUsers`, async ({ request }) => {
                    observed.set('listTenantUsers', await request.json());
                    return HttpResponse.json({ items: [] });
                }),
                http.post(`${BASE_URL}/support-api/SearchUsers`, async ({ request }) => {
                    observed.set('searchUsers', await request.json());
                    return HttpResponse.json({ items: [] });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            await support.listTenants({ limit: '20' });
            await support.listTenantUsers({ tenantId: TENANT_ID, limit: '25' });
            await support.searchUsers({ query: 'alice', limit: '30' });

            expect(observed).toEqual(
                new Map<string, unknown>([
                    ['listTenants', { limit: '20' }],
                    ['listTenantUsers', { tenantId: TENANT_ID, limit: '25' }],
                    ['searchUsers', { query: 'alice', limit: '30' }],
                ]),
            );
            expectTypeOf<ListTenantsRequest['limit']>().toEqualTypeOf<
                number | string | undefined
            >();
            expectTypeOf<ListTenantUsersRequest['limit']>().toEqualTypeOf<
                number | string | undefined
            >();
            expectTypeOf<SearchUsersRequest['limit']>().toEqualTypeOf<
                number | string | undefined
            >();
        });

        it.each([
            ['suspendTenantUser', 'SuspendTenantUser', 'Suspended'],
            ['unsuspendTenantUser', 'UnsuspendTenantUser', 'Active'],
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
                const observedKeys: (string | null)[] = [];
                const observedBodies: unknown[] = [];
                server.use(
                    http.post(`${BASE_URL}/support-api/${operation}`, async ({ request }) => {
                        observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                        observedBodies.push(await request.json());
                        if (observedKeys.length % 2 === 1) {
                            return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                        }
                        return HttpResponse.json({ userId: req.userId, status });
                    }),
                );

                const support = new CasSupportClient({
                    baseUrl: BASE_URL,
                    credentials: staticCreds(),
                    sdk: new OneNexusSdk({ maxRetries: 1, maxRetryDelayMs: 0 }),
                });
                const call = support[method];

                expect(await call(req)).toEqual({ userId: req.userId, status });
                expect(await call(req)).toEqual({ userId: req.userId, status });
                expect(randomUUID).toHaveBeenCalledTimes(2);
                expect(observedKeys).toEqual([firstKey, firstKey, secondKey, secondKey]);
                for (const key of observedKeys) {
                    expect(key).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
                }
                expect(observedBodies).toEqual([req, req, req, req]);
            },
        );

        it('removeTenantUser creates one key per call, reuses it across retries, and resolves on 204', async () => {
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
                http.post(`${BASE_URL}/support-api/RemoveTenantUser`, async ({ request }) => {
                    observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                    observedBodies.push(await request.json());
                    if (observedKeys.length % 2 === 1) {
                        return HttpResponse.json({ code: 'unavailable' }, { status: 503 });
                    }
                    return new HttpResponse(null, { status: 204 });
                }),
            );

            const support = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 1, maxRetryDelayMs: 0 }),
            });

            await expect(support.removeTenantUser(req)).resolves.toBeUndefined();
            // A repeat is a new call with a new key; CAS answers 204 again.
            await expect(support.removeTenantUser(req)).resolves.toBeUndefined();
            expect(randomUUID).toHaveBeenCalledTimes(2);
            expect(observedKeys).toEqual([firstKey, firstKey, secondKey, secondKey]);
            expect(observedBodies).toEqual([req, req, req, req]);
        });

        it('describeAccount finds the account by address, and deleteAccount deletes it by the returned id', async () => {
            const accountId = '0193fabc-1234-7def-abcd-1234567890ae';
            const observed: { path: string; key: string | null; body: unknown }[] = [];
            let deleted = false;
            server.use(
                http.post(`${BASE_URL}/support-api/DescribeAccount`, async ({ request }) => {
                    observed.push({
                        path: 'DescribeAccount',
                        key: request.headers.get('x-nx1-idempotency-key'),
                        body: await request.json(),
                    });
                    return HttpResponse.json({ accountId, displayName: 'Alice Nguyen', liveUserCount: 0 });
                }),
                http.post(`${BASE_URL}/support-api/DeleteAccount`, async ({ request }) => {
                    observed.push({
                        path: 'DeleteAccount',
                        key: request.headers.get('x-nx1-idempotency-key'),
                        body: await request.json(),
                    });
                    if (deleted) {
                        return HttpResponse.json(
                            { code: 'not_found', status: 404, detail: 'No account has this id.' },
                            { status: 404, headers: { 'content-type': 'application/problem+json' } },
                        );
                    }
                    deleted = true;
                    return new HttpResponse(null, { status: 204 });
                }),
            );
            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });

            const account = await support.describeAccount({ email: 'alice@acme.test' });
            await expect(support.deleteAccount({ accountId: account.accountId })).resolves.toBeUndefined();
            // A repeat names the same, now deleted, account: never a newer one at the address.
            await expect(support.deleteAccount({ accountId: account.accountId })).rejects.toBeInstanceOf(
                NotFoundError,
            );

            expect(account).toEqual({ accountId, displayName: 'Alice Nguyen', liveUserCount: 0 });
            expect(observed[0]).toEqual({ path: 'DescribeAccount', key: null, body: { email: 'alice@acme.test' } });
            expect(observed[1]?.path).toBe('DeleteAccount');
            expect(observed[1]?.key).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
            expect(observed[1]?.body).toEqual({ accountId });
        });

        it('reads decimal-string integer fields for describeAccount and resendInvitation', async () => {
            const accountId = '0193fabc-1234-7def-abcd-1234567890ae';
            server.use(
                http.post(`${BASE_URL}/support-api/DescribeAccount`, () =>
                    HttpResponse.json({
                        accountId,
                        displayName: 'Alice Nguyen',
                        liveUserCount: '2',
                    }),
                ),
                http.post(`${BASE_URL}/support-api/ResendInvitation`, () =>
                    HttpResponse.json({
                        userId: USER_ID,
                        acceptInvitationExpiresAt: '2026-07-31T00:00:00Z',
                        invitationSendCount: '3',
                    }),
                ),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const account = await support.describeAccount({ email: 'alice@acme.test' });
            const invitation = await support.resendInvitation({ userId: USER_ID });

            expect(account.liveUserCount).toBe(2);
            expect(invitation.invitationSendCount).toBe(3);
        });

        it('resendInvitation POSTs the user ID and returns invitation details', async () => {
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/support-api/ResendInvitation`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json({
                        userId: USER_ID,
                        acceptInvitationExpiresAt: '2026-07-31T00:00:00Z',
                        invitationSendCount: 2,
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const result = await support.resendInvitation({ userId: USER_ID });

            expect(observedBody).toEqual({ userId: USER_ID });
            expect(result.userId).toBe(USER_ID);
            expect(result.acceptInvitationExpiresAt).toEqual(new Date('2026-07-31T00:00:00Z'));
            expect(result.invitationSendCount).toBe(2);
        });

        it('suspendTenant POSTs the tenant ID and returns its suspended status', async () => {
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/support-api/SuspendTenant`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json({ tenantId: TENANT_ID, status: 'Suspended' });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const result = await support.suspendTenant({ tenantId: TENANT_ID });

            expect(observedBody).toEqual({ tenantId: TENANT_ID });
            expect(result.tenantId).toBe(TENANT_ID);
            expect(result.status).toBe('Suspended');
        });

        it('unsuspendTenant POSTs the tenant ID and returns its active status', async () => {
            let observedBody: unknown;
            server.use(
                http.post(`${BASE_URL}/support-api/UnsuspendTenant`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json({ tenantId: TENANT_ID, status: 'Active' });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const result = await support.unsuspendTenant({ tenantId: TENANT_ID });

            expect(observedBody).toEqual({ tenantId: TENANT_ID });
            expect(result.tenantId).toBe(TENANT_ID);
            expect(result.status).toBe('Active');
        });

        it('resetTenantSignInPolicy POSTs the tenant ID and membership version with a key and resolves on 204', async () => {
            let observedBody: unknown;
            let observedKey: string | null = null;
            server.use(
                http.post(`${BASE_URL}/support-api/ResetTenantSignInPolicy`, async ({ request }) => {
                    observedKey = request.headers.get('x-nx1-idempotency-key');
                    observedBody = await request.json();
                    return new HttpResponse(null, { status: 204 });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            await expect(
                support.resetTenantSignInPolicy({ tenantId: TENANT_ID, membershipVersion: 3 }),
            ).resolves.toBeUndefined();

            expect(observedBody).toEqual({ tenantId: TENANT_ID, membershipVersion: 3 });
            expect(observedKey).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
        });

        it('binds organization and managed-domain methods to their generated RPC operations', async () => {
            const organizationId = '0193fabc-1234-7def-abcd-1234567890b2';
            const accountId = '0193fabc-1234-7def-abcd-1234567890b3';
            const observed: string[] = [];
            const keys: (string | null)[] = [];
            const handle = (operation: string, reply: () => Response) =>
                http.post(`${BASE_URL}/support-api/${operation}`, async ({ request }) => {
                    keys.push(request.headers.get('x-nx1-idempotency-key'));
                    observed.push(`${operation}:${JSON.stringify(await request.json())}`);
                    return reply();
                });
            server.use(
                handle('CreateOrganization', () => HttpResponse.json({ organizationId })),
                handle('ListOrganizations', () =>
                    HttpResponse.json({
                        organizations: [
                            {
                                organizationId,
                                name: 'Acme',
                                directoryProvider: 'microsoft',
                                directoryId: '3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01',
                                directoryName: 'acme.example',
                                createdAt: '2026-12-04T09:00:00Z',
                                tenantCount: 2,
                                roles: [
                                    {
                                        accountId,
                                        email: 'linh@acme.example',
                                        displayName: 'Linh',
                                        role: 'Admin',
                                        accepted: true,
                                        pinned: true,
                                        version: 4,
                                    },
                                ],
                            },
                        ],
                        after: null,
                    }),
                ),
                ...[
                    'AddOrganizationAdmin',
                    'ClearOrganizationPin',
                    'RecoverOrganization',
                    'DisconnectOrganizationDirectory',
                    'RemoveOrganization',
                    'StopOrganizationDomain',
                    'MoveOrganizationDomain',
                    'ClearManagedIdentity',
                ].map((operation) => handle(operation, () => new HttpResponse(null, { status: 204 }))),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const created = await support.createOrganization(
                { name: 'Acme', adminEmail: 'linh@acme.example' },
                { idempotencyKey: 'create-acme-0000000001' },
            );
            expect(created.organizationId).toBe(organizationId);
            const page = await support.listOrganizations({ query: 'Acme', limit: 10 });
            expect(page.organizations[0]?.roles[0]?.version).toBe(4);
            expect(page.organizations[0]?.tenantCount).toBe(2);
            await support.addOrganizationAdmin({ organizationId, email: 'an@acme.example' });
            await support.clearOrganizationPin({ organizationId, accountId, version: 4 });
            await support.recoverOrganization({
                organizationId,
                adminEmail: 'an@acme.example',
                keepAccountIds: [accountId],
            });
            await support.disconnectOrganizationDirectory({
                organizationId,
                directoryId: '3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01',
            });
            await support.removeOrganization({ organizationId });
            await support.stopOrganizationDomain({ domain: 'acme.example', remove: true });
            await support.moveOrganizationDomain({ domain: 'acme.example', organizationId });
            await support.clearManagedIdentity({ accountId });

            expect(observed).toEqual([
                'CreateOrganization:{"adminEmail":"linh@acme.example","name":"Acme"}',
                'ListOrganizations:{"limit":10,"query":"Acme"}',
                `AddOrganizationAdmin:{"email":"an@acme.example","organizationId":"${organizationId}"}`,
                `ClearOrganizationPin:{"accountId":"${accountId}","organizationId":"${organizationId}","version":4}`,
                `RecoverOrganization:{"adminEmail":"an@acme.example","keepAccountIds":["${accountId}"],"organizationId":"${organizationId}"}`,
                `DisconnectOrganizationDirectory:{"directoryId":"3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01","organizationId":"${organizationId}"}`,
                `RemoveOrganization:{"organizationId":"${organizationId}"}`,
                'StopOrganizationDomain:{"domain":"acme.example","remove":true}',
                `MoveOrganizationDomain:{"domain":"acme.example","organizationId":"${organizationId}"}`,
                `ClearManagedIdentity:{"accountId":"${accountId}"}`,
            ]);
            // Only creation and recovery take a key, as the contract declares: the caller's as given,
            // or one of the client's own. The read and the other changes send none.
            expect(keys[0]).toBe('create-acme-0000000001');
            expect(keys[4]).toMatch(/^[a-zA-Z0-9_.-]{16,128}$/);
            expect(keys.filter((_, index) => index !== 0 && index !== 4)).toEqual(Array(8).fill(null));
        });

        it('evaluateAuthorization serializes plain JSON context (including getValue and quoted keys) and preserves Object.prototype attribute names', async () => {
            let observedBody: unknown;
            const wireEntities = [
                {
                    uid: { type: 'CAS::User', id: USER_ID },
                    parents: [{ type: 'CAS::Role', id: 'role-reader' }],
                    attributes: {
                        department: { kind: 'string', value: 'ops' },
                        isAdmin: { kind: 'boolean', value: false },
                        level: { kind: 'long', value: 3 },
                        manager: { kind: 'entity', value: { type: 'CAS::User', id: 'mgr-1' } },
                        scopes: {
                            kind: 'set',
                            elements: [{ kind: 'string', value: 'read' }],
                        },
                        meta: {
                            kind: 'record',
                            fields: { region: { kind: 'string', value: 'ric1' } },
                        },
                        clientIp: { kind: 'extension', function: 'ip', value: '192.0.2.1' },
                        toString: { kind: 'string', value: 'custom-attr' },
                    },
                    tags: {
                        env: { kind: 'string', value: 'prod' },
                        toString: { kind: 'string', value: 'custom-tag' },
                    },
                },
            ];
            server.use(
                http.post(`${BASE_URL}/support-api/EvaluateAuthorization`, async ({ request }) => {
                    observedBody = await request.json();
                    return HttpResponse.json({
                        allowed: true,
                        reasonCode: 'allowed',
                        authorizationGeneration: 'generation-1',
                        cedarEntities: wireEntities,
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const req: EvaluateAuthorizationRequest = {
                principal: 'onenexus:user/user-1',
                action: 'onenexus:action/Read',
                resource: 'onenexus:resource/document-1',
                context: {
                    source: 'sdk-test',
                    getValue: 'monthly',
                    'quote"key': 'ok',
                    nested: { flag: true, count: 2, getValue: 'inner' },
                },
            };
            const result = await support.evaluateAuthorization(req);

            expect(result.allowed).toBe(true);
            expect(observedBody).toEqual({
                principal: 'onenexus:user/user-1',
                action: 'onenexus:action/Read',
                resource: 'onenexus:resource/document-1',
                context: {
                    source: 'sdk-test',
                    getValue: 'monthly',
                    'quote"key': 'ok',
                    nested: { flag: true, count: 2, getValue: 'inner' },
                },
            });

            const entity = result.cedarEntities[0];
            const toStringKey = 'toString';
            expect(entity).toEqual(wireEntities[0]);
            expect(entity?.attributes['department']).toEqual({ kind: 'string', value: 'ops' });
            expect(Object.getOwnPropertyDescriptor(entity?.attributes, toStringKey)?.value).toEqual({
                kind: 'string',
                value: 'custom-attr',
            });
            expect(entity?.tags['env']).toEqual({ kind: 'string', value: 'prod' });
            expect(Object.getOwnPropertyDescriptor(entity?.tags, toStringKey)?.value).toEqual({
                kind: 'string',
                value: 'custom-tag',
            });

            const dept: CedarDiagnosticValue | undefined = entity?.attributes['department'];
            expect(dept?.kind === 'string' ? dept.value : undefined).toBe('ops');
            expectTypeOf<CedarDiagnosticEntity['attributes']>().toEqualTypeOf<
                Record<string, CedarDiagnosticValue>
            >();
            expectTypeOf<CedarDiagnosticEntity['tags']>().toEqualTypeOf<
                Record<string, CedarDiagnosticValue>
            >();
        });

        it('binds the retained Ceph S3 operations and preserves explicit JSON nulls on nested objects', async () => {
            const observedBodies = new Map<string, unknown>();

            server.use(
                http.post(`${BASE_URL}/support-api/GetS3DefaultAccount`, async ({ request }) => {
                    observedBodies.set('get', await request.json());
                    return HttpResponse.json({
                        name: 'tenant-root',
                        rootUserId: 'root-user-1',
                        account: null,
                    });
                }),
                http.post(
                    `${BASE_URL}/support-api/ProvisionS3DefaultAccount`,
                    async ({ request }) => {
                        observedBodies.set('provision', await request.json());
                        return HttpResponse.json({
                            account: { id: 'account-1', name: 'tenant-root' },
                            rootUser: null,
                        });
                    },
                ),
                http.post(`${BASE_URL}/support-api/ListS3Accounts`, async ({ request }) => {
                    observedBodies.set('list', await request.json());
                    return HttpResponse.json({
                        items: [{ id: 'account-1', name: 'tenant-root' }],
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const account = await support.getS3DefaultAccount();
            const provisioned = await support.provisionS3DefaultAccount();
            const listed = await support.listS3Accounts();

            expect(account.rootUserId).toBe('root-user-1');
            expect(account.account).toBeNull();
            expect(provisioned.account.id).toBe('account-1');
            expect(provisioned.rootUser).toBeNull();
            expect(listed.items).toEqual([{ id: 'account-1', name: 'tenant-root' }]);
            expect(observedBodies).toEqual(
                new Map([
                    ['get', {}],
                    ['provision', {}],
                    ['list', {}],
                ]),
            );
        });
    });

    describe('error mapping', () => {
        it('translates a 409 with already_exists into AlreadyExistsError', async () => {
            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, () =>
                    HttpResponse.json(
                        {
                            type: 'https://onenexus.cloud/errors/already-exists',
                            title: 'Tenant already exists',
                            status: 409,
                            detail: "Tenant 'tn_acme' already exists.",
                            instance: '/support-api/CreateTenant',
                            code: 'already_exists',
                            requestId: 'trace-conflict',
                        },
                        { status: 409, headers: { 'content-type': 'application/problem+json' } },
                    ),
                ),
            );

            const support = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 0 }),
            });

            const promise = support.createTenant({
                displayName: 'Acme',
                rootEmail: 'admin@acme.test',
                rootDisplayName: 'Acme Admin',
            });

            await expect(promise).rejects.toBeInstanceOf(AlreadyExistsError);
            await promise.catch((error: unknown) => {
                const e = error as AlreadyExistsError;
                expect(e.code).toBe('already_exists');
                expect(e.requestId).toBe('trace-conflict');
                expect(e.detail).toBe("Tenant 'tn_acme' already exists.");
            });
        });

        it('translates a 400 with field errors into InvalidArgumentError with fieldErrors populated', async () => {
            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, () =>
                    HttpResponse.json(
                        {
                            code: 'invalid_argument',
                            status: 400,
                            detail: 'See errors for per-field details.',
                            errors: { rootEmail: ['Required.'], displayName: ['Required.'] },
                        },
                        { status: 400, headers: { 'content-type': 'application/problem+json' } },
                    ),
                ),
            );

            const support = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds(),
                sdk: new OneNexusSdk({ maxRetries: 0 }),
            });

            const promise = support.createTenant({
                displayName: '',
                rootEmail: '',
                rootDisplayName: '',
            });

            await expect(promise).rejects.toBeInstanceOf(InvalidArgumentError);
            await promise.catch((error: unknown) => {
                const e = error as InvalidArgumentError;
                expect(e.fieldErrors).toEqual({
                    rootEmail: ['Required.'],
                    displayName: ['Required.'],
                });
            });
        });
    });

    describe('401 retry with server-clock update', () => {
        it('end-to-end through CasSupportClient: first 401 records server time; retry resolves fresh token and succeeds', async () => {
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

            const idempotencyKey = '0193fabc-1234-7def-abcd-1234567890ab';
            const randomUUID = vi
                .spyOn(globalThis.crypto, 'randomUUID')
                .mockReturnValue(idempotencyKey);
            const observedAuth: string[] = [];
            const observedIdempotencyKeys: string[] = [];
            let serverCallCount = 0;

            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, ({ request }) => {
                    observedAuth.push(request.headers.get('authorization') ?? '');
                    observedIdempotencyKeys.push(
                        request.headers.get('x-nx1-idempotency-key') ?? '',
                    );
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
                    return HttpResponse.json({
                        tenantId: TENANT_ID,
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials });
            const result = await support.createTenant({
                displayName: 'Acme',
                rootEmail: 'admin@acme.test',
                rootDisplayName: 'Acme Admin',
            });

            expect(result.tenantId).toBe(TENANT_ID);
            expect(observedAuth).toEqual(['Bearer at-stale', 'Bearer at-fresh']);
            expect(observedIdempotencyKeys).toEqual([idempotencyKey, idempotencyKey]);
            expect(randomUUID).toHaveBeenCalledTimes(1);
            expect(resolve).toHaveBeenCalledTimes(2);
        });
    });

    describe('cancellation', () => {
        it('aborts an in-flight request when the caller-supplied signal fires', async () => {
            let serverResolved = false;
            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, async () => {
                    await new Promise((r) => setTimeout(r, 250));
                    serverResolved = true;
                    return HttpResponse.json({
                        tenantId: TENANT_ID,
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const controller = new AbortController();
            setTimeout(() => controller.abort(), 10);

            await expect(
                support.createTenant(
                    {
                        displayName: 'Acme',
                        rootEmail: 'admin@acme.test',
                        rootDisplayName: 'Acme Admin',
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
                http.post(`${BASE_URL}/support-api/CreateTenant`, ({ request }) => {
                    observed.push(request.headers.get('authorization') ?? '');
                    return HttpResponse.json({
                        tenantId: TENANT_ID,
                    });
                }),
            );

            const supportA = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds('userA'),
            });
            const supportB = new CasSupportClient({
                baseUrl: BASE_URL,
                credentials: staticCreds('userB'),
            });

            // Issue concurrently to ensure no module-level state can leak
            // between them under race conditions.
            await Promise.all([
                supportA.createTenant({
                    displayName: 'A',
                    rootEmail: 'admin-a@acme.test',
                    rootDisplayName: 'Admin A',
                }),
                supportB.createTenant({
                    displayName: 'B',
                    rootEmail: 'admin-b@acme.test',
                    rootDisplayName: 'Admin B',
                }),
            ]);

            expect(observed).toHaveLength(2);
            expect(new Set(observed)).toEqual(new Set(['Bearer at-userA', 'Bearer at-userB']));
        });
    });

    describe('method binding ergonomics', () => {
        it('methods are auto-bound — destructuring keeps `this`', async () => {
            server.use(
                http.post(`${BASE_URL}/support-api/CreateTenant`, () =>
                    HttpResponse.json({
                        tenantId: TENANT_ID,
                    }),
                ),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const { createTenant } = support;

            const result = await createTenant({
                displayName: 'X',
                rootEmail: 'admin@x.test',
                rootDisplayName: 'Admin X',
            });
            expect(result.tenantId).toBe(TENANT_ID);
        });
    });

    describe('strict public models and enum companions', () => {
        it('exports strict non-nullable required fields and enum value maps', () => {
            expect(TenantStatus.Active).toBe('Active');
            expect(TenantStatusObject.Suspended).toBe('Suspended');
            const status: TenantStatus = TenantStatus.Suspended;
            expect(status).toBe('Suspended');
            expectTypeOf<CreateTenantRequest['displayName']>().toEqualTypeOf<string>();
            expectTypeOf<CreateTenantRequest['rootEmail']>().toEqualTypeOf<string>();
        });
    });

    describe('ServiceCatalog fallback, caller idempotencyKey, and listAllTenants paging', () => {
        it('resolves endpoint from cas catalog fallback and sends caller idempotencyKey', async () => {
            const observedKeys: (string | null)[] = [];
            server.use(
                http.post(`${BASE_URL}/support-api/ProvisionS3DefaultAccount`, ({ request }) => {
                    observedKeys.push(request.headers.get('x-nx1-idempotency-key'));
                    return HttpResponse.json({
                        accountId: 'RGW00000000000000001',
                        rootUserId: 'root-user',
                        created: true,
                    });
                }),
            );

            const sdk = new OneNexusSdk({
                endpoints: ServiceCatalog.create().with('cas', BASE_URL),
            });
            const support = new CasSupportClient({ sdk, credentials: staticCreds() });
            const key = 'support-provision-key-001';
            await support.provisionS3DefaultAccount({ idempotencyKey: key });
            expect(observedKeys).toEqual([key]);
        });

        it('listAllTenants iterates multiple pages', async () => {
            server.use(
                http.post(`${BASE_URL}/support-api/ListTenants`, async ({ request }) => {
                    const body = (await request.json()) as { after?: string | null };
                    if (!body.after) {
                        return HttpResponse.json({
                            items: [{ tenantId: '0193fabc-1234-7def-abcd-123456789001', displayName: 'T1', status: 'Active' }],
                            after: 'next-1',
                            before: null,
                        });
                    }
                    return HttpResponse.json({
                        items: [{ tenantId: '0193fabc-1234-7def-abcd-123456789002', displayName: 'T2', status: 'Active' }],
                        after: null,
                        before: 'next-1',
                    });
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const ids: string[] = [];
            for await (const tenant of support.listAllTenants({ limit: 1 })) {
                ids.push(tenant.tenantId);
            }
            expect(ids).toEqual(['0193fabc-1234-7def-abcd-123456789001', '0193fabc-1234-7def-abcd-123456789002']);
        });

        it('listAllOrganizations iterates multiple pages', async () => {
            const organization = (organizationId: string, name: string) => ({
                organizationId,
                name,
                createdAt: '2026-12-04T09:00:00Z',
                tenantCount: 0,
                roles: [],
            });
            const cursors: (string | null | undefined)[] = [];
            server.use(
                http.post(`${BASE_URL}/support-api/ListOrganizations`, async ({ request }) => {
                    const body = (await request.json()) as { after?: string | null };
                    cursors.push(body.after);
                    return HttpResponse.json(
                        body.after
                            ? { organizations: [organization('0193fabc-1234-7def-abcd-123456789012', 'O2')], after: null }
                            : {
                                  organizations: [organization('0193fabc-1234-7def-abcd-123456789011', 'O1')],
                                  after: '0193fabc-1234-7def-abcd-123456789011',
                              },
                    );
                }),
            );

            const support = new CasSupportClient({ baseUrl: BASE_URL, credentials: staticCreds() });
            const names: string[] = [];
            for await (const organization of support.listAllOrganizations({ limit: 1 })) {
                names.push(organization.name);
            }
            expect(names).toEqual(['O1', 'O2']);
            expect(cursors).toEqual([null, '0193fabc-1234-7def-abcd-123456789011']);
        });
    });
});
