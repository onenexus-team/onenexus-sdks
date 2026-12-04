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
    AddOrganizationAdminRequest,
    AddTenantUserRequest,
    ClearManagedIdentityRequest,
    ClearOrganizationPinRequest,
    CreateOrganizationRequest,
    CreateOrganizationResponse,
    CreateTenantRequest,
    CreateTenantResponse,
    CreateUserResponse,
    DeleteAccountRequest,
    DescribeAccountRequest,
    DescribeAccountResponse,
    DescribeTenantRequest,
    DescribeTenantResponse,
    DisconnectOrganizationDirectoryRequest,
    EmptyS3Request,
    EvaluateAuthorizationResponse as GeneratedEvaluateAuthorizationResponse,
    ListOrganizationsRequest,
    ListOrganizationsResponse,
    ListS3AccountsResponse,
    ListTenantsRequest,
    ListTenantsResponse,
    ListTenantUsersRequest,
    ListTenantUsersResponse,
    MoveOrganizationDomainRequest,
    PlatformUserSummary,
    ProvisionS3DefaultAccountResponse,
    RecoverOrganizationRequest,
    RemoveOrganizationRequest,
    RemoveTenantUserRequest,
    ResendInvitationRequest,
    ResendInvitationResponse,
    ResetTenantSignInPolicyRequest,
    S3DefaultAccountResponse,
    SearchUsersRequest,
    SearchUsersResponse,
    StopOrganizationDomainRequest,
    SupportOrganization,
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
     * Takes a tenant out of its organization, back to "any method", for a tenant under an
     * organization no owner can pass.
     *
     * Pass `membershipVersion` as {@link describeTenant} showed it: a tenant that moved since is
     * refused (409, `FailedPreconditionError`), so a repeat never undoes a later move. Every
     * directory identity pinned or waiting on the tenant's users is cleared, and its owners' open
     * changes end. It touches no domain; when a managed domain's directory is down, pair it with
     * {@link stopOrganizationDomain}. Every owner and every admin of the organization is emailed.
     * This lowers the tenant's protection, so confirm the request through a second channel first.
     * An unknown tenant is a 404 (`NotFoundError`). Automatic retries reuse the same idempotency
     * key.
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

    // -- Organizations -------------------------------------------------------

    /**
     * Creates an organization on a company's request and invites its first admin by address.
     *
     * The organization decides nothing about anyone's account until it proves a domain, and holds
     * no tenant until an owner moves one under it. Pass your own `idempotencyKey` when you repeat
     * the call yourself: the same key returns the same organization and invites nobody again, and
     * the key with another request is refused (409, `AlreadyExistsError`).
     *
     * @see POST /support-api/CreateOrganization
     */
    createOrganization = (
        req: CreateOrganizationRequest,
        options?: CasSupportMutationOptions,
    ): Promise<CreateOrganizationResponse> =>
        this.required<CreateOrganizationResponse>(
            this.api.supportApi.createOrganization.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Finds organizations, with their admins, domain managers and tenant counts.
     *
     * `query` is a complete organization id, an address (the organizations its account has a
     * role in), or the start of a name; omit it to page through all. Addresses are personal data:
     * CAS records each look. Send one returned cursor at a time.
     *
     * @see POST /support-api/ListOrganizations
     */
    listOrganizations = (
        req: ListOrganizationsRequest = {},
        options?: CasSupportRequestOptions,
    ): Promise<ListOrganizationsResponse> =>
        this.required<ListOrganizationsResponse>(
            this.api.supportApi.listOrganizations.post(req, this.requestConfig(options)),
        );

    /**
     * Invites an admin the company names, when no admin can act. The address accepts by the
     * emailed link, like any other role, and every admin is emailed.
     *
     * An unknown organization is a 404 (`NotFoundError`); an address whose account has accepted
     * a role there already is a 409 (`AlreadyExistsError`), and an organization at its limit of
     * people with a role is a 409 (`FailedPreconditionError`).
     *
     * @see POST /support-api/AddOrganizationAdmin
     */
    addOrganizationAdmin = (
        req: AddOrganizationAdminRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.addOrganizationAdmin.post(
            req,
            this.requestConfig(options),
        );

    /**
     * Clears an admin's pinned directory identity, when that person's directory account was
     * replaced and no admin can. Pass the role's `version` as {@link listOrganizations} showed
     * it; a pin made since is kept, and the call is a 404 (`NotFoundError`).
     *
     * @see POST /support-api/ClearOrganizationPin
     */
    clearOrganizationPin = (
        req: ClearOrganizationPinRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.clearOrganizationPin.post(
            req,
            this.requestConfig(options),
        );

    /**
     * Recovers an organization that was taken over, or whose directory is lost, in one step.
     *
     * Every role goes but the accepted ones in `keepAccountIds`, the organization's open changes
     * end, and the admin the company names is invited. Pass your own `idempotencyKey` when you
     * repeat the call yourself: the same key changes nothing, even after the new admin accepted.
     * A 409 is either that key bound to another recovery (`AlreadyExistsError`), or a named admin
     * whose kept role is not an admin's, or kept roles that leave no place for the invitation
     * (`FailedPreconditionError`).
     *
     * @see POST /support-api/RecoverOrganization
     */
    recoverOrganization = (
        req: RecoverOrganizationRequest,
        options?: CasSupportMutationOptions,
    ): Promise<void> =>
        this.api.supportApi.recoverOrganization.post(
            req,
            this.mutationConfig(options),
        );

    /**
     * Disconnects an organization's directory, after recovery. Name the directory as
     * {@link listOrganizations} showed it. A tenant under the organization, a domain managed
     * through it, or another directory connected since, is a 409 (`FailedPreconditionError`).
     *
     * @see POST /support-api/DisconnectOrganizationDirectory
     */
    disconnectOrganizationDirectory = (
        req: DisconnectOrganizationDirectoryRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.disconnectOrganizationDirectory.post(
            req,
            this.requestConfig(options),
        );

    /**
     * Removes an organization that holds no domain and has no tenant under it; otherwise a 409
     * (`FailedPreconditionError`). Every role in it ends.
     *
     * @see POST /support-api/RemoveOrganization
     */
    removeOrganization = (
        req: RemoveOrganizationRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.removeOrganization.post(
            req,
            this.requestConfig(options),
        );

    /**
     * Stops managing one named domain, or removes it with `remove`, when no admin can act.
     *
     * Its accounts lose their recorded directory identities and sign in with any method they have
     * again; the organization's admins are emailed. A domain no organization holds is a 404
     * (`NotFoundError`).
     *
     * @see POST /support-api/StopOrganizationDomain
     */
    stopOrganizationDomain = (
        req: StopOrganizationDomainRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.stopOrganizationDomain.post(
            req,
            this.requestConfig(options),
        );

    /**
     * Moves a held domain that is not managed to the organization whose own value is now
     * published. CAS reads that value in DNS again. The admins of both organizations are emailed.
     *
     * An organization with no live request for the domain is a 404 (`NotFoundError`); a value not
     * published, a domain no other organization holds, or a managed domain is a 409
     * (`FailedPreconditionError`).
     *
     * @see POST /support-api/MoveOrganizationDomain
     */
    moveOrganizationDomain = (
        req: MoveOrganizationDomainRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.moveOrganizationDomain.post(
            req,
            this.requestConfig(options),
        );

    // -- Accounts ------------------------------------------------------------

    /**
     * Clears one account's wrongly recorded managed directory identity and signs the account out
     * everywhere.
     *
     * Only once whatever chose the identity is corrected, otherwise the next sign-in records it
     * again. An account with none recorded succeeds without change; an unknown account is a 404
     * (`NotFoundError`).
     *
     * @see POST /support-api/ClearManagedIdentity
     */
    clearManagedIdentity = (
        req: ClearManagedIdentityRequest,
        options?: CasSupportRequestOptions,
    ): Promise<void> =>
        this.api.supportApi.clearManagedIdentity.post(
            req,
            this.requestConfig(options),
        );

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

    /** Iterate every organization matching `req` across all pages. */
    listAllOrganizations = (
        req: ListOrganizationsRequest = {},
        options?: CasSupportRequestOptions,
    ): AsyncIterableIterator<SupportOrganization> =>
        paginateByCursor({
            request: req,
            setCursor: (copy, cursor) => {
                copy.after = cursor ?? null;
            },
            readPage: (pageReq) => this.listOrganizations(pageReq, options),
            items: (page) => page.organizations,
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
