import {
    CAS_SERVICE_NAME,
    ClientBase,
    DEFAULT_CAS_ENDPOINT,
    paginateByCursor,
    type PlatformMutationOptions,
    type PlatformRequestOptions,
    type ServiceClientOptions,
} from '@onenexus-team/sdk-core';

import {
    type EvaluateAuthorizationRequest,
    type EvaluateAuthorizationResponse,
    mapEvaluateAuthorizationResponse,
    toWireEvaluateAuthorizationRequest,
} from './cedar-models.js';
import {
    createCasSupportGeneratedClient,
    type CasSupportGeneratedClient,
} from './generated/casSupportGeneratedClient.js';
import type {
    AddTenantUserRequest,
    CreateTenantRequest,
    CreateTenantResponse,
    CreateUserResponse,
    DeleteAccountRequest,
    DescribeAccountRequest,
    DescribeAccountResponse,
    DescribeTenantRequest,
    DescribeTenantResponse,
    EmptyS3Request,
    EvaluateAuthorizationResponse as GeneratedEvaluateAuthorizationResponse,
    ListS3AccountsResponse,
    ListTenantsRequest,
    ListTenantsResponse,
    ListTenantUsersRequest,
    ListTenantUsersResponse,
    PlatformUserSummary,
    ProvisionS3DefaultAccountResponse,
    RemoveTenantUserRequest,
    ResendInvitationRequest,
    ResendInvitationResponse,
    ResetTenantSignInPolicyRequest,
    S3DefaultAccountResponse,
    SearchUsersRequest,
    SearchUsersResponse,
    SuspendTenantRequest,
    SuspendTenantResponse,
    SuspendTenantUserRequest,
    SuspendTenantUserResponse,
    UnsuspendTenantRequest,
    UnsuspendTenantResponse,
    UnsuspendTenantUserRequest,
    TenantSummary,
    TenantUserSummary,
    UnsuspendTenantUserResponse,
} from './generated/public-models.js';

/**
 * Shared empty request body for the parameterless S3 administration RPCs.
 * The endpoints still post a JSON object; this is the canonical `{}` payload.
 */
const EMPTY_S3_REQUEST: EmptyS3Request = {};

/**
 * Construction-time configuration for {@link CasSupportClient}.
 *
 * `baseUrl` is the CAS service host (e.g. `https://auth.acme.com`); the client
 * appends `/support-api/...` paths against it at request time. `credentials`
 * provides `Authorization` headers for every request. `issuer` for the
 * underlying credential is configured separately, on the credential itself.
 *
 * Retry settings (`retry.limit`, `retry.backoffLimitMs`), credential refresh
 * leeway (`refreshLeewayMs`), and optional custom `fetch` / Kiota `middlewares`
 * are inherited from {@link ClientBaseConfig}.
 */
export type CasSupportClientConfig = ServiceClientOptions;

/**
 * Per-call options accepted by every {@link CasSupportClient} method.
 *
 * Today the only field is `signal` for cancellation; the type is named and
 * exported so future per-call overrides (custom headers, request-id, etc.)
 * can be added without changing every method signature.
 */
export type CasSupportRequestOptions = PlatformRequestOptions;

/** Per-call options accepted by mutating {@link CasSupportClient} methods. */
export type CasSupportMutationOptions = PlatformMutationOptions;

