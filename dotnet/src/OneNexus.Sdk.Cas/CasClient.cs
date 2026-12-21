using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using OneNexus.Sdk.Cas.Models;
using OneNexus.Sdk.Core;

namespace OneNexus.Sdk.Cas;

/// <summary>Typed operations for the CAS customer API.</summary>
public sealed class CasClient
{
    /// <summary>Service catalog key used to resolve the CAS customer API endpoint.</summary>
    public const string ServiceName = "cas";

    /// <summary>Default CAS customer API endpoint used when no override or catalog entry is configured.</summary>
    public static Uri DefaultEndpoint { get; } = new Uri("https://auth.onenexus.cloud");

    // The largest limit every CAS list operation accepts.
    private const int MaxPageSize = 200;

    private readonly CasGeneratedClient _api;
    private readonly ServiceTransport.TokenRoute _s3Route;

    /// <summary>Connects to a CAS service through a shared <see cref="OneNexusSdk"/> instance.</summary>
    public CasClient(OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentNullException.ThrowIfNull(credentials);
        Uri endpoint = sdk.ResolveServiceEndpoint(ServiceName, baseUrl, DefaultEndpoint, paramName: nameof(baseUrl));
        _api = new CasGeneratedClient(ServiceTransport.CreateAdapter(sdk, endpoint, credentials));
        _s3Route = new ServiceTransport.TokenRoute(token => CasRouting.ResolveAssumeS3RoleBaseUrl(endpoint, token));
    }

