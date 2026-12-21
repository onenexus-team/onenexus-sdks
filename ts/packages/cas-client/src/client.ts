import {
    CAS_SERVICE_NAME,
    ClientBase,
    DEFAULT_CAS_ENDPOINT,
    paginateByCursor,
    type PlatformMutationOptions,
    type PlatformRequestOptions,
    type ServiceClientOptions,
    TokenRouteOption,
} from '@onenexus-team/sdk-core';

import {
    createCasGeneratedClient,
    type CasGeneratedClient,
} from './generated/casGeneratedClient.js';
import type {
    AddServiceClientKeyRequest,
    AddServiceClientKeyResponse,
    AssignRoleRequest,
    AssignRoleResponse,
    AssumeS3RoleRequest,
    AssumeS3RoleResponse,
    AttachPolicyToRoleRequest,
    AttachPolicyToRoleResponse,
    AuthorizationPolicyAttachment,
    AuthorizationPolicySummary,
    AuthorizationRelationshipRemovedResponse,
    AuthorizationRoleAssignment,
    ChangeConfirmationResponse as GeneratedChangeConfirmationResponse,
    ConfirmChangeRequest as GeneratedConfirmChangeRequest,
    CreateAuthorizationRoleRequest,
    CreateAuthorizationRoleResponse,
    CreateServiceClientRequest,
    CreateServiceClientResponse,
    CreateUserRequest,
    CreateUserResponse,
    DeleteAuthorizationRoleRequest,
    DeleteAuthorizationRoleResponse,
    DeletePolicyRequest,
    DeletePolicyResponse,
    DetachPolicyFromRoleRequest,
    DirectoryLink,
    DirectoryLinkRequest,
    DisableServiceClientRequest,
    DisableServiceClientResponse,
    GetPolicyRequest,
    GetPolicyResponse as GeneratedGetPolicyResponse,
    LeaveOrganizationRequest,
    ListAuthorizationRolesRequest,
    ListAuthorizationRolesResponse,
    ListDirectoryLinksRequest,
    ListDirectoryLinksResponse,
    ListMyTenantsResponse,
    ListPoliciesRequest,
    ListPoliciesResponse,
    ListPolicyAttachmentsRequest,
    ListPolicyAttachmentsResponse,
    ListRoleAssignmentsRequest,
    ListRoleAssignmentsResponse,
    ListRolePoliciesRequest,
    ListS3RolesResponse,
    ListServiceClientsResponse,
    ListUsersRequest,
    ListUsersResponse,
    PublishPolicyRequest as GeneratedPublishPolicyRequest,
    PublishPolicyResponse,
    RemoveRoleAssignmentRequest,
    RemoveServiceClientKeyRequest,
    RemoveServiceClientKeyResponse,
    RemoveUserRequest,
    ResendUserInvitationRequest,
    SendChangeCodeRequest,
    SetTenantDeviceSignInRequest,
    SuspendUserRequest,
    SuspendUserResponse,
    TenantOwnerChangeRequest,
    TenantUserSummary,
    UnsuspendUserRequest,
    UnsuspendUserResponse,
    UpdateAuthorizationRoleDescriptionRequest,
    UpdateAuthorizationRoleDescriptionResponse,
    UpdatePolicyRequest as GeneratedUpdatePolicyRequest,
    UpdatePolicyResponse,
    UpdateProfileRequest,
    UpdateProfileResponse,
} from './generated/public-models.js';
import {
    type ChangeConfirmationResponse,
    type ConfirmChangeRequest,
    type GetPolicyResponse,
    mapChangeConfirmationResponse,
    mapGetPolicyResponse,
    type PublishPolicyRequest,
    toKiotaJsonElement,
    type UpdatePolicyRequest,
} from './json-models.js';
import { resolveAssumeS3RoleBaseUrl } from './routing.js';

const ASSUME_S3_ROLE_NON_RETRYABLE_STATUS_CODES = [401] as const;

interface CursorRequest {
    after?: string | null | undefined;
    before?: string | null | undefined;
}

interface CursorPage<TItem> {
    readonly items?: readonly TItem[] | null | undefined;
    readonly after?: string | null | undefined;
}

