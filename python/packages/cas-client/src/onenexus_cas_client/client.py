"""Typed async client for the OneNexus Central Auth Service Customer API.

Hand-written facade over the Kiota-generated client. The generated code owns the
OpenAPI surface; this facade gives applications a flat, ergonomic API and wires
Kiota's request adapter to OneNexus credentials and resilient HTTP transport.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from dataclasses import replace
from typing import TYPE_CHECKING, Protocol, TypeVar

import httpx
from kiota_abstractions.base_request_configuration import RequestConfiguration
from kiota_abstractions.default_query_parameters import QueryParameters
from kiota_abstractions.headers_collection import HeadersCollection
from onenexus_sdk_core import (
    CAS_SERVICE_NAME,
    DEFAULT_CAS_ENDPOINT,
    DEFAULT_TIMEOUT,
    IDEMPOTENCY_KEY_HEADER,
    AccessToken,
    ClientContext,
    Credentials,
    OneNexusSdk,
    PinnedTokenOption,
    RetryConfig,
    create_kiota_request_adapter,
    default_client_context,
    default_httpx_timeout,
    paginate_by_cursor,
    validate_endpoint,
    validate_idempotency_key,
)

from .generated.cas_generated_client import CasGeneratedClient
from .generated.models.add_service_client_key_request import AddServiceClientKeyRequest
from .generated.models.add_service_client_key_response import AddServiceClientKeyResponse
from .generated.models.assign_role_request import AssignRoleRequest
from .generated.models.assign_role_response import AssignRoleResponse
from .generated.models.assume_s3_role_request import AssumeS3RoleRequest
from .generated.models.assume_s3_role_response import AssumeS3RoleResponse
from .generated.models.attach_policy_to_role_request import AttachPolicyToRoleRequest
from .generated.models.attach_policy_to_role_response import AttachPolicyToRoleResponse
from .generated.models.authorization_policy_attachment import AuthorizationPolicyAttachment
from .generated.models.authorization_policy_summary import AuthorizationPolicySummary
from .generated.models.authorization_relationship_removed_response import (
    AuthorizationRelationshipRemovedResponse,
)
from .generated.models.authorization_role_assignment import AuthorizationRoleAssignment
from .generated.models.change_confirmation_response import ChangeConfirmationResponse
from .generated.models.confirm_change_request import ConfirmChangeRequest
from .generated.models.create_authorization_role_request import CreateAuthorizationRoleRequest
from .generated.models.create_authorization_role_response import CreateAuthorizationRoleResponse
from .generated.models.create_service_client_request import CreateServiceClientRequest
from .generated.models.create_service_client_response import CreateServiceClientResponse
from .generated.models.create_user_request import CreateUserRequest
from .generated.models.create_user_response import CreateUserResponse
from .generated.models.delete_authorization_role_request import DeleteAuthorizationRoleRequest
from .generated.models.delete_authorization_role_response import DeleteAuthorizationRoleResponse
from .generated.models.delete_policy_request import DeletePolicyRequest
from .generated.models.delete_policy_response import DeletePolicyResponse
from .generated.models.detach_policy_from_role_request import DetachPolicyFromRoleRequest
from .generated.models.directory_link import DirectoryLink
from .generated.models.directory_link_request import DirectoryLinkRequest
from .generated.models.disable_service_client_request import DisableServiceClientRequest
from .generated.models.disable_service_client_response import DisableServiceClientResponse
from .generated.models.empty_s3_request import EmptyS3Request
from .generated.models.empty_service_client_request import EmptyServiceClientRequest
from .generated.models.get_policy_request import GetPolicyRequest
from .generated.models.get_policy_response import GetPolicyResponse
from .generated.models.leave_organization_request import LeaveOrganizationRequest
from .generated.models.list_authorization_roles_request import ListAuthorizationRolesRequest
from .generated.models.list_authorization_roles_response import ListAuthorizationRolesResponse
from .generated.models.list_directory_links_request import ListDirectoryLinksRequest
from .generated.models.list_directory_links_response import ListDirectoryLinksResponse
from .generated.models.list_my_tenants_request import ListMyTenantsRequest
from .generated.models.list_my_tenants_response import ListMyTenantsResponse
from .generated.models.list_policies_request import ListPoliciesRequest
from .generated.models.list_policies_response import ListPoliciesResponse
from .generated.models.list_policy_attachments_request import ListPolicyAttachmentsRequest
from .generated.models.list_policy_attachments_response import ListPolicyAttachmentsResponse
from .generated.models.list_role_assignments_request import ListRoleAssignmentsRequest
from .generated.models.list_role_assignments_response import ListRoleAssignmentsResponse
from .generated.models.list_role_policies_request import ListRolePoliciesRequest
from .generated.models.list_s3_roles_response import ListS3RolesResponse
from .generated.models.list_service_clients_response import ListServiceClientsResponse
from .generated.models.list_users_request import ListUsersRequest
from .generated.models.list_users_response import ListUsersResponse
from .generated.models.publish_policy_request import PublishPolicyRequest
from .generated.models.publish_policy_response import PublishPolicyResponse
from .generated.models.remove_role_assignment_request import RemoveRoleAssignmentRequest
from .generated.models.remove_service_client_key_request import RemoveServiceClientKeyRequest
from .generated.models.remove_service_client_key_response import RemoveServiceClientKeyResponse
from .generated.models.remove_user_request import RemoveUserRequest
from .generated.models.resend_user_invitation_request import ResendUserInvitationRequest
from .generated.models.send_change_code_request import SendChangeCodeRequest
from .generated.models.set_tenant_device_sign_in_request import SetTenantDeviceSignInRequest
from .generated.models.suspend_user_request import SuspendUserRequest
from .generated.models.suspend_user_response import SuspendUserResponse
from .generated.models.tenant_owner_change_request import TenantOwnerChangeRequest
from .generated.models.tenant_user_summary import TenantUserSummary
from .generated.models.unsuspend_user_request import UnsuspendUserRequest
from .generated.models.unsuspend_user_response import UnsuspendUserResponse
from .generated.models.update_authorization_role_description_request import (
    UpdateAuthorizationRoleDescriptionRequest,
)
from .generated.models.update_authorization_role_description_response import (
    UpdateAuthorizationRoleDescriptionResponse,
)
from .generated.models.update_policy_request import UpdatePolicyRequest
from .generated.models.update_policy_response import UpdatePolicyResponse
from .generated.models.update_profile_request import UpdateProfileRequest
from .generated.models.update_profile_response import UpdateProfileResponse
from .routing import resolve_assume_s3_role_base_url

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

_UNSET_TIMEOUT: object = object()
_TReq = TypeVar("_TReq", bound="DataclassInstance")
_TItem = TypeVar("_TItem", covariant=True)


class _CursorPage(Protocol[_TItem]):
    @property
    def items(self) -> Iterable[_TItem] | None: ...

    @property
    def after(self) -> str | None: ...


def _paginate_after(
    fetch_page: Callable[[_TReq], Awaitable[_CursorPage[_TItem]]],
    base_request: _TReq,
) -> AsyncIterator[_TItem]:
    return paginate_by_cursor(
        fetch_page=fetch_page,
        get_items=lambda page: page.items,
        get_next_cursor=lambda page: page.after,
        copy_with_cursor=lambda _initial, cursor: replace(
            base_request, after=cursor, before=None
        ),
    )


def _idempotency_request_configuration(
    idempotency_key: str | None = None,
) -> RequestConfiguration[QueryParameters]:
    headers = HeadersCollection()
    headers.try_add(IDEMPOTENCY_KEY_HEADER, validate_idempotency_key(idempotency_key))
    return RequestConfiguration(headers=headers)


def _routed_request_configuration(
    token: AccessToken,
) -> RequestConfiguration[QueryParameters]:
    return RequestConfiguration(options=[PinnedTokenOption(token)])


class CasClient:
    """Async client for the CAS Customer API (``/api/*``)."""

    def __init__(
        self,
        *,
        credentials: Credentials,
        base_url: str | None = None,
        sdk: OneNexusSdk | None = None,
        context: ClientContext | None = None,
        http_client: httpx.AsyncClient | None = None,
        retry: RetryConfig | None = None,
        timeout: float | None = _UNSET_TIMEOUT,  # type: ignore[assignment]
    ) -> None:
        if sdk is not None:
            resolved_base_url = sdk.resolve_endpoint(
                CAS_SERVICE_NAME,
                endpoint=base_url,
                default_endpoint=DEFAULT_CAS_ENDPOINT,
            )
        elif base_url is not None:
            resolved_base_url = validate_endpoint(base_url, "base_url", allow_query=False)
        else:
            resolved_base_url = DEFAULT_CAS_ENDPOINT

        self._base_url = resolved_base_url
        self._credentials = credentials
        if context is not None:
            self._context = context
        elif sdk is not None:
            self._context = sdk.create_client_context()
        else:
            self._context = default_client_context()

        self._retry = (
            retry
            if retry is not None
            else (sdk.retry if sdk is not None else RetryConfig())
        )
        if timeout is _UNSET_TIMEOUT:
            resolved_timeout: float | None = sdk.timeout if sdk is not None else DEFAULT_TIMEOUT
        else:
            resolved_timeout = timeout
        self._timeout = resolved_timeout

        if http_client is not None:
            self._owns_http = False
            self._http_client = http_client
        elif sdk is not None:
            self._owns_http = False
            self._http_client = sdk.http_client
        else:
            self._owns_http = True
            self._http_client = httpx.AsyncClient(
                base_url=self._base_url,
                timeout=default_httpx_timeout(self._timeout),
                follow_redirects=False,
            )

        self._adapter = create_kiota_request_adapter(
            base_url=self._base_url,
            credentials=credentials,
            context=self._context,
            http_client=self._http_client,
            retry=self._retry,
            timeout=self._timeout,
        )
        self._client = CasGeneratedClient(self._adapter)

    async def create_user(
        self,
        request: CreateUserRequest,
        *,
        idempotency_key: str | None = None,
    ) -> CreateUserResponse:
        """
        Admin invites a user into their own tenant and triggers the invite email.

        CAS derives the tenant from the caller's access token. The user stays pending until they
        redeem the emailed invitation and set a password.

        API operation: POST /api/CreateUser.
        """
        response = await self._client.api.create_user.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS CreateUser returned no response body")
        return response

    async def list_users(
        self, request: ListUsersRequest | None = None
    ) -> ListUsersResponse:
        """
        Lists users in the authenticated caller's own tenant.

        CAS always lists the caller's tenant; do not send a tenant identifier. Results include root
        and member users, but not deleted users. An optional query filters by name, email, or a
        complete user id. Send one returned cursor at a time and start from the first page whenever
        the query changes. Each item includes the user's lifecycle status.

        API operation: POST /api/ListUsers.
        """
        response = await self._client.api.list_users.post(request or ListUsersRequest())
        if response is None:
            raise RuntimeError("CAS ListUsers returned no response body")
        return response

    def list_all_users(
        self, request: ListUsersRequest | None = None
    ) -> AsyncIterator[TenantUserSummary]:
        """Iterate across every page of :meth:`list_users` without mutating ``request``."""
        return _paginate_after(self.list_users, request or ListUsersRequest())

    async def suspend_user(
        self,
        request: SuspendUserRequest,
        *,
        idempotency_key: str | None = None,
    ) -> SuspendUserResponse:
        """Suspend an active member in the authenticated caller's tenant.

        Requires ``CAS::SuspendUser`` on the target user's canonical URI. The tenant root,
        the caller, and deleted or cross-tenant users cannot be suspended. Role assignments
        are retained. Sessions end at their next validation; regional authorization sees
        the change after projection, and issued access tokens retain valid signatures until
        expiry. Suspending an already-suspended member succeeds without changing stamps.

        The SDK creates one idempotency key per call and reuses it across transport retries.

        API operation: ``POST /api/SuspendUser``.
        """
        response = await self._client.api.suspend_user.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS SuspendUser returned no response body")
        return response

    async def unsuspend_user(
        self,
        request: UnsuspendUserRequest,
        *,
        idempotency_key: str | None = None,
    ) -> UnsuspendUserResponse:
        """Restore a suspended member in the authenticated caller's tenant.

        Requires ``CAS::UnsuspendUser`` on the target user's canonical URI. Only suspended
        or already-active members are accepted; root, deleted and cross-tenant users cannot
        be restored. Existing role assignments become usable again, but a suspended tenant
        stays suspended and revoked sessions are not revived. Restoring an already-active
        member succeeds without changing stamps.

        The SDK creates one idempotency key per call and reuses it across transport retries.

        API operation: ``POST /api/UnsuspendUser``.
        """
        response = await self._client.api.unsuspend_user.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS UnsuspendUser returned no response body")
        return response

    async def remove_user(
        self,
        request: RemoveUserRequest,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        """Remove a member from the authenticated caller's tenant for good.

        Requires ``CAS::RemoveUser`` on the target user's canonical URI. Invited, active and
        suspended members can be removed: the user becomes ``Deleted`` and loses its role
        assignments, and a pending invitation is withdrawn. Nothing undoes it; invite the
        address again to add the person back as a new user. Owners and the caller's own user
        are refused (409). Removing an already-removed member succeeds without change.

        The SDK creates one idempotency key per call and reuses it across transport retries.

        API operation: ``POST /api/RemoveUser``.
        """
        await self._client.api.remove_user.post(
            request, _idempotency_request_configuration(idempotency_key)
        )

    async def add_tenant_owner(
        self,
        request: TenantOwnerChangeRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to make an active member of the caller's tenant an owner.

        Nothing changes until the caller, an active owner, confirms the returned change with
        ``confirm_change`` within ten minutes. Show the person its ``description`` first.

        API operation: ``POST /api/AddTenantOwner``.
        """
        response = await self._client.api.add_tenant_owner.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS AddTenantOwner returned no response body")
        return response

    async def remove_tenant_owner(
        self,
        request: TenantOwnerChangeRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to make an owner of the caller's tenant a member with no roles.

        Nothing changes until the caller confirms the returned change on CAS at ``continue_at``
        within ten minutes. The tenant's last active owner is refused (409).

        API operation: ``POST /api/RemoveTenantOwner``.
        """
        response = await self._client.api.remove_tenant_owner.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS RemoveTenantOwner returned no response body")
        return response

    async def set_tenant_device_sign_in(
        self,
        request: SetTenantDeviceSignInRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to turn NexusAI CLI device-code sign-in on or off for the caller's tenant.

        Turning device sign-in on is allowed only for customer tenants (409 otherwise).
        Nothing changes until the caller confirms the returned change on CAS at ``continue_at``
        within ten minutes.

        API operation: ``POST /api/SetTenantDeviceSignIn``.
        """
        response = await self._client.api.set_tenant_device_sign_in.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS SetTenantDeviceSignIn returned no response body")
        return response

    async def send_change_code(
        self,
        request: SendChangeCodeRequest,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        """Email the caller's account a six-digit code that confirms one waiting change.

        A change gets one code; asking again is refused (409), including when a retry follows
        a send that failed. Ask for the change again to get another.

        API operation: ``POST /api/SendChangeCode``.
        """
        await self._client.api.send_change_code.post(
            request, _idempotency_request_configuration(idempotency_key)
        )

    async def confirm_change(
        self,
        request: ConfirmChangeRequest,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        """Confirm one of the caller's waiting changes, which CAS then makes, once.

        Send exactly one of ``passkey_answer`` and ``code``. The request carries nothing about
        the change itself, so CAS makes exactly the change that was asked for. A change that
        came back with ``continue_at`` is confirmed on that page, not here (409).

        API operation: ``POST /api/ConfirmChange``.
        """
        await self._client.api.confirm_change.post(
            request, _idempotency_request_configuration(idempotency_key)
        )

    async def leave_organization(
        self,
        request: LeaveOrganizationRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to take the caller's tenant out of its organization, back to "any method".

        Name the organization :meth:`list_directory_links` showed the tenant under; a tenant
        under another one, or none, is refused (409). Leaving clears every directory link in the
        tenant. The change comes back with ``continue_at``: send the person there, with a
        ``returnUrl`` on your own address, where the caller confirms it through the
        organization's directory. Only the tenant's owners can take it out. Putting a tenant
        under an organization has no operation here: it starts on CAS's own "Set up company
        sign-in" page, ``/t/tenant/{tenantId}/organization``.

        API operation: ``POST /api/LeaveOrganization``.
        """
        response = await self._client.api.leave_organization.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS LeaveOrganization returned no response body")
        return response

    async def list_directory_links(
        self, request: ListDirectoryLinksRequest | None = None
    ) -> ListDirectoryLinksResponse:
        """List the organization the caller's tenant is under (``None`` for "any method"),
        whether every active owner is managed through a domain held elsewhere, and a page of
        the tenant's live users with their directory identities: pinned, waiting for an owner,
        or none yet.

        Owner only. It changes nothing, so it needs no confirmation. Send one returned cursor
        at a time.

        API operation: ``POST /api/ListDirectoryLinks``.
        """
        response = await self._client.api.list_directory_links.post(
            request or ListDirectoryLinksRequest()
        )
        if response is None:
            raise RuntimeError("CAS ListDirectoryLinks returned no response body")
        return response

    def list_all_directory_links(
        self, request: ListDirectoryLinksRequest | None = None
    ) -> AsyncIterator[DirectoryLink]:
        """Iterate across every page of :meth:`list_directory_links`."""
        return _paginate_after(
            self.list_directory_links, request or ListDirectoryLinksRequest()
        )

    async def approve_directory_link(
        self,
        request: DirectoryLinkRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to approve a directory identity waiting on a user of the caller's tenant.

        Name the ``identity`` as ``list_directory_links`` returned it; a user with no such
        identity waiting is not found (404). For an invited user whose account does not sign in
        yet, approving also confirms the account and activates the user. Confirm the returned
        change like an owner change, or at ``continue_at`` when it is set.

        API operation: ``POST /api/ApproveDirectoryLink``.
        """
        response = await self._client.api.approve_directory_link.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS ApproveDirectoryLink returned no response body")
        return response

    async def reject_directory_link(
        self,
        request: DirectoryLinkRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to reject a directory identity waiting on a user of the caller's tenant.

        A user with no such identity waiting is not found (404). The user's next sign-in
        through the directory asks again.

        API operation: ``POST /api/RejectDirectoryLink``.
        """
        response = await self._client.api.reject_directory_link.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS RejectDirectoryLink returned no response body")
        return response

    async def clear_directory_pin(
        self,
        request: DirectoryLinkRequest,
        *,
        idempotency_key: str | None = None,
    ) -> ChangeConfirmationResponse:
        """Ask to clear the directory identity pinned on a user of the caller's tenant, for
        example once the person has a new account in the directory.

        A user whose pin is not ``identity`` is not found (404). The user's next sign-in
        through the directory pins again, under the same rule.

        API operation: ``POST /api/ClearDirectoryPin``.
        """
        response = await self._client.api.clear_directory_pin.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS ClearDirectoryPin returned no response body")
        return response

    async def list_s3_roles(self) -> ListS3RolesResponse:
        """
        List the S3 IAM roles provisioned in the caller's tenant account.

        CAS derives the tenant from the access token; this request cannot list another tenant's S3
        roles. Each result includes the role's trust and inline permission policies for display in
        tenant administration tools.

        API operation: POST /api/ListS3Roles.
        """
        response = await self._client.api.list_s3_roles.post(EmptyS3Request())
        if response is None:
            raise RuntimeError("CAS ListS3Roles returned no response body")
        return response

    async def assume_s3_role(self, request: AssumeS3RoleRequest) -> AssumeS3RoleResponse:
        """
        Assume an S3 role in the caller's tenant account and return temporary credentials.

        CAS authorizes the requested role before issuing credentials. Use the returned access key,
        secret, and session token for S3 requests until `expiration`; never persist or share the
        temporary secret.

        API operation: POST /api/AssumeS3Role.
        """
        async with asyncio.timeout(self._timeout):
            token = await self._credentials.resolve(self._context)
            base_url = resolve_assume_s3_role_base_url(self._base_url, token.access_token)
            response = await self._client.api.assume_s3_role.with_url(
                f"{base_url}/api/AssumeS3Role"
            ).post(request, _routed_request_configuration(token))
        if response is None:
            raise RuntimeError("CAS AssumeS3Role returned no response body")
        return response

    async def list_service_clients(self) -> ListServiceClientsResponse:
        """
        List OAuth service clients owned by the caller's tenant.

        CAS derives the tenant from the access token. The response includes client identifiers and
        registered public keys, never private keys.

        API operation: POST /api/ListServiceClients.
        """
        response = await self._client.api.list_service_clients.post(EmptyServiceClientRequest())
        if response is None:
            raise RuntimeError("CAS ListServiceClients returned no response body")
        return response

    async def create_service_client(
        self,
        request: CreateServiceClientRequest,
        *,
        idempotency_key: str | None = None,
    ) -> CreateServiceClientResponse:
        """
        Create a tenant-owned service client with its first browser-generated public assertion key.

        Generate the key pair in your application or browser and submit only the public JWK. CAS
        returns the `clientId` needed at the token endpoint; it never receives or stores the
        corresponding private key.

        API operation: POST /api/CreateServiceClient.
        """
        response = await self._client.api.create_service_client.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS CreateServiceClient returned no response body")
        return response

    async def add_service_client_key(
        self,
        request: AddServiceClientKeyRequest,
        *,
        idempotency_key: str | None = None,
    ) -> AddServiceClientKeyResponse:
        """
        Add an additional public assertion key to a service client.

        Use this to rotate a client key without interrupting the old key. CAS accepts at most three
        public keys per service client; retain the private key outside CAS.

        API operation: POST /api/AddServiceClientKey.
        """
        response = await self._client.api.add_service_client_key.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS AddServiceClientKey returned no response body")
        return response

    async def remove_service_client_key(
        self,
        request: RemoveServiceClientKeyRequest,
        *,
        idempotency_key: str | None = None,
    ) -> RemoveServiceClientKeyResponse:
        """
        Revokes one public assertion key from a service client.

        The final key cannot be removed. Disable the service client when its only key is
        compromised.

        API operation: POST /api/RemoveServiceClientKey.
        """
        response = await self._client.api.remove_service_client_key.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS RemoveServiceClientKey returned no response body")
        return response

    async def disable_service_client(
        self,
        request: DisableServiceClientRequest,
        *,
        idempotency_key: str | None = None,
    ) -> DisableServiceClientResponse:
        """
        Disables a service client so it cannot obtain new access tokens.

        The operation is idempotent. Already-issued short-lived access tokens retain their normal
        expiry; disabling prevents subsequent token issuance.

        API operation: POST /api/DisableServiceClient.
        """
        response = await self._client.api.disable_service_client.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS DisableServiceClient returned no response body")
        return response

    async def resend_user_invitation(
        self,
        request: ResendUserInvitationRequest,
        *,
        idempotency_key: str | None = None,
    ) -> None:
        """
        Re-sends an invitation to a pending member in the caller's tenant.

        CAS derives the tenant from the authenticated caller. Tenant roots and users in other
        tenants cannot be targeted through this operation.

        API operation: POST /api/ResendUserInvitation.
        """
        await self._client.api.resend_user_invitation.post(
            request, _idempotency_request_configuration(idempotency_key)
        )

    async def create_role(
        self,
        request: CreateAuthorizationRoleRequest,
        *,
        idempotency_key: str | None = None,
    ) -> CreateAuthorizationRoleResponse:
        """
        Idempotently creates one tenant authorization role.

        Role names are case-sensitive ASCII letters and digits. The role is scoped to the caller's
        tenant; creating an existing role with the same name succeeds and returns `created: false`.

        API operation: POST /api/CreateRole.
        """
        response = await self._client.api.create_role.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS CreateRole returned no response body")
        return response

    async def update_role_description(
        self,
        request: UpdateAuthorizationRoleDescriptionRequest,
        *,
        idempotency_key: str | None = None,
    ) -> UpdateAuthorizationRoleDescriptionResponse:
        """Update a tenant role's optional human-readable description.

        API operation: ``POST /api/UpdateRoleDescription``.
        """
        response = await self._client.api.update_role_description.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS UpdateRoleDescription returned no response body")
        return response

    async def list_roles(
        self, request: ListAuthorizationRolesRequest | None = None
    ) -> ListAuthorizationRolesResponse:
        """
        Lists authorization roles in the caller's tenant.

        Results are ordered by role name. The returned `roleUri` is the stable identifier to use
        when assigning roles or attaching policies.

        API operation: POST /api/ListRoles.
        """
        response = await self._client.api.list_roles.post(
            request or ListAuthorizationRolesRequest()
        )
        if response is None:
            raise RuntimeError("CAS ListRoles returned no response body")
        return response

    async def delete_role(
        self,
        request: DeleteAuthorizationRoleRequest,
        *,
        idempotency_key: str | None = None,
    ) -> DeleteAuthorizationRoleResponse:
        """
        Deletes one unreferenced tenant authorization role. Direct grants, workload bindings, and
        policy attachments must be removed explicitly before deletion; CAS never cascades those
        relationships.

        Remove every direct user, service-client, workload, and policy relationship first. CAS does
        not cascade deletion, which prevents a role from disappearing unexpectedly from an access
        configuration.

        API operation: POST /api/DeleteRole.
        """
        response = await self._client.api.delete_role.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS DeleteRole returned no response body")
        return response

    async def assign_role(
        self,
        request: AssignRoleRequest,
        *,
        idempotency_key: str | None = None,
    ) -> AssignRoleResponse:
        """
        Idempotently assigns one role to a user or service client.

        The assignee and role must belong to the caller's tenant. Repeating the same request does
        not create a second assignment; inspect `created` to tell whether CAS created it on this
        call.

        API operation: POST /api/AssignRole.
        """
        response = await self._client.api.assign_role.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS AssignRole returned no response body")
        return response

    async def remove_role_assignment(
        self,
        request: RemoveRoleAssignmentRequest,
        *,
        idempotency_key: str | None = None,
    ) -> AuthorizationRelationshipRemovedResponse:
        """
        Removes one direct role assignment using its current state token.

        First obtain the assignment with `ListRoleAssignments`, then send its `stateToken`. CAS
        rejects a stale token so an administrator cannot remove a relationship that changed after it
        was displayed.

        API operation: POST /api/RemoveRoleAssignment.
        """
        response = await self._client.api.remove_role_assignment.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS RemoveRoleAssignment returned no response body")
        return response

    async def list_role_assignments(
        self, request: ListRoleAssignmentsRequest | None = None
    ) -> ListRoleAssignmentsResponse:
        """
        Lists direct assignments by exactly one role or assignee filter.

        Provide exactly one of `roleUri` or `assignee`. Use the returned `before` or `after` value
        unchanged to navigate pages; do not send both cursors in one request.

        API operation: POST /api/ListRoleAssignments.
        """
        response = await self._client.api.list_role_assignments.post(
            request or ListRoleAssignmentsRequest()
        )
        if response is None:
            raise RuntimeError("CAS ListRoleAssignments returned no response body")
        return response

    def list_all_role_assignments(
        self, request: ListRoleAssignmentsRequest | None = None
    ) -> AsyncIterator[AuthorizationRoleAssignment]:
        """Iterate across every page of :meth:`list_role_assignments`."""
        return _paginate_after(
            self.list_role_assignments, request or ListRoleAssignmentsRequest()
        )

    async def attach_policy_to_role(
        self,
        request: AttachPolicyToRoleRequest,
        *,
        idempotency_key: str | None = None,
    ) -> AttachPolicyToRoleResponse:
        """
        Compiles and idempotently attaches one tenant- or platform-managed policy to a role.

        A direct attachment makes the policy available whenever the role is evaluated. Repeating the
        same request preserves the existing relationship and returns `created: false`.

        API operation: POST /api/AttachPolicyToRole.
        """
        response = await self._client.api.attach_policy_to_role.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS AttachPolicyToRole returned no response body")
        return response

    async def detach_policy_from_role(
        self,
        request: DetachPolicyFromRoleRequest,
        *,
        idempotency_key: str | None = None,
    ) -> AuthorizationRelationshipRemovedResponse:
        """
        Detaches one policy from one role using the relationship state token.

        Get the attachment first with `ListPolicyAttachments` or `ListRolePolicies`, then provide
        its `stateToken`. This protects against deleting a relationship that changed concurrently.

        API operation: POST /api/DetachPolicyFromRole.
        """
        response = await self._client.api.detach_policy_from_role.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS DetachPolicyFromRole returned no response body")
        return response

    async def list_policy_attachments(
        self, request: ListPolicyAttachmentsRequest
    ) -> ListPolicyAttachmentsResponse:
        """
        Lists roles to which one policy is directly attached.

        The response contains the direct policy-to-role relationships, not the users or service
        clients that inherit access through those roles. Use the returned cursors for paging.

        API operation: POST /api/ListPolicyAttachments.
        """
        response = await self._client.api.list_policy_attachments.post(request)
        if response is None:
            raise RuntimeError("CAS ListPolicyAttachments returned no response body")
        return response

    def list_all_policy_attachments(
        self, request: ListPolicyAttachmentsRequest
    ) -> AsyncIterator[AuthorizationPolicyAttachment]:
        """Iterate across every page of :meth:`list_policy_attachments`."""
        return _paginate_after(self.list_policy_attachments, request)

    async def list_role_policies(
        self, request: ListRolePoliciesRequest
    ) -> ListPolicyAttachmentsResponse:
        """
        Lists tenant- and platform-managed policies directly attached to one role.

        This returns only direct attachments. A policy inherited by another mechanism is not
        included. Use the returned cursors for paging.

        API operation: POST /api/ListRolePolicies.
        """
        response = await self._client.api.list_role_policies.post(request)
        if response is None:
            raise RuntimeError("CAS ListRolePolicies returned no response body")
        return response

    def list_all_role_policies(
        self, request: ListRolePoliciesRequest
    ) -> AsyncIterator[AuthorizationPolicyAttachment]:
        """Iterate across every page of :meth:`list_role_policies`."""
        return _paginate_after(self.list_role_policies, request)

    async def list_policies(
        self, request: ListPoliciesRequest | None = None
    ) -> ListPoliciesResponse:
        """List policies available to the caller's tenant.

        Send one returned cursor at a time to page through tenant- and platform-managed policies.

        API operation: POST /api/ListPolicies.
        """
        response = await self._client.api.list_policies.post(request or ListPoliciesRequest())
        if response is None:
            raise RuntimeError("CAS ListPolicies returned no response body")
        return response

    def list_all_policies(
        self, request: ListPoliciesRequest | None = None
    ) -> AsyncIterator[AuthorizationPolicySummary]:
        """Iterate across every page of :meth:`list_policies`."""
        return _paginate_after(self.list_policies, request or ListPoliciesRequest())

    async def get_policy(self, request: GetPolicyRequest) -> GetPolicyResponse:
        """Get one policy's content without its role attachments.

        Use the returned ``contentStateToken`` when updating or deleting the policy.

        API operation: POST /api/GetPolicy.
        """
        response = await self._client.api.get_policy.post(request)
        if response is None:
            raise RuntimeError("CAS GetPolicy returned no response body")
        return response

    async def publish_policy(
        self,
        request: PublishPolicyRequest,
        *,
        idempotency_key: str | None = None,
    ) -> PublishPolicyResponse:
        """Publish a policy in the caller's tenant.

        API operation: ``POST /api/PublishPolicy``.
        """
        response = await self._client.api.publish_policy.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS PublishPolicy returned no response body")
        return response

    async def update_policy(
        self,
        request: UpdatePolicyRequest,
        *,
        idempotency_key: str | None = None,
    ) -> UpdatePolicyResponse:
        """Update a policy in the caller's tenant.

        API operation: ``POST /api/UpdatePolicy``.
        """
        response = await self._client.api.update_policy.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS UpdatePolicy returned no response body")
        return response

    async def delete_policy(
        self,
        request: DeletePolicyRequest,
        *,
        idempotency_key: str | None = None,
    ) -> DeletePolicyResponse:
        """Delete a policy in the caller's tenant.

        API operation: ``POST /api/DeletePolicy``.
        """
        response = await self._client.api.delete_policy.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS DeletePolicy returned no response body")
        return response

    async def update_profile(
        self,
        request: UpdateProfileRequest,
        *,
        idempotency_key: str | None = None,
    ) -> UpdateProfileResponse:
        """Update the authenticated user's profile.

        API operation: ``POST /account/profile``.
        """
        response = await self._client.account.profile.post(
            request, _idempotency_request_configuration(idempotency_key)
        )
        if response is None:
            raise RuntimeError("CAS UpdateProfile returned no response body")
        return response

    async def list_my_tenants(self) -> ListMyTenantsResponse:
        """List the tenants the signed-in person can use, by display name.

        The person comes from the access token: every tenant where their account's user is
        active and the tenant is active is listed, with whether they own it. Switching to one
        is a new authorization request naming that tenant, which CAS checks again.

        API operation: ``POST /api/ListMyTenants``.
        """
        response = await self._client.api.list_my_tenants.post(ListMyTenantsRequest())
        if response is None:
            raise RuntimeError("CAS ListMyTenants returned no response body")
        return response

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http_client.aclose()

    async def __aenter__(self) -> CasClient:
        return self

    async def __aexit__(self, *args: object) -> None:
        await self.aclose()


__all__ = [
    "AddServiceClientKeyRequest",
    "AddServiceClientKeyResponse",
    "AssignRoleRequest",
    "AssignRoleResponse",
    "AssumeS3RoleRequest",
    "AssumeS3RoleResponse",
    "resolve_assume_s3_role_base_url",
    "AttachPolicyToRoleRequest",
    "AttachPolicyToRoleResponse",
    "AuthorizationRelationshipRemovedResponse",
    "CasClient",
    "ChangeConfirmationResponse",
    "ConfirmChangeRequest",
    "CreateAuthorizationRoleRequest",
    "CreateAuthorizationRoleResponse",
    "CreateServiceClientRequest",
    "CreateServiceClientResponse",
    "CreateUserRequest",
    "CreateUserResponse",
    "DeleteAuthorizationRoleRequest",
    "DeleteAuthorizationRoleResponse",
    "DeletePolicyRequest",
    "DeletePolicyResponse",
    "DetachPolicyFromRoleRequest",
    "DirectoryLinkRequest",
    "DisableServiceClientRequest",
    "DisableServiceClientResponse",
    "GetPolicyRequest",
    "GetPolicyResponse",
    "LeaveOrganizationRequest",
    "ListAuthorizationRolesRequest",
    "ListAuthorizationRolesResponse",
    "ListDirectoryLinksRequest",
    "ListDirectoryLinksResponse",
    "ListMyTenantsResponse",
    "ListPoliciesRequest",
    "ListPoliciesResponse",
    "ListPolicyAttachmentsRequest",
    "ListPolicyAttachmentsResponse",
    "ListRoleAssignmentsRequest",
    "ListRoleAssignmentsResponse",
    "ListRolePoliciesRequest",
    "ListS3RolesResponse",
    "ListServiceClientsResponse",
    "ListUsersRequest",
    "ListUsersResponse",
    "PublishPolicyRequest",
    "PublishPolicyResponse",
    "RemoveRoleAssignmentRequest",
    "RemoveServiceClientKeyRequest",
    "RemoveServiceClientKeyResponse",
    "RemoveUserRequest",
    "ResendUserInvitationRequest",
    "SendChangeCodeRequest",
    "SetTenantDeviceSignInRequest",
    "SuspendUserRequest",
    "SuspendUserResponse",
    "TenantOwnerChangeRequest",
    "UnsuspendUserRequest",
    "UnsuspendUserResponse",
    "UpdateAuthorizationRoleDescriptionRequest",
    "UpdateAuthorizationRoleDescriptionResponse",
    "UpdatePolicyRequest",
    "UpdatePolicyResponse",
    "UpdateProfileRequest",
    "UpdateProfileResponse",
]
