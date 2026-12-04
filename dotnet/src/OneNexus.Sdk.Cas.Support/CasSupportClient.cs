using System;
using System.Threading;
using System.Threading.Tasks;
using OneNexus.Sdk.Cas.Support.Models;
using OneNexus.Sdk.Core;

namespace OneNexus.Sdk.Cas.Support;

/// <summary>Typed operations for the CAS support API.</summary>
public sealed class CasSupportClient
{
    /// <summary>Service catalog key used to resolve the CAS support API endpoint.</summary>
    public const string ServiceName = "cas-support";

    /// <summary>Default CAS support API endpoint used when no override or catalog entry is configured.</summary>
    public static Uri DefaultEndpoint { get; } = new Uri("https://auth.onenexus.cloud");

    private readonly CasSupportGeneratedClient _api;

    /// <summary>Connects to a CAS service through a shared <see cref="OneNexusSdk"/> instance.</summary>
    public CasSupportClient(OneNexusSdk sdk, IAccessTokenCredential credentials, Uri? baseUrl = null)
    {
        ArgumentNullException.ThrowIfNull(sdk);
        ArgumentNullException.ThrowIfNull(credentials);
        Uri endpoint = sdk.ResolveServiceEndpoint(ServiceName, baseUrl, DefaultEndpoint, fallbackServiceName: OneNexusSdk.CasServiceName, paramName: nameof(baseUrl));
        _api = new CasSupportGeneratedClient(ServiceTransport.CreateAdapter(sdk, endpoint, credentials));
    }

    /// <summary>Describe the first-party default S3 account and whether it has been provisioned yet.</summary>
    public Task<S3DefaultAccountResponse> GetS3DefaultAccountAsync(CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.GetS3DefaultAccount.PostAsync(new EmptyS3Request(), cancellationToken: cancellationToken));

    /// <summary>Provision the first-party default S3 account and its account-root user.</summary>
    public Task<ProvisionS3DefaultAccountResponse> ProvisionS3DefaultAccountAsync(CancellationToken cancellationToken = default) =>
        ProvisionS3DefaultAccountAsync(idempotencyKey: null, cancellationToken);

    /// <summary>Provision the first-party default S3 account and its account-root user.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ProvisionS3DefaultAccountResponse> ProvisionS3DefaultAccountAsync(string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ProvisionS3DefaultAccount.PostAsync(new EmptyS3Request(), ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>List every RGW account known to the cluster.</summary>
    public Task<ListS3AccountsResponse> ListS3AccountsAsync(CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ListS3Accounts.PostAsync(new EmptyS3Request(), cancellationToken: cancellationToken));