    /// <summary>Updates selected profile fields for the current human user.</summary>
    public Task<UpdateProfileResponse> UpdateProfileAsync(UpdateProfileRequest request, CancellationToken cancellationToken = default) =>
        UpdateProfileAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Updates selected profile fields for the current human user.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UpdateProfileResponse> UpdateProfileAsync(UpdateProfileRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Account.Profile.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Lists the tenants the signed-in person can use, for the console's tenant switcher.</summary>
    public Task<ListMyTenantsResponse> ListMyTenantsAsync(CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListMyTenants.PostAsync(new ListMyTenantsRequest(), cancellationToken: cancellationToken));

    /// <summary>Idempotently assigns one role to a user or service client.</summary>
    public Task<AssignRoleResponse> AssignRoleAsync(AssignRoleRequest request, CancellationToken cancellationToken = default) =>
        AssignRoleAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Idempotently assigns one role to a user or service client.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<AssignRoleResponse> AssignRoleAsync(AssignRoleRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.AssignRole.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Removes one direct role assignment using its current state token.</summary>
    public Task<AuthorizationRelationshipRemovedResponse> RemoveRoleAssignmentAsync(RemoveRoleAssignmentRequest request, CancellationToken cancellationToken = default) =>
        RemoveRoleAssignmentAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Removes one direct role assignment using its current state token.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<AuthorizationRelationshipRemovedResponse> RemoveRoleAssignmentAsync(RemoveRoleAssignmentRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.RemoveRoleAssignment.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Lists direct assignments by exactly one role or assignee filter.</summary>
    public Task<ListRoleAssignmentsResponse> ListRoleAssignmentsAsync(ListRoleAssignmentsRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListRoleAssignments.PostAsync(request ?? new ListRoleAssignmentsRequest(), cancellationToken: cancellationToken));

    /// <summary>Lists every direct assignment matching one role or assignee filter, following cursors through all pages.</summary>
    /// <remarks>The filters apply to every page of up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.</remarks>
    public IAsyncEnumerable<AuthorizationRoleAssignment> ListAllRoleAssignmentsAsync(ListRoleAssignmentsRequest? request = null, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? new ListRoleAssignmentsRequest(), ListRoleAssignmentsRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListRoleAssignmentsAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Compiles and idempotently attaches one tenant- or platform-managed policy to a role.</summary>
    public Task<AttachPolicyToRoleResponse> AttachPolicyToRoleAsync(AttachPolicyToRoleRequest request, CancellationToken cancellationToken = default) =>
        AttachPolicyToRoleAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Compiles and idempotently attaches one tenant- or platform-managed policy to a role.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<AttachPolicyToRoleResponse> AttachPolicyToRoleAsync(AttachPolicyToRoleRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.AttachPolicyToRole.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Detaches one policy from one role using the relationship state token.</summary>
    public Task<AuthorizationRelationshipRemovedResponse> DetachPolicyFromRoleAsync(DetachPolicyFromRoleRequest request, CancellationToken cancellationToken = default) =>
        DetachPolicyFromRoleAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Detaches one policy from one role using the relationship state token.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<AuthorizationRelationshipRemovedResponse> DetachPolicyFromRoleAsync(DetachPolicyFromRoleRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.DetachPolicyFromRole.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Lists roles to which one policy is directly attached.</summary>
    public Task<ListPolicyAttachmentsResponse> ListPolicyAttachmentsAsync(ListPolicyAttachmentsRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListPolicyAttachments.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Lists every role to which one policy is directly attached, following cursors through all pages.</summary>
    /// <remarks>The filters apply to every page of up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.</remarks>
    public IAsyncEnumerable<AuthorizationPolicyAttachment> ListAllPolicyAttachmentsAsync(ListPolicyAttachmentsRequest request, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? throw new ArgumentNullException(nameof(request)), ListPolicyAttachmentsRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListPolicyAttachmentsAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Lists tenant- and platform-managed policies directly attached to one role.</summary>
    public Task<ListPolicyAttachmentsResponse> ListRolePoliciesAsync(ListRolePoliciesRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListRolePolicies.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Lists every tenant- and platform-managed policy directly attached to one role, following cursors through all pages.</summary>
    /// <remarks>The filters apply to every page of up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.</remarks>
    public IAsyncEnumerable<AuthorizationPolicyAttachment> ListAllRolePoliciesAsync(ListRolePoliciesRequest request, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? throw new ArgumentNullException(nameof(request)), ListRolePoliciesRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListRolePoliciesAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Validates and publishes new tenant-managed policy content.</summary>
    public Task<PublishPolicyResponse> PublishPolicyAsync(PublishPolicyRequest request, CancellationToken cancellationToken = default) =>
        PublishPolicyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Validates and publishes new tenant-managed policy content.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<PublishPolicyResponse> PublishPolicyAsync(PublishPolicyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.PublishPolicy.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Lists one page of policies visible to the caller's tenant.</summary>
    public Task<ListPoliciesResponse> ListPoliciesAsync(ListPoliciesRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListPolicies.PostAsync(request ?? new ListPoliciesRequest(), cancellationToken: cancellationToken));

    /// <summary>Lists every policy visible to the caller's tenant, following cursors through all pages.</summary>
    /// <remarks>Each page holds up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.</remarks>
    public IAsyncEnumerable<AuthorizationPolicySummary> ListAllPoliciesAsync(ListPoliciesRequest? request = null, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? new ListPoliciesRequest(), ListPoliciesRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListPoliciesAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Gets one policy's content without its role attachments.</summary>
    public Task<GetPolicyResponse> GetPolicyAsync(GetPolicyRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.GetPolicy.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Updates only the content of an existing tenant-managed policy.</summary>
    public Task<UpdatePolicyResponse> UpdatePolicyAsync(UpdatePolicyRequest request, CancellationToken cancellationToken = default) =>
        UpdatePolicyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Updates only the content of an existing tenant-managed policy.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UpdatePolicyResponse> UpdatePolicyAsync(UpdatePolicyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.UpdatePolicy.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Deletes one unattached tenant-managed policy.</summary>
    public Task<DeletePolicyResponse> DeletePolicyAsync(DeletePolicyRequest request, CancellationToken cancellationToken = default) =>
        DeletePolicyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Deletes one unattached tenant-managed policy.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<DeletePolicyResponse> DeletePolicyAsync(DeletePolicyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.DeletePolicy.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Deletes one unreferenced tenant authorization role.</summary>
    public Task<DeleteAuthorizationRoleResponse> DeleteRoleAsync(DeleteAuthorizationRoleRequest request, CancellationToken cancellationToken = default) =>
        DeleteRoleAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Deletes one unreferenced tenant authorization role.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<DeleteAuthorizationRoleResponse> DeleteRoleAsync(DeleteAuthorizationRoleRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.DeleteRole.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Idempotently creates one tenant authorization role.</summary>
    public Task<CreateAuthorizationRoleResponse> CreateRoleAsync(CreateAuthorizationRoleRequest request, CancellationToken cancellationToken = default) =>
        CreateRoleAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Idempotently creates one tenant authorization role.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<CreateAuthorizationRoleResponse> CreateRoleAsync(CreateAuthorizationRoleRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.CreateRole.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Updates the optional human-readable description of one tenant role.</summary>
    public Task<UpdateAuthorizationRoleDescriptionResponse> UpdateRoleDescriptionAsync(UpdateAuthorizationRoleDescriptionRequest request, CancellationToken cancellationToken = default) =>
        UpdateRoleDescriptionAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Updates the optional human-readable description of one tenant role.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UpdateAuthorizationRoleDescriptionResponse> UpdateRoleDescriptionAsync(UpdateAuthorizationRoleDescriptionRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.UpdateRoleDescription.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Lists authorization roles in the caller's tenant.</summary>
    public Task<ListAuthorizationRolesResponse> ListRolesAsync(ListAuthorizationRolesRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListRoles.PostAsync(request ?? new ListAuthorizationRolesRequest(), cancellationToken: cancellationToken));

    /// <summary>List the S3 IAM roles provisioned in the caller's tenant account.</summary>
    public Task<ListS3RolesResponse> ListS3RolesAsync(CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListS3Roles.PostAsync(new EmptyS3Request(), cancellationToken: cancellationToken));

    /// <summary>Assume an S3 role in the caller's tenant account and return temporary credentials.</summary>
    public Task<AssumeS3RoleResponse> AssumeS3RoleAsync(AssumeS3RoleRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.AssumeS3Role.PostAsync(request, config => config.Options.Add(_s3Route), cancellationToken));

    /// <summary>List OAuth service clients owned by the caller's tenant.</summary>
    public Task<ListServiceClientsResponse> ListServiceClientsAsync(CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListServiceClients.PostAsync(new EmptyServiceClientRequest(), cancellationToken: cancellationToken));

    /// <summary>Create a tenant-owned service client with its first browser-generated public assertion key.</summary>
    public Task<CreateServiceClientResponse> CreateServiceClientAsync(CreateServiceClientRequest request, CancellationToken cancellationToken = default) =>
        CreateServiceClientAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Create a tenant-owned service client with its first browser-generated public assertion key.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<CreateServiceClientResponse> CreateServiceClientAsync(CreateServiceClientRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.CreateServiceClient.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Add an additional public assertion key to a service client.</summary>
    public Task<AddServiceClientKeyResponse> AddServiceClientKeyAsync(AddServiceClientKeyRequest request, CancellationToken cancellationToken = default) =>
        AddServiceClientKeyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Add an additional public assertion key to a service client.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<AddServiceClientKeyResponse> AddServiceClientKeyAsync(AddServiceClientKeyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.AddServiceClientKey.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Revokes one public assertion key from a service client.</summary>
    public Task<RemoveServiceClientKeyResponse> RemoveServiceClientKeyAsync(RemoveServiceClientKeyRequest request, CancellationToken cancellationToken = default) =>
        RemoveServiceClientKeyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Revokes one public assertion key from a service client.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<RemoveServiceClientKeyResponse> RemoveServiceClientKeyAsync(RemoveServiceClientKeyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.RemoveServiceClientKey.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Disables a service client so it cannot obtain new access tokens.</summary>
    public Task<DisableServiceClientResponse> DisableServiceClientAsync(DisableServiceClientRequest request, CancellationToken cancellationToken = default) =>
        DisableServiceClientAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Disables a service client so it cannot obtain new access tokens.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<DisableServiceClientResponse> DisableServiceClientAsync(DisableServiceClientRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.DisableServiceClient.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Admin invites a user into their own tenant and triggers the invite email.</summary>
    public Task<CreateUserResponse> CreateUserAsync(CreateUserRequest request, CancellationToken cancellationToken = default) =>
        CreateUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Admin invites a user into their own tenant and triggers the invite email.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<CreateUserResponse> CreateUserAsync(CreateUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.CreateUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Re-sends an invitation to a pending member in the caller's tenant.</summary>
    public Task ResendUserInvitationAsync(ResendUserInvitationRequest request, CancellationToken cancellationToken = default) =>
        ResendUserInvitationAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Re-sends an invitation to a pending member in the caller's tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task ResendUserInvitationAsync(ResendUserInvitationRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.Api.ResendUserInvitation.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Lists users in the authenticated caller's own tenant.</summary>
    public Task<ListUsersResponse> ListUsersAsync(ListUsersRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListUsers.PostAsync(request ?? new ListUsersRequest(), cancellationToken: cancellationToken));

    /// <summary>Lists every user in the authenticated caller's own tenant, following cursors through all pages.</summary>
    /// <remarks>The query applies to every page of up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.</remarks>
    public IAsyncEnumerable<TenantUserSummary> ListAllUsersAsync(ListUsersRequest? request = null, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? new ListUsersRequest(), ListUsersRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListUsersAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Suspends an active member in the authenticated caller's tenant.</summary>
    public Task<SuspendUserResponse> SuspendUserAsync(SuspendUserRequest request, CancellationToken cancellationToken = default) =>
        SuspendUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Suspends an active member in the authenticated caller's tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<SuspendUserResponse> SuspendUserAsync(SuspendUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.SuspendUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Restores a suspended member in the authenticated caller's tenant.</summary>
    public Task<UnsuspendUserResponse> UnsuspendUserAsync(UnsuspendUserRequest request, CancellationToken cancellationToken = default) =>
        UnsuspendUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Restores a suspended member in the authenticated caller's tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UnsuspendUserResponse> UnsuspendUserAsync(UnsuspendUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.UnsuspendUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Removes a member from the authenticated caller's tenant for good.</summary>
    public Task RemoveUserAsync(RemoveUserRequest request, CancellationToken cancellationToken = default) =>
        RemoveUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Removes a member from the authenticated caller's tenant for good.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task RemoveUserAsync(RemoveUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.Api.RemoveUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Asks to make an active member of the caller's tenant an owner; nothing changes until the caller confirms it.</summary>
    public Task<ChangeConfirmationResponse> AddTenantOwnerAsync(TenantOwnerChangeRequest request, CancellationToken cancellationToken = default) =>
        AddTenantOwnerAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to make an active member of the caller's tenant an owner; nothing changes until the caller confirms it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> AddTenantOwnerAsync(TenantOwnerChangeRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.AddTenantOwner.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Asks to make an owner of the caller's tenant a member with no roles; nothing changes until the caller confirms it.</summary>
    public Task<ChangeConfirmationResponse> RemoveTenantOwnerAsync(TenantOwnerChangeRequest request, CancellationToken cancellationToken = default) =>
        RemoveTenantOwnerAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to make an owner of the caller's tenant a member with no roles; nothing changes until the caller confirms it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> RemoveTenantOwnerAsync(TenantOwnerChangeRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.RemoveTenantOwner.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Asks to turn NexusAI CLI device-code sign-in on or off for the caller's tenant; nothing changes until the caller confirms it at <c>ContinueAt</c>.</summary>
    public Task<ChangeConfirmationResponse> SetTenantDeviceSignInAsync(SetTenantDeviceSignInRequest request, CancellationToken cancellationToken = default) =>
        SetTenantDeviceSignInAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to turn NexusAI CLI device-code sign-in on or off for the caller's tenant; nothing changes until the caller confirms it at <c>ContinueAt</c>.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> SetTenantDeviceSignInAsync(SetTenantDeviceSignInRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.SetTenantDeviceSignIn.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Emails the caller's account a code that confirms one of its waiting changes.</summary>
    public Task SendChangeCodeAsync(SendChangeCodeRequest request, CancellationToken cancellationToken = default) =>
        SendChangeCodeAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Emails the caller's account a code that confirms one of its waiting changes.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task SendChangeCodeAsync(SendChangeCodeRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.Api.SendChangeCode.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Confirms one of the caller's waiting changes with a passkey answer or an emailed code, and makes it.</summary>
    public Task ConfirmChangeAsync(ConfirmChangeRequest request, CancellationToken cancellationToken = default) =>
        ConfirmChangeAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Confirms one of the caller's waiting changes with a passkey answer or an emailed code, and makes it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task ConfirmChangeAsync(ConfirmChangeRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.Api.ConfirmChange.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Asks to take the caller's tenant out of the organization it is under, back to "any method"; the caller confirms it at <c>ContinueAt</c> through the organization's directory.</summary>
    /// <remarks>
    /// Name the organization <see cref="ListDirectoryLinksAsync"/> showed. Putting a tenant under an organization has no
    /// operation here: it starts on CAS's own "Set up company sign-in" page, <c>/t/tenant/{tenantId}/organization</c>.
    /// </remarks>
    public Task<ChangeConfirmationResponse> LeaveOrganizationAsync(LeaveOrganizationRequest request, CancellationToken cancellationToken = default) =>
        LeaveOrganizationAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to take the caller's tenant out of the organization it is under, back to "any method"; the caller confirms it at <c>ContinueAt</c> through the organization's directory.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> LeaveOrganizationAsync(LeaveOrganizationRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.LeaveOrganization.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>
    /// Lists the organization the caller's tenant is under (<see langword="null"/> for "any method"), whether every active owner
    /// is managed through a domain held elsewhere, and a page of its live users with their directory identities.
    /// </summary>
    public Task<ListDirectoryLinksResponse> ListDirectoryLinksAsync(ListDirectoryLinksRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ListDirectoryLinks.PostAsync(request ?? new ListDirectoryLinksRequest(), cancellationToken: cancellationToken));

    /// <summary>Lists every live user of the caller's tenant with their directory identity, following cursors through all pages.</summary>
    /// <remarks>
    /// Pages hold up to 200 items. <c>Limit</c>, <c>After</c> and <c>Before</c> are ignored, and <paramref name="request"/> is not modified.
    /// The tenant's organization and the owners' warning are on each page of <see cref="ListDirectoryLinksAsync"/>, not here.
    /// </remarks>
    public IAsyncEnumerable<DirectoryLink> ListAllDirectoryLinksAsync(ListDirectoryLinksRequest? request = null, CancellationToken cancellationToken = default) =>
        Paging.ByCursorAsync(request ?? new ListDirectoryLinksRequest(), ListDirectoryLinksRequest.CreateFromDiscriminatorValue,
            static (page, after) =>
            {
                page.Limit = MaxPageSize;
                page.Before = null;
                page.After = after;
            },
            ListDirectoryLinksAsync, static page => page.Items, static page => page.After, cancellationToken);

    /// <summary>Asks to approve a directory identity waiting on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    public Task<ChangeConfirmationResponse> ApproveDirectoryLinkAsync(DirectoryLinkRequest request, CancellationToken cancellationToken = default) =>
        ApproveDirectoryLinkAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to approve a directory identity waiting on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> ApproveDirectoryLinkAsync(DirectoryLinkRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ApproveDirectoryLink.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Asks to reject a directory identity waiting on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    public Task<ChangeConfirmationResponse> RejectDirectoryLinkAsync(DirectoryLinkRequest request, CancellationToken cancellationToken = default) =>
        RejectDirectoryLinkAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to reject a directory identity waiting on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> RejectDirectoryLinkAsync(DirectoryLinkRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.RejectDirectoryLink.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Asks to clear the directory identity pinned on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    public Task<ChangeConfirmationResponse> ClearDirectoryPinAsync(DirectoryLinkRequest request, CancellationToken cancellationToken = default) =>
        ClearDirectoryPinAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Asks to clear the directory identity pinned on a user of the caller's tenant; nothing changes until the caller confirms it.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ChangeConfirmationResponse> ClearDirectoryPinAsync(DirectoryLinkRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.Api.ClearDirectoryPin.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));
}