function paginateAfter<TRequest extends CursorRequest, TItem>(
    req: TRequest,
    readPage: (pageReq: TRequest) => Promise<CursorPage<TItem>>,
): AsyncIterableIterator<TItem> {
    return paginateByCursor({
        request: req,
        setCursor: (copy, cursor) => {
            copy.after = cursor ?? null;
            copy.before = null;
        },
        readPage,
        items: (page) => page.items,
        nextCursor: (page) => page.after,
    });
}

/**
 * Construction-time configuration for {@link CasClient}.
 *
 * `baseUrl` is the CAS service host (e.g. `https://auth.acme.com`); the client
 * appends `/api/...` paths against it at request time. `credentials` provides
 * `Authorization` headers for every request. `issuer` for the
 * underlying credential is configured separately, on the credential itself.
 */
export type CasClientConfig = ServiceClientOptions;

/** Per-call options accepted by every {@link CasClient} method. */
export type CasRequestOptions = PlatformRequestOptions;

/** Per-call options accepted by mutating {@link CasClient} methods. */
export type CasMutationOptions = PlatformMutationOptions;

/**
 * Typed client for the Central Auth Service Customer API `/api/*` RPC surface.
 *
 * This is the customer-facing user surface (`CreateUser`, `RemoveUser`, `ListMyTenants`).
 * Tenant-management and support operations live in a separate spec and are
 * served by `@onenexus-team/internal-cas-support-client` (`/support-api/*` in `onenexus-internal-sdks`).
 */
export class CasClient extends ClientBase {
    /** Service catalog key used to resolve the CAS endpoint when `baseUrl` is omitted. */
    static readonly serviceName = CAS_SERVICE_NAME;
    /** Default CAS endpoint used when no override or catalog entry is configured. */
    static readonly defaultEndpoint = DEFAULT_CAS_ENDPOINT;

    private readonly api: CasGeneratedClient;
    private readonly assumeS3RoleRouteOption: TokenRouteOption;

    constructor(config: CasClientConfig) {
        super(config, {
            name: CasClient.serviceName,
            defaultEndpoint: CasClient.defaultEndpoint,
        });
        this.api = createCasGeneratedClient(this.adapter);
        this.assumeS3RoleRouteOption = new TokenRouteOption(
            (accessToken) => resolveAssumeS3RoleBaseUrl(this.baseUrl, accessToken),
            ASSUME_S3_ROLE_NON_RETRYABLE_STATUS_CODES,
        );
    }

    // -- Account profile ------------------------------------------------------