/**
 * Typed client for the Central Auth Service Support API `/support-api/*` RPC
 * surface.
 *
 * This is the support-team operations surface — distinct from the regular CAS
 * client (`@onenexus-team/cas-client`, `/api/*`). It is generated from a separate
 * OpenAPI spec (`specs/cas-support/openapi.json`) and shares the same
 * transport, credential, and error primitives from `@onenexus-team/sdk-core`.
 *
 * Each method is a thin binding around a Kiota-generated request builder: the
 * client inherits {@link ClientBase}'s Kiota `FetchRequestAdapter`,
 * credentials, retry/clock-skew middleware, and client context. Construction is
 * cheap; instantiate one per CAS deployment (typically once per process), or
 * per logical caller when an application needs to talk to CAS under multiple
 * identities.
 *
 * Method names follow the OpenAPI operation IDs. These wrappers keep the public
 * surface flat while hiding internal Kiota transport options from consumers.
 *
 * @example
 * ```ts
 * import { CasSupportClient } from '@onenexus-team/cas-support-client';
 * import { TokenGrantCredentials } from '@onenexus-team/sdk-core';
 *
 * const support = new CasSupportClient({
 *     baseUrl: 'https://auth.acme.com',
 *     credentials: new TokenGrantCredentials({
 *         token: {
 *             accessToken: '...',
 *             tokenType: 'Bearer',
 *             expiresAt: new Date(Date.now() + 60 * 60 * 1000),
 *         },
 *     }),
 * });
 *
 * const tenant = await support.createTenant({
 *     displayName: 'Acme Inc',
 *     rootEmail: 'admin@acme.com',
 *     rootDisplayName: 'Acme Admin',
 * });
 * ```
 */
export class CasSupportClient extends ClientBase {
    /** Service catalog key used to resolve the CAS support endpoint when `baseUrl` is omitted. */
    static readonly serviceName = 'cas-support';
    /** Default CAS support endpoint used when no override or catalog entry is configured. */
    static readonly defaultEndpoint = DEFAULT_CAS_ENDPOINT;

    private readonly api: CasSupportGeneratedClient;

    constructor(config: CasSupportClientConfig) {
        super(config, {
            name: CasSupportClient.serviceName,
            fallbackName: CAS_SERVICE_NAME,
            defaultEndpoint: CasSupportClient.defaultEndpoint,
        });
        this.api = createCasSupportGeneratedClient(this.adapter);
    }

    // -- Tenant management ---------------------------------------------------