    /// <summary>Finds the account that has an address.</summary>
    public Task<DescribeAccountResponse> DescribeAccountAsync(DescribeAccountRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.DescribeAccount.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Deletes a person's account once none of its users is live.</summary>
    public Task DeleteAccountAsync(DeleteAccountRequest request, CancellationToken cancellationToken = default) =>
        DeleteAccountAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Deletes a person's account once none of its users is live.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task DeleteAccountAsync(DeleteAccountRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.SupportApi.DeleteAccount.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Evaluates one principal/action/resource tuple exactly as the owning service's PEP would, without performing the operation itself.</summary>
    public Task<EvaluateAuthorizationResponse> EvaluateAuthorizationAsync(EvaluateAuthorizationRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.EvaluateAuthorization.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Create a new tenant.</summary>
    public Task<CreateTenantResponse> CreateTenantAsync(CreateTenantRequest request, CancellationToken cancellationToken = default) =>
        CreateTenantAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Create a new tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<CreateTenantResponse> CreateTenantAsync(CreateTenantRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.CreateTenant.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Look up a tenant by Guid PK.</summary>
    public Task<DescribeTenantResponse> DescribeTenantAsync(DescribeTenantRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.DescribeTenant.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Page across all tenants known to CAS.</summary>
    public Task<ListTenantsResponse> ListTenantsAsync(ListTenantsRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ListTenants.PostAsync(request ?? new ListTenantsRequest(), cancellationToken: cancellationToken));

    /// <summary>Page across the users belonging to a specific tenant.</summary>
    public Task<ListTenantUsersResponse> ListTenantUsersAsync(ListTenantUsersRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ListTenantUsers.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Searches the users of every tenant by name or email.</summary>
    public Task<SearchUsersResponse> SearchUsersAsync(SearchUsersRequest request, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.SearchUsers.PostAsync(request, cancellationToken: cancellationToken));

    /// <summary>Add a roleless user to an existing active tenant.</summary>
    public Task<CreateUserResponse> AddTenantUserAsync(AddTenantUserRequest request, CancellationToken cancellationToken = default) =>
        AddTenantUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Add a roleless user to an existing active tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<CreateUserResponse> AddTenantUserAsync(AddTenantUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.AddTenantUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Re-sends the invitation email for an existing pending user.</summary>
    public Task<ResendInvitationResponse> ResendInvitationAsync(ResendInvitationRequest request, CancellationToken cancellationToken = default) =>
        ResendInvitationAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Re-sends the invitation email for an existing pending user.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<ResendInvitationResponse> ResendInvitationAsync(ResendInvitationRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ResendInvitation.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Suspends a tenant, preventing normal sign-in and onboarding traffic.</summary>
    public Task<SuspendTenantResponse> SuspendTenantAsync(SuspendTenantRequest request, CancellationToken cancellationToken = default) =>
        SuspendTenantAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Suspends a tenant, preventing normal sign-in and onboarding traffic.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<SuspendTenantResponse> SuspendTenantAsync(SuspendTenantRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.SuspendTenant.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Re-activates a suspended tenant.</summary>
    public Task<UnsuspendTenantResponse> UnsuspendTenantAsync(UnsuspendTenantRequest request, CancellationToken cancellationToken = default) =>
        UnsuspendTenantAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Re-activates a suspended tenant.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UnsuspendTenantResponse> UnsuspendTenantAsync(UnsuspendTenantRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.UnsuspendTenant.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>
    /// Takes a tenant out of its organization, back to "any method", clearing every pin and emailing every owner and the
    /// organization's admins. Acts only while the tenant's membership version is the one given.
    /// </summary>
    public Task ResetTenantSignInPolicyAsync(ResetTenantSignInPolicyRequest request, CancellationToken cancellationToken = default) =>
        ResetTenantSignInPolicyAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>
    /// Takes a tenant out of its organization, back to "any method", clearing every pin and emailing every owner and the
    /// organization's admins. Acts only while the tenant's membership version is the one given.
    /// </summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task ResetTenantSignInPolicyAsync(ResetTenantSignInPolicyRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.SupportApi.ResetTenantSignInPolicy.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Creates an organization on a company's request and invites its first admin by address.</summary>
    public Task<CreateOrganizationResponse> CreateOrganizationAsync(CreateOrganizationRequest request, CancellationToken cancellationToken = default) =>
        CreateOrganizationAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Creates an organization on a company's request and invites its first admin by address.</summary>
    /// <remarks>The same key returns the same organization and invites nobody again; supply it when repeating this request.</remarks>
    public Task<CreateOrganizationResponse> CreateOrganizationAsync(CreateOrganizationRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.CreateOrganization.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Finds organizations by id, by an address with a role in them, or by the start of a name, with their roles and tenant counts.</summary>
    public Task<ListOrganizationsResponse> ListOrganizationsAsync(ListOrganizationsRequest? request = null, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.ListOrganizations.PostAsync(request ?? new ListOrganizationsRequest(), cancellationToken: cancellationToken));

    /// <summary>Invites an admin the company names, when no admin can act.</summary>
    public Task AddOrganizationAdminAsync(AddOrganizationAdminRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.AddOrganizationAdmin.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Clears an admin's pinned directory identity at the role version <see cref="ListOrganizationsAsync"/> showed.</summary>
    public Task ClearOrganizationPinAsync(ClearOrganizationPinRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.ClearOrganizationPin.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Recovers a taken-over organization in one step: every role but the kept accepted ones goes, and the named admin is invited.</summary>
    public Task RecoverOrganizationAsync(RecoverOrganizationRequest request, CancellationToken cancellationToken = default) =>
        RecoverOrganizationAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Recovers a taken-over organization in one step: every role but the kept accepted ones goes, and the named admin is invited.</summary>
    /// <remarks>The same key changes nothing again, even after the new admin accepted; supply it when repeating this request.</remarks>
    public Task RecoverOrganizationAsync(RecoverOrganizationRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.SupportApi.RecoverOrganization.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);

    /// <summary>Disconnects an organization's directory once no tenant is under it and no domain is managed through it.</summary>
    public Task DisconnectOrganizationDirectoryAsync(DisconnectOrganizationDirectoryRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.DisconnectOrganizationDirectory.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Removes an organization that holds no domain and has no tenant under it.</summary>
    public Task RemoveOrganizationAsync(RemoveOrganizationRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.RemoveOrganization.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Stops managing one named domain, or removes it, when no admin can act; its accounts sign in with any method they have again.</summary>
    public Task StopOrganizationDomainAsync(StopOrganizationDomainRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.StopOrganizationDomain.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Moves a held domain that is not managed to the organization whose own value is now published in DNS.</summary>
    public Task MoveOrganizationDomainAsync(MoveOrganizationDomainRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.MoveOrganizationDomain.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Clears one account's wrongly recorded managed directory identity and signs the account out everywhere.</summary>
    public Task ClearManagedIdentityAsync(ClearManagedIdentityRequest request, CancellationToken cancellationToken = default) =>
        _api.SupportApi.ClearManagedIdentity.PostAsync(request, cancellationToken: cancellationToken);

    /// <summary>Suspends an active user.</summary>
    public Task<SuspendTenantUserResponse> SuspendTenantUserAsync(SuspendTenantUserRequest request, CancellationToken cancellationToken = default) =>
        SuspendTenantUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Suspends an active user.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<SuspendTenantUserResponse> SuspendTenantUserAsync(SuspendTenantUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.SuspendTenantUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Re-activates a suspended user with the role assignments they had before suspension.</summary>
    public Task<UnsuspendTenantUserResponse> UnsuspendTenantUserAsync(UnsuspendTenantUserRequest request, CancellationToken cancellationToken = default) =>
        UnsuspendTenantUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Re-activates a suspended user with the role assignments they had before suspension.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task<UnsuspendTenantUserResponse> UnsuspendTenantUserAsync(UnsuspendTenantUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        ServiceTransport.RequiredAsync(
            _api.SupportApi.UnsuspendTenantUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken));

    /// <summary>Removes a user of any tenant for good.</summary>
    public Task RemoveTenantUserAsync(RemoveTenantUserRequest request, CancellationToken cancellationToken = default) =>
        RemoveTenantUserAsync(request, idempotencyKey: null, cancellationToken);

    /// <summary>Removes a user of any tenant for good.</summary>
    /// <remarks>Supply the same key when repeating this logical request after a timeout.</remarks>
    public Task RemoveTenantUserAsync(RemoveTenantUserRequest request, string? idempotencyKey, CancellationToken cancellationToken = default) =>
        _api.SupportApi.RemoveTenantUser.PostAsync(request, ServiceTransport.WithIdempotencyKey(idempotencyKey), cancellationToken);
}