    /**
     * Updates selected profile fields for the authenticated human user.
     *
     * The user and tenant are derived from the access token. Currently only `displayName` is
     * supported in `updateMask`.
     *
     * @see POST /account/profile
     */
    updateProfile = (
        req: UpdateProfileRequest,
        options?: CasMutationOptions,
    ): Promise<UpdateProfileResponse> =>
        this.required<UpdateProfileResponse>(
            this.api.account.profile.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Lists the tenants the signed-in person can use, by display name, for a tenant switcher.
     *
     * The person comes from the access token: every tenant where their account's user is active
     * and the tenant is active is listed, with whether they own it. Switching to one is a new
     * authorization request naming that tenant, which CAS checks again.
     *
     * @see POST /api/ListMyTenants
     */
    listMyTenants = (options?: CasRequestOptions): Promise<ListMyTenantsResponse> =>
        this.required<ListMyTenantsResponse>(
            this.api.api.listMyTenants.post({}, this.requestConfig(options)),
        );

    // -- Tenant user management ----------------------------------------------

    /**
     * Admin invites a user into their own tenant and triggers the invite email.
     *
     * CAS derives the tenant from the caller's access token. The user stays pending until they redeem
     * the emailed invitation and set a password.
     *
     * @see POST /api/CreateUser
     */
    createUser = (
        req: CreateUserRequest,
        options?: CasMutationOptions,
    ): Promise<CreateUserResponse> =>
        this.required<CreateUserResponse>(
            this.api.api.createUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Lists users in the authenticated caller's own tenant.
     *
     * CAS always lists the caller's tenant; do not send a tenant identifier. Results include root and
     * member users, but not deleted users. An optional query filters by name, email, or a complete
     * user id. Send one returned cursor at a time and start from the first page whenever the query
     * changes. Each item includes the user's lifecycle status.
     *
     * @see POST /api/ListUsers
     */
    listUsers = (
        req: ListUsersRequest = {},
        options?: CasRequestOptions,
    ): Promise<ListUsersResponse> =>
        this.required<ListUsersResponse>(
            this.api.api.listUsers.post(req, this.requestConfig(options)),
        );

    /**
     * Suspends an active member in the caller's tenant while retaining role assignments.
     *
     * Root, deleted, and cross-tenant users cannot be targeted, and self-suspension is refused.
     * Sessions end at their next validation; regional authorization follows replication.
     * Already issued access tokens retain valid signatures until expiry. Repeating suspension
     * succeeds without changing security stamps. Automatic retries reuse the same idempotency key.
     *
     * @see POST /api/SuspendUser
     */
    suspendUser = (
        req: SuspendUserRequest,
        options?: CasMutationOptions,
    ): Promise<SuspendUserResponse> =>
        this.required<SuspendUserResponse>(
            this.api.api.suspendUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Restores a suspended member in the caller's tenant with their previous role assignments.
     *
     * Only suspended or already-active members can be targeted. Restoring a member does not
     * reactivate a suspended tenant or revive revoked sessions. Automatic retries reuse the
     * same idempotency key.
     *
     * @see POST /api/UnsuspendUser
     */
    unsuspendUser = (
        req: UnsuspendUserRequest,
        options?: CasMutationOptions,
    ): Promise<UnsuspendUserResponse> =>
        this.required<UnsuspendUserResponse>(
            this.api.api.unsuspendUser.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Removes a member from the caller's tenant for good.
     *
     * Invited, active and suspended members can be removed: the user becomes `Deleted` and loses
     * its role assignments, and a pending invitation is withdrawn. Nothing undoes it; invite the
     * address again to add the person back as a new user. Owners and the caller's own user are
     * refused (409). Repeating the call on a removed member succeeds without change. Automatic
     * retries reuse the same idempotency key.
     *
     * @see POST /api/RemoveUser
     */
    removeUser = (req: RemoveUserRequest, options?: CasMutationOptions): Promise<void> =>
        this.api.api.removeUser.post(
            req,
            this.mutationConfig(options),
        );

    // -- Owner changes ---------------------------------------------------------

    /**
     * Asks to make an active member of the caller's tenant an owner.
     *
     * Nothing changes until the caller, an active owner, confirms the returned change on CAS at
     * `continueAt` (with an encoded, registered Console `returnUrl`) within ten minutes. A member
     * who is an owner already is refused (409), and so is an account with ten changes waiting (429).
     *
     * @see POST /api/AddTenantOwner
     */
    addTenantOwner = async (
        req: TenantOwnerChangeRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.addTenantOwner.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Asks to make an owner of the caller's tenant a member with no roles.
     *
     * Nothing changes until the caller confirms the returned change on CAS at `continueAt` (with
     * an encoded, registered Console `returnUrl`) within ten minutes. The caller may name
     * themselves, but the tenant's last active owner is refused (409).
     *
     * @see POST /api/RemoveTenantOwner
     */
    removeTenantOwner = async (
        req: TenantOwnerChangeRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.removeTenantOwner.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Asks to turn NexusAI CLI device-code sign-in on or off for the caller's tenant.
     *
     * Turning device sign-in on is allowed only for customer tenants (409 otherwise); turning it
     * off stops existing device sessions from renewing. Nothing changes until the caller confirms
     * the returned change on CAS at `continueAt` (with an encoded, registered Console `returnUrl`)
     * within ten minutes.
     *
     * @see POST /api/SetTenantDeviceSignIn
     */
    setTenantDeviceSignIn = async (
        req: SetTenantDeviceSignInRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.setTenantDeviceSignIn.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Emails the caller's account a six-digit code that confirms one of its waiting changes.
     *
     * A change gets one code: asking again is refused (409), including when an automatic retry
     * follows a send that failed; ask for the change again to get another. An account gets five
     * such codes an hour and twenty a day (429), apart from its sign-in codes.
     *
     * @see POST /api/SendChangeCode
     */
    sendChangeCode = (req: SendChangeCodeRequest, options?: CasMutationOptions): Promise<void> =>
        this.api.api.sendChangeCode.post(
            req,
            this.mutationConfig(options),
        );

    /**
     * Confirms one of the caller's waiting changes, and makes it, once.
     *
     * Send exactly one of `passkeyAnswer`, the browser's answer to the change's `passkeyRequest`
     * as `PublicKeyCredential.toJSON()` gives it, and `code`, from {@link CasClient.sendChangeCode}.
     * The request carries nothing about the change itself, so CAS makes exactly the change that
     * was asked for. A proof that does not confirm it is refused (403); a wrong passkey answer, or
     * the fifth wrong code, ends the change, which is then not found (404). A change that came
     * back with `continueAt` is confirmed on that page, not here (409).
     *
     * @see POST /api/ConfirmChange
     */
    confirmChange = (req: ConfirmChangeRequest, options?: CasMutationOptions): Promise<void> => {
        const wireRequest: GeneratedConfirmChangeRequest = {
            changeId: req.changeId,
            ...(req.code !== undefined && { code: req.code }),
            ...(req.passkeyAnswer !== undefined && {
                passkeyAnswer:
                    req.passkeyAnswer === null ? null : toKiotaJsonElement(req.passkeyAnswer),
            }),
        };
        return this.api.api.confirmChange.post(
            wireRequest,
            this.mutationConfig(options),
        );
    };

    // -- Company sign-in -------------------------------------------------------

    /**
     * Asks to take the caller's tenant out of its organization, back to "any method".
     *
     * Name the organization {@link CasClient.listDirectoryLinks} showed the tenant under; a
     * tenant under another one, or none, is refused (409). Leaving clears every directory link in
     * the tenant. The change comes back with `continueAt`: send the whole page there, with a
     * `returnUrl` on your own address, where the caller confirms it through the organization's
     * directory. Only the tenant's owners can take it out. Putting a tenant under an organization
     * has no operation here: it starts on CAS's own "Set up company sign-in" page,
     * `/t/tenant/{tenantId}/organization`.
     *
     * @see POST /api/LeaveOrganization
     */
    leaveOrganization = async (
        req: LeaveOrganizationRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.leaveOrganization.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Lists the organization the caller's tenant is under (`null` for "any method"), whether
     * every active owner is managed through a domain held elsewhere, and a page of the tenant's
     * live users with their directory identities: pinned, waiting for an owner, or none yet.
     *
     * Owner only. It changes nothing, so it needs no confirmation. Send one returned cursor at a
     * time.
     *
     * @see POST /api/ListDirectoryLinks
     */
    listDirectoryLinks = (
        req: ListDirectoryLinksRequest = {},
        options?: CasRequestOptions,
    ): Promise<ListDirectoryLinksResponse> =>
        this.required<ListDirectoryLinksResponse>(
            this.api.api.listDirectoryLinks.post(req, this.requestConfig(options)),
        );

    /**
     * Asks to approve a directory identity waiting on a user of the caller's tenant.
     *
     * Name the `identity` as {@link CasClient.listDirectoryLinks} returned it; a user with no such
     * identity waiting is not found (404). For an invited user whose account does not sign in
     * yet, approving also confirms the account and activates the user. Confirm the returned change
     * like an owner change, or at `continueAt` when it is set.
     *
     * @see POST /api/ApproveDirectoryLink
     */
    approveDirectoryLink = async (
        req: DirectoryLinkRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.approveDirectoryLink.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Asks to reject a directory identity waiting on a user of the caller's tenant.
     *
     * A user with no such identity waiting is not found (404). The user's next sign-in through
     * the directory asks again.
     *
     * @see POST /api/RejectDirectoryLink
     */
    rejectDirectoryLink = async (
        req: DirectoryLinkRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.rejectDirectoryLink.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    /**
     * Asks to clear the directory identity pinned on a user of the caller's tenant, for example
     * once the person has a new account in the directory.
     *
     * A user whose pin is not `identity` is not found (404). The user's next sign-in through the
     * directory pins again, under the same rule.
     *
     * @see POST /api/ClearDirectoryPin
     */
    clearDirectoryPin = async (
        req: DirectoryLinkRequest,
        options?: CasMutationOptions,
    ): Promise<ChangeConfirmationResponse> =>
        mapChangeConfirmationResponse(
            await this.required<GeneratedChangeConfirmationResponse>(
                this.api.api.clearDirectoryPin.post(
                    req,
                    this.mutationConfig(options),
                ),
            ),
        );

    // -- Tenant S3 -----------------------------------------------------------

    /**
     * List the S3 IAM roles provisioned in the caller's tenant account.
     *
     * CAS derives the tenant from the access token; this request cannot list another tenant's S3
     * roles. Each result includes the role's trust and inline permission policies for display in
     * tenant administration tools.
     *
     * @see POST /api/ListS3Roles
     */
    listS3Roles = (options?: CasRequestOptions): Promise<ListS3RolesResponse> =>
        this.required<ListS3RolesResponse>(
            this.api.api.listS3Roles.post({}, this.requestConfig(options)),
        );

    /**
     * Assume an S3 role in the caller's tenant account and return temporary credentials.
     *
     * CAS authorizes the requested role before issuing credentials. The configured `baseUrl` must
     * be the global `auth.<domain>` endpoint; regional tokens are routed to their trusted issuer.
     * Use the returned access key, secret, and session token until `expiration`; never persist or
     * share the temporary secret.
     *
     * @see POST /api/AssumeS3Role
     */
    assumeS3Role = (
        req: AssumeS3RoleRequest,
        options?: CasRequestOptions,
    ): Promise<AssumeS3RoleResponse> =>
        this.required<AssumeS3RoleResponse>(
            this.api.api.assumeS3Role.post(
                req,
                this.requestConfig(options, { options: [this.assumeS3RoleRouteOption] }),
            ),
        );

    // -- Tenant service clients --------------------------------------------

    /**
     * List OAuth service clients owned by the caller's tenant.
     *
     * CAS derives the tenant from the access token. The response includes client identifiers and
     * registered public keys, never private keys.
     *
     * @see POST /api/ListServiceClients
     */
    listServiceClients = (options?: CasRequestOptions): Promise<ListServiceClientsResponse> =>
        this.required<ListServiceClientsResponse>(
            this.api.api.listServiceClients.post({}, this.requestConfig(options)),
        );

    /**
     * Create a tenant-owned service client with its first browser-generated public assertion key.
     *
     * Generate the key pair in your application or browser and submit only the public JWK. CAS returns
     * the `clientId` needed at the token endpoint; it never receives or stores the corresponding
     * private key.
     *
     * @see POST /api/CreateServiceClient
     */
    createServiceClient = (
        req: CreateServiceClientRequest,
        options?: CasMutationOptions,
    ): Promise<CreateServiceClientResponse> =>
        this.required<CreateServiceClientResponse>(
            this.api.api.createServiceClient.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Add an additional public assertion key to a service client.
     *
     * Use this to rotate a client key without interrupting the old key. CAS accepts at most three
     * public keys per service client; retain the private key outside CAS.
     *
     * @see POST /api/AddServiceClientKey
     */
    addServiceClientKey = (
        req: AddServiceClientKeyRequest,
        options?: CasMutationOptions,
    ): Promise<AddServiceClientKeyResponse> =>
        this.required<AddServiceClientKeyResponse>(
            this.api.api.addServiceClientKey.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Revokes one public assertion key from a service client.
     *
     * The final key cannot be removed. Disable the service client when its only key is compromised.
     *
     * @see POST /api/RemoveServiceClientKey
     */
    removeServiceClientKey = (
        req: RemoveServiceClientKeyRequest,
        options?: CasMutationOptions,
    ): Promise<RemoveServiceClientKeyResponse> =>
        this.required<RemoveServiceClientKeyResponse>(
            this.api.api.removeServiceClientKey.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Disables a service client so it cannot obtain new access tokens.
     *
     * The operation is idempotent. Already-issued short-lived access tokens retain their normal
     * expiry; disabling prevents subsequent token issuance.
     *
     * @see POST /api/DisableServiceClient
     */
    disableServiceClient = (
        req: DisableServiceClientRequest,
        options?: CasMutationOptions,
    ): Promise<DisableServiceClientResponse> =>
        this.required<DisableServiceClientResponse>(
            this.api.api.disableServiceClient.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Re-sends an invitation to a pending member in the caller's tenant.
     *
     * CAS derives the tenant from the authenticated caller. Tenant roots and users in other tenants
     * cannot be targeted through this operation.
     *
     * @see POST /api/ResendUserInvitation
     */
    resendUserInvitation = (
        req: ResendUserInvitationRequest,
        options?: CasMutationOptions,
    ): Promise<void> =>
        this.api.api.resendUserInvitation.post(
            req,
            this.mutationConfig(options),
        );

    // -- Authorization roles -----------------------------------------------

    /**
     * Idempotently creates one tenant authorization role.
     *
     * Role names are case-sensitive ASCII letters and digits. The role is scoped to the caller's
     * tenant; creating an existing role with the same name succeeds and returns `created: false`.
     *
     * @see POST /api/CreateRole
     */
    createRole = (
        req: CreateAuthorizationRoleRequest,
        options?: CasMutationOptions,
    ): Promise<CreateAuthorizationRoleResponse> =>
        this.required<CreateAuthorizationRoleResponse>(
            this.api.api.createRole.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Updates the optional human-readable description of one tenant role.
     *
     * Send `null` or omit `description` to clear it; role names and URIs remain immutable.
     *
     * @see POST /api/UpdateRoleDescription
     */
    updateRoleDescription = (
        req: UpdateAuthorizationRoleDescriptionRequest,
        options?: CasMutationOptions,
    ): Promise<UpdateAuthorizationRoleDescriptionResponse> =>
        this.required<UpdateAuthorizationRoleDescriptionResponse>(
            this.api.api.updateRoleDescription.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Lists authorization roles in the caller's tenant.
     *
     * Results are ordered by role name. The returned `roleUri` is the stable identifier to use when
     * assigning roles or attaching policies.
     *
     * @see POST /api/ListRoles
     */
    listRoles = (
        req: ListAuthorizationRolesRequest = {},
        options?: CasRequestOptions,
    ): Promise<ListAuthorizationRolesResponse> =>
        this.required<ListAuthorizationRolesResponse>(
            this.api.api.listRoles.post(req, this.requestConfig(options)),
        );

    /**
     * Deletes one unreferenced tenant authorization role. Direct grants, workload bindings, and policy
     * attachments must be removed explicitly before deletion; CAS never cascades those relationships.
     *
     * Remove every direct user, service-client, workload, and policy relationship first. CAS does not
     * cascade deletion, which prevents a role from disappearing unexpectedly from an access
     * configuration.
     *
     * @see POST /api/DeleteRole
     */
    deleteRole = (
        req: DeleteAuthorizationRoleRequest,
        options?: CasMutationOptions,
    ): Promise<DeleteAuthorizationRoleResponse> =>
        this.required<DeleteAuthorizationRoleResponse>(
            this.api.api.deleteRole.post(
                req,
                this.mutationConfig(options),
            ),
        );

    // -- Authorization relationships ---------------------------------------

    /**
     * Idempotently assigns one role to a user or service client.
     *
     * The assignee and role must belong to the caller's tenant. Repeating the same request does not
     * create a second assignment; inspect `created` to tell whether CAS created it on this call.
     *
     * @see POST /api/AssignRole
     */
    assignRole = (
        req: AssignRoleRequest,
        options?: CasMutationOptions,
    ): Promise<AssignRoleResponse> =>
        this.required<AssignRoleResponse>(
            this.api.api.assignRole.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Removes one direct role assignment using its current state token.
     *
     * First obtain the assignment with `ListRoleAssignments`, then send its `stateToken`. CAS rejects
     * a stale token so an administrator cannot remove a relationship that changed after it was
     * displayed.
     *
     * @see POST /api/RemoveRoleAssignment
     */
    removeRoleAssignment = (
        req: RemoveRoleAssignmentRequest,
        options?: CasMutationOptions,
    ): Promise<AuthorizationRelationshipRemovedResponse> =>
        this.required<AuthorizationRelationshipRemovedResponse>(
            this.api.api.removeRoleAssignment.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Lists direct assignments by exactly one role or assignee filter.
     *
     * Provide exactly one of `roleUri` or `assignee`. Use the returned `before` or `after` value
     * unchanged to navigate pages; do not send both cursors in one request.
     *
     * @see POST /api/ListRoleAssignments
     */
    listRoleAssignments = (
        req: ListRoleAssignmentsRequest = {},
        options?: CasRequestOptions,
    ): Promise<ListRoleAssignmentsResponse> =>
        this.required<ListRoleAssignmentsResponse>(
            this.api.api.listRoleAssignments.post(req, this.requestConfig(options)),
        );

    /**
     * Compiles and idempotently attaches one tenant- or platform-managed policy to a role.
     *
     * A direct attachment makes the policy available whenever the role is evaluated. Repeating the
     * same request preserves the existing relationship and returns `created: false`.
     *
     * @see POST /api/AttachPolicyToRole
     */
    attachPolicyToRole = (
        req: AttachPolicyToRoleRequest,
        options?: CasMutationOptions,
    ): Promise<AttachPolicyToRoleResponse> =>
        this.required<AttachPolicyToRoleResponse>(
            this.api.api.attachPolicyToRole.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Detaches one policy from one role using the relationship state token.
     *
     * Get the attachment first with `ListPolicyAttachments` or `ListRolePolicies`, then provide its
     * `stateToken`. This protects against deleting a relationship that changed concurrently.
     *
     * @see POST /api/DetachPolicyFromRole
     */
    detachPolicyFromRole = (
        req: DetachPolicyFromRoleRequest,
        options?: CasMutationOptions,
    ): Promise<AuthorizationRelationshipRemovedResponse> =>
        this.required<AuthorizationRelationshipRemovedResponse>(
            this.api.api.detachPolicyFromRole.post(
                req,
                this.mutationConfig(options),
            ),
        );

    /**
     * Lists roles to which one policy is directly attached.
     *
     * The response contains the direct policy-to-role relationships, not the users or service clients
     * that inherit access through those roles. Use the returned cursors for paging.
     *
     * @see POST /api/ListPolicyAttachments
     */
    listPolicyAttachments = (
        req: ListPolicyAttachmentsRequest,
        options?: CasRequestOptions,
    ): Promise<ListPolicyAttachmentsResponse> =>
        this.required<ListPolicyAttachmentsResponse>(
            this.api.api.listPolicyAttachments.post(req, this.requestConfig(options)),
        );

    /**
     * Lists tenant- and platform-managed policies directly attached to one role.
     *
     * This returns only direct attachments. A policy inherited by another mechanism is not included.
     * Use the returned cursors for paging.
     *
     * @see POST /api/ListRolePolicies
     */
    listRolePolicies = (
        req: ListRolePoliciesRequest,
        options?: CasRequestOptions,
    ): Promise<ListPolicyAttachmentsResponse> =>
        this.required<ListPolicyAttachmentsResponse>(
            this.api.api.listRolePolicies.post(req, this.requestConfig(options)),
        );

    // -- Authorization policies --------------------------------------------

    /**
     * Validates and publishes new tenant-managed policy content.
     *
     * Creates a policy in the caller's tenant after validating its document. A rejected response
     * includes safe diagnostics and creates no usable policy. Automatic retries reuse the same
     * idempotency key.
     *
     * @see POST /api/PublishPolicy
     */
    publishPolicy = (
        req: PublishPolicyRequest,
        options?: CasMutationOptions,
    ): Promise<PublishPolicyResponse> => {
        const wireRequest: GeneratedPublishPolicyRequest = {
            name: req.name,
            document: toKiotaJsonElement(req.document),
            ...(req.description !== undefined && { description: req.description }),
        };
        return this.required<PublishPolicyResponse>(
            this.api.api.publishPolicy.post(
                wireRequest,
                this.mutationConfig(options),
            ),
        );
    };

    /**
     * Lists one page of policies visible to the caller's tenant.
     *
     * Returns the tenant's own policies and platform-managed policies that are available to that
     * tenant. Send at most one returned cursor in the next request to move backward or forward through
     * the result set.
     *
     * @see POST /api/ListPolicies
     */
    listPolicies = (
        req: ListPoliciesRequest = {},
        options?: CasRequestOptions,
    ): Promise<ListPoliciesResponse> =>
        this.required<ListPoliciesResponse>(
            this.api.api.listPolicies.post(req, this.requestConfig(options)),
        );

    /**
     * Gets one policy's content without its role attachments.
     *
     * Use this before editing a policy to obtain its current `contentStateToken`. Attachments are
     * managed separately with the policy-to-role APIs.
     *
     * @see POST /api/GetPolicy
     */
    getPolicy = async (
        req: GetPolicyRequest,
        options?: CasRequestOptions,
    ): Promise<GetPolicyResponse> =>
        mapGetPolicyResponse(
            await this.required<GeneratedGetPolicyResponse>(
                this.api.api.getPolicy.post(req, this.requestConfig(options)),
            ),
        );

    /**
     * Updates only the content of an existing tenant-managed policy.
     *
     * Send the `contentStateToken` returned by the latest read or successful write. CAS rejects stale
     * updates rather than overwriting a concurrent change. Platform-managed policies cannot be edited
     * here.
     *
     * @see POST /api/UpdatePolicy
     */
    updatePolicy = (
        req: UpdatePolicyRequest,
        options?: CasMutationOptions,
    ): Promise<UpdatePolicyResponse> => {
        const wireRequest: GeneratedUpdatePolicyRequest = {
            name: req.name,
            document: toKiotaJsonElement(req.document),
            expectedContentStateToken: req.expectedContentStateToken,
            ...(req.description !== undefined && { description: req.description }),
        };
        return this.required<UpdatePolicyResponse>(
            this.api.api.updatePolicy.post(
                wireRequest,
                this.mutationConfig(options),
            ),
        );
    };

    /**
     * Deletes one unattached tenant-managed policy.
     *
     * Remove every direct role attachment before deleting a policy. Send its current
     * `contentStateToken` so CAS can reject a delete based on an out-of-date view. Platform-managed
     * policies cannot be deleted here.
     *
     * @see POST /api/DeletePolicy
     */
    deletePolicy = (
        req: DeletePolicyRequest,
        options?: CasMutationOptions,
    ): Promise<DeletePolicyResponse> =>
        this.required<DeletePolicyResponse>(
            this.api.api.deletePolicy.post(
                req,
                this.mutationConfig(options),
            ),
        );

    // -- Auto-paging iterators ------------------------------------------------

    /** Iterate every user matching `req` across all pages. */
    listAllUsers = (
        req: ListUsersRequest = {},
        options?: CasRequestOptions,
    ): AsyncIterableIterator<TenantUserSummary> =>
        paginateAfter(req, (pageReq) => this.listUsers(pageReq, options));

    /** Iterate every directory link matching `req` across all pages. */
    listAllDirectoryLinks = (
        req: ListDirectoryLinksRequest = {},
        options?: CasRequestOptions,
    ): AsyncIterableIterator<DirectoryLink> =>
        paginateAfter(req, (pageReq) => this.listDirectoryLinks(pageReq, options));

    /** Iterate every role assignment matching `req` across all pages. */
    listAllRoleAssignments = (
        req: ListRoleAssignmentsRequest = {},
        options?: CasRequestOptions,
    ): AsyncIterableIterator<AuthorizationRoleAssignment> =>
        paginateAfter(req, (pageReq) => this.listRoleAssignments(pageReq, options));

    /** Iterate every role attachment for a policy across all pages. */
    listAllPolicyAttachments = (
        req: ListPolicyAttachmentsRequest,
        options?: CasRequestOptions,
    ): AsyncIterableIterator<AuthorizationPolicyAttachment> =>
        paginateAfter(req, (pageReq) => this.listPolicyAttachments(pageReq, options));

    /** Iterate every policy attached to a role across all pages. */
    listAllRolePolicies = (
        req: ListRolePoliciesRequest,
        options?: CasRequestOptions,
    ): AsyncIterableIterator<AuthorizationPolicyAttachment> =>
        paginateAfter(req, (pageReq) => this.listRolePolicies(pageReq, options));

    /** Iterate every authorization policy across all pages. */
    listAllPolicies = (
        req: ListPoliciesRequest = {},
        options?: CasRequestOptions,
    ): AsyncIterableIterator<AuthorizationPolicySummary> =>
        paginateAfter(req, (pageReq) => this.listPolicies(pageReq, options));
}