    /**
     * Create a new tenant.
     *
     * @see POST /support-api/CreateTenant
     */
    createTenant = (
        req: CreateTenantRequest,
        options?: CasSupportMutationOptions,
    ): Promise<CreateTenantResponse> =>
        this.required<CreateTenantResponse>(
            this.api.supportApi.createTenant.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Look up a tenant by Guid PK.
     *
     * @see POST /support-api/DescribeTenant
     */
    describeTenant = (
        req: DescribeTenantRequest,
        options?: CasSupportRequestOptions,
    ): Promise<DescribeTenantResponse> =>
        this.required<DescribeTenantResponse>(
            this.api.supportApi.describeTenant.post(req, this.requestConfig(options)),
        );

    /**
     * Page across all tenants known to CAS. Platform-admin / support surface — there is no tenant
     * scoping, this returns rows for every tenant the caller is authorized to see.
     *
     * Ordering + pagination. Bidirectional cursor pagination on the Tenant.Id UUID v7 PK. Forward
     * (after) and backward (before) directions both resolve to an index range scan on the PK b-tree
     * with no OFFSET cost. Items are always returned in tenantId ascending order regardless of
     * direction — backward pages are reversed server-side. Because the PK is UUID v7 (time-ordered),
     * this is also a chronological listing for free. Authorization. The class-level PlatformSupport
     * policy requires an active administrator of the reserved OneNexus platform tenant. CAS resolves
     * this from the current authorization store, so a token does not retain access after an
     * administrator role is removed.
     *
     * @see POST /support-api/ListTenants
     */
    listTenants = (
        req: ListTenantsRequest,
        options?: CasSupportRequestOptions,
    ): Promise<ListTenantsResponse> =>
        this.required<ListTenantsResponse>(
            this.api.supportApi.listTenants.post(req, this.requestConfig(options)),
        );

    /**
     * Page across the users belonging to a specific tenant. Platform-admin / support surface — the
     * target tenant is identified by Guid in the request body, not inferred from the caller's
     * principal.
     *
     * An optional query filters by name, email, or a complete user id. Start from the first page
     * whenever the query changes. Each item includes the user's lifecycle status.
     *
     * Ordering + pagination. Same shape as Task&lt;IActionResult&gt;
     * TenantController.ListTenants(ListTenantsRequest request, CancellationToken cancellationToken)
     * but on the Users table, filtered to a single tenant. The WHERE TenantId = ? AND Id &gt; ?
     * predicate rides the leading column of the composite IX_Users_TenantId_NormalizedEmail index for
     * the tenant filter and the PK for the cursor bound. Tenant status is NOT a precondition. Listing
     * the users of a suspended or soft-deleted tenant is a legitimate operator use case (audit,
     * cleanup, recovery). Only a missing tenant returns 404; a tenant that exists but is non-active
     * still serves its user list. Authorization. The class-level PlatformSupport policy requires an
     * active administrator of the reserved OneNexus platform tenant. CAS resolves this from the
     * current authorization store, so a token does not retain access after an administrator role is
     * removed.
     *
     * @see POST /support-api/ListTenantUsers
     */
    listTenantUsers = (
        req: ListTenantUsersRequest,
        options?: CasSupportRequestOptions,
    ): Promise<ListTenantUsersResponse> =>
        this.required<ListTenantUsersResponse>(
            this.api.supportApi.listTenantUsers.post(req, this.requestConfig(options)),
        );

    /**
     * Searches users across all tenants by name, email, or a complete user id.
     *
     * Results include suspended tenants and users in every lifecycle state, including deleted
     * users. Each result identifies its tenant. Send one returned cursor at a time and start from
     * the first page whenever the query changes.
     *
     * @see POST /support-api/SearchUsers
     */
    searchUsers = (
        req: SearchUsersRequest,
        options?: CasSupportRequestOptions,
    ): Promise<SearchUsersResponse> =>
        this.required<SearchUsersResponse>(
            this.api.supportApi.searchUsers.post(req, this.requestConfig(options)),
        );

    /**
     * Add a roleless user to an existing active tenant. Role grants are separate authorization-
     * administration operations.
     *
     * Authorization. The caller must be an active human TenantAdmin of the reserved platform tenant.
     * This is the implemented operator gate until a distinct platform_admin authorization contract
     * exists. Differs from TenantUserController.CreateUser in that the target tenant comes from the
     * request body, not the caller's principal. The downstream invitation logic is identical and runs
     * through IInvitationService.
     *
     * @see POST /support-api/AddTenantUser
     */
    addTenantUser = (
        req: AddTenantUserRequest,
        options?: CasSupportMutationOptions,
    ): Promise<CreateUserResponse> =>
        this.required<CreateUserResponse>(
            this.api.supportApi.addTenantUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Re-sends the invitation email for an existing pending user.
     *
     * @see POST /support-api/ResendInvitation
     */
    resendInvitation = (
        req: ResendInvitationRequest,
        options?: CasSupportMutationOptions,
    ): Promise<ResendInvitationResponse> =>
        this.required<ResendInvitationResponse>(
            this.api.supportApi.resendInvitation.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Suspends a tenant, preventing normal sign-in and onboarding traffic.
     *
     * @see POST /support-api/SuspendTenant
     */
    suspendTenant = (
        req: SuspendTenantRequest,
        options?: CasSupportMutationOptions,
    ): Promise<SuspendTenantResponse> =>
        this.required<SuspendTenantResponse>(
            this.api.supportApi.suspendTenant.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Re-activates a suspended tenant.
     *
     * @see POST /support-api/UnsuspendTenant
     */
    unsuspendTenant = (
        req: UnsuspendTenantRequest,
        options?: CasSupportMutationOptions,
    ): Promise<UnsuspendTenantResponse> =>
        this.required<UnsuspendTenantResponse>(
            this.api.supportApi.unsuspendTenant.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Sets a tenant's sign-in rule back to "any method" and disconnects its directory, for a
     * tenant whose owners can no longer sign in through it.
     *
     * Every directory identity pinned or waiting on the tenant's users is cleared, and its owners'
     * open changes end. Every owner is emailed. This lowers the tenant's protection, so confirm the
     * request through a second channel first. A repeat succeeds and emails the owners again; an
     * unknown tenant is a 404 (`NotFoundError`). Automatic retries reuse the same idempotency key.
     *
     * @see POST /support-api/ResetTenantSignInPolicy
     */
    resetTenantSignInPolicy = (
        req: ResetTenantSignInPolicyRequest,
        options?: CasSupportMutationOptions,
    ): Promise<void> =>
        this.api.supportApi.resetTenantSignInPolicy.post(
            req,
            this.mutationConfig(options),
        );

    /**
     * Suspends an active user while retaining their role assignments.
     *
     * Sign-in, token issuance and refresh, and authorization are denied. Existing sessions end at
     * their next security-stamp validation; regional authorization follows replication. Pending
     * and invited users, and the caller themselves, cannot be suspended. Automatic retries reuse
     * the same idempotency key.
     *
     * @see POST /support-api/SuspendTenantUser
     */
    suspendTenantUser = (
        req: SuspendTenantUserRequest,
        options?: CasSupportMutationOptions,
    ): Promise<SuspendTenantUserResponse> =>
        this.required<SuspendTenantUserResponse>(
            this.api.supportApi.suspendTenantUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Re-activates a suspended user with their previous role assignments.
     *
     * A user in a suspended tenant still cannot sign in until the tenant is unsuspended too.
     * Automatic retries reuse the same idempotency key.
     *
     * @see POST /support-api/UnsuspendTenantUser
     */
    unsuspendTenantUser = (
        req: UnsuspendTenantUserRequest,
        options?: CasSupportMutationOptions,
    ): Promise<UnsuspendTenantUserResponse> =>
        this.required<UnsuspendTenantUserResponse>(
            this.api.supportApi.unsuspendTenantUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Removes a user of any tenant for good, owners included.
     *
     * The user becomes `Deleted` and loses its role assignments, and a pending invitation is
     * revoked. Nothing undoes it: the person is invited again as a new user. The tenant's last
     * active owner and the caller's own user are refused (409); to cut off an owner who must lose
     * access now, suspend instead, which can be undone. Removing an owner emails every owner, and
     * the removed one, naming OneNexus support. Repeating the call on a removed user succeeds
     * without change. Automatic retries reuse the same idempotency key.
     *
     * @see POST /support-api/RemoveTenantUser
     */
    removeTenantUser = (
        req: RemoveTenantUserRequest,
        options?: CasSupportMutationOptions,
    ): Promise<void> =>
        this.api.supportApi.removeTenantUser.post(
            req,
            this.mutationConfig(options),
        );

    // -- Accounts ------------------------------------------------------------

    /**
     * Finds the account that has an address: its id, the person's name, and how many of its users
     * are still invited, active or suspended. The first step of deleting a person's account; a
     * missing account is a 404 (`NotFoundError`).
     *
     * @see POST /support-api/DescribeAccount
     */
    describeAccount = (
        req: DescribeAccountRequest,
        options?: CasSupportRequestOptions,
    ): Promise<DescribeAccountResponse> =>
        this.required<DescribeAccountResponse>(
            this.api.supportApi.describeAccount.post(req, this.requestConfig(options)),
        );

    /**
     * Deletes a person's account by the id {@link describeAccount} returned, once none of its users
     * is live; while one is, CAS refuses with 409 (`FailedPreconditionError`). Its deleted users keep
     * their ids, without the person's name. An id, unlike an address, never names a newer account, so
     * a repeat answers 404 (`NotFoundError`). Automatic retries reuse the same idempotency key.
     *
     * @see POST /support-api/DeleteAccount
     */
    deleteAccount = (req: DeleteAccountRequest, options?: CasSupportMutationOptions): Promise<void> =>
        this.api.supportApi.deleteAccount.post(
            req,
            this.mutationConfig(options),
        );

    // -- Authorization diagnostics -----------------------------------------

    /**
     * Evaluates one principal/action/resource tuple exactly as the owning service's PEP would, without
     * performing the operation itself.
     *
     * @see POST /support-api/EvaluateAuthorization
     */
    evaluateAuthorization = async (
        req: EvaluateAuthorizationRequest,
        options?: CasSupportRequestOptions,
    ): Promise<EvaluateAuthorizationResponse> =>
        mapEvaluateAuthorizationResponse(
            await this.required<GeneratedEvaluateAuthorizationResponse>(
                this.api.supportApi.evaluateAuthorization.post(
                    toWireEvaluateAuthorizationRequest(req),
                    this.requestConfig(options),
                ),
            ),
        );

    // -- Ceph S3 administration ---------------------------------------------

    /**
     * Describe the first-party default S3 account and whether it has been provisioned yet.
     *
     * @see POST /support-api/GetS3DefaultAccount
     */
    getS3DefaultAccount = (options?: CasSupportRequestOptions): Promise<S3DefaultAccountResponse> =>
        this.required<S3DefaultAccountResponse>(
            this.api.supportApi.getS3DefaultAccount.post(
                EMPTY_S3_REQUEST,
                this.requestConfig(options),
            ),
        );

    /**
     * Provision the first-party default S3 account and its account-root user. Idempotent on the
     * account: if it already exists the existing account is returned and the root user is not
     * (re)created.
     *
     * @see POST /support-api/ProvisionS3DefaultAccount
     */
    provisionS3DefaultAccount = (
        options?: CasSupportMutationOptions,
    ): Promise<ProvisionS3DefaultAccountResponse> =>
        this.required<ProvisionS3DefaultAccountResponse>(
            this.api.supportApi.provisionS3DefaultAccount.post(
                EMPTY_S3_REQUEST,
                this.mutationConfig(options),
            ),
        );

    /**
     * List every RGW account known to the cluster.
     *
     * @see POST /support-api/ListS3Accounts
     */
    listS3Accounts = (options?: CasSupportRequestOptions): Promise<ListS3AccountsResponse> =>
        this.required<ListS3AccountsResponse>(
            this.api.supportApi.listS3Accounts.post(EMPTY_S3_REQUEST, this.requestConfig(options)),
        );

    // -- Auto-paging iterators ------------------------------------------------

    /** Iterate every tenant matching `req` across all pages. */
    listAllTenants = (
        req: ListTenantsRequest = {},
        options?: CasSupportRequestOptions,
    ): AsyncIterableIterator<TenantSummary> =>
        paginateByCursor({
            request: req,
            setCursor: (copy, cursor) => {
                copy.after = cursor ?? null;
                copy.before = null;
            },
            readPage: (pageReq) => this.listTenants(pageReq, options),
            items: (page) => page.items,
            nextCursor: (page) => page.after,
        });

    /** Iterate every user in a tenant across all pages. */
    listAllTenantUsers = (
        req: ListTenantUsersRequest,
        options?: CasSupportRequestOptions,
    ): AsyncIterableIterator<TenantUserSummary> =>
        paginateByCursor({
            request: req,
            setCursor: (copy, cursor) => {
                copy.after = cursor ?? null;
                copy.before = null;
            },
            readPage: (pageReq) => this.listTenantUsers(pageReq, options),
            items: (page) => page.items,
            nextCursor: (page) => page.after,
        });

    /** Iterate every user matching a search query across all pages. */
    searchAllUsers = (
        req: SearchUsersRequest,
        options?: CasSupportRequestOptions,
    ): AsyncIterableIterator<PlatformUserSummary> =>
        paginateByCursor({
            request: req,
            setCursor: (copy, cursor) => {
                copy.after = cursor ?? null;
                copy.before = null;
            },
            readPage: (pageReq) => this.searchUsers(pageReq, options),
            items: (page) => page.items,
            nextCursor: (page) => page.after,
        });
}
