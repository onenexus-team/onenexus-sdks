from __future__ import annotations

import base64
import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from uuid import UUID

import httpx
import pytest
from onenexus_sdk_core import AccessToken, ClientContext, RetryConfig, TokenGrantCredentials

from onenexus_cas_client import (
    AddServiceClientKeyRequest,
    AssignRoleRequest,
    AttachPolicyToRoleRequest,
    CasClient,
    ConfirmChangeRequest,
    CreateAuthorizationRoleRequest,
    CreateServiceClientRequest,
    DeleteAuthorizationRoleRequest,
    DeletePolicyRequest,
    DetachPolicyFromRoleRequest,
    DirectoryLinkRequest,
    GetPolicyRequest,
    LeaveOrganizationRequest,
    ListDirectoryLinksRequest,
    ListPoliciesRequest,
    ListPolicyAttachmentsRequest,
    ListRoleAssignmentsRequest,
    ListRolePoliciesRequest,
    ListUsersRequest,
    PublishPolicyRequest,
    RemoveRoleAssignmentRequest,
    RemoveServiceClientKeyRequest,
    RemoveUserRequest,
    ResendUserInvitationRequest,
    SendChangeCodeRequest,
    SetTenantDeviceSignInRequest,
    SuspendUserRequest,
    SuspendUserResponse,
    TenantOwnerChangeRequest,
    UnsuspendUserRequest,
    UnsuspendUserResponse,
    UpdateAuthorizationRoleDescriptionRequest,
    UpdatePolicyRequest,
    UpdateProfileRequest,
    UserLifecycleState,
    resolve_assume_s3_role_base_url,
)
from onenexus_cas_client.generated.models.assume_s3_role_request import AssumeS3RoleRequest
from onenexus_cas_client.generated.models.authorization_assignee import AuthorizationAssignee
from onenexus_cas_client.generated.models.authorization_assignee_kind import (
    AuthorizationAssigneeKind,
)
from onenexus_cas_client.generated.models.authorization_policy_kind import AuthorizationPolicyKind
from onenexus_cas_client.generated.models.authorization_policy_reference import (
    AuthorizationPolicyReference,
)
from onenexus_cas_client.generated.models.create_user_request import CreateUserRequest
from onenexus_cas_client.generated.models.disable_service_client_request import (
    DisableServiceClientRequest,
)
from onenexus_cas_client.generated.models.json_element import JsonElement

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[a-zA-Z0-9_.-]{16,128}$")


class RotatingCredentials:
    def __init__(self, *tokens: AccessToken) -> None:
        self._tokens = tokens
        self.resolve_calls = 0

    async def resolve(self, context: ClientContext) -> AccessToken:
        return self._next_token()

    def resolve_sync(self, context: ClientContext) -> AccessToken:
        return self._next_token()

    def _next_token(self) -> AccessToken:
        index = min(self.resolve_calls, len(self._tokens) - 1)
        self.resolve_calls += 1
        return self._tokens[index]


def _credentials(access_token: str = "at-test") -> TokenGrantCredentials:
    return TokenGrantCredentials(
        token=AccessToken(access_token, datetime(2030, 1, 1, tzinfo=UTC)),
    )


def _client(
    handler: httpx.MockTransport | httpx.AsyncBaseTransport,
    *,
    base_url: str = "https://auth.test",
    access_token: str = "at-test",
) -> CasClient:
    http = httpx.AsyncClient(transport=handler, base_url=base_url)
    return CasClient(
        base_url=base_url,
        credentials=_credentials(access_token),
        http_client=http,
    )


def _unsigned_access_token(issuer: str) -> str:
    def encode(value: dict[str, str]) -> str:
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    return f"{encode({'alg': 'ES256'})}.{encode({'iss': issuer})}.signature"


async def test_create_user_routes_through_kiota_adapter() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["auth"] = request.headers.get("authorization")
        captured["idempotency_key"] = request.headers.get("x-nx1-idempotency-key")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "user": {
                    "userId": "0193fabc-1234-7def-abcd-1234567890ab",
                    "userUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
                    "tenantId": "0193fabc-1234-7def-abcd-1234567890ac",
                    "email": "a@b.c",
                    "displayName": "A B",
                    "emailConfirmed": False,
                    "createdAt": "2026-05-13T10:00:00Z",
                },
            },
            headers={"content-type": "application/json"},
        )

    async with _client(httpx.MockTransport(handler)) as cas:
        result = await cas.create_user(
            CreateUserRequest(
                email="a@b.c",
                display_name="A B",
            )
        )

    assert captured["path"] == "/api/CreateUser"
    assert captured["auth"] == "Bearer at-test"
    assert isinstance(captured["idempotency_key"], str)
    assert IDEMPOTENCY_KEY_PATTERN.fullmatch(captured["idempotency_key"])
    assert captured["body"] == {
        "email": "a@b.c",
        "displayName": "A B",
    }
    assert result.user.email == "a@b.c"
    assert str(result.user.user_id) == "0193fabc-1234-7def-abcd-1234567890ab"


def test_strict_models_require_openapi_required_fields() -> None:
    with pytest.raises(TypeError, match="missing 2 required keyword-only arguments"):
        CreateUserRequest()  # type: ignore[call-arg]

    request = CreateUserRequest(email="a@b.c", display_name="A B")
    assert request.email == "a@b.c"
    assert request.display_name == "A B"


async def test_list_users_serializes_query_and_parses_lifecycle_status() -> None:
    captured: dict[str, object] = {}
    user_id = "0193fabc-1234-7def-abcd-1234567890ab"

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "items": [{
                    "userId": user_id,
                    "userUri": f"onenexus:user/{user_id}",
                    "email": "an.nguyen@acme.test",
                    "displayName": "Nguyễn Văn An",
                    "kind": "Member",
                    "emailConfirmed": True,
                    "managedDomain": "acme.test",
                    "status": "Suspended",
                    "createdAt": "2026-05-13T10:00:00Z",
                }],
                "before": user_id,
                "after": None,
            },
        )

    async with _client(httpx.MockTransport(handler)) as cas:
        result = await cas.list_users(
            ListUsersRequest(query="nguyễn an", limit=20, after=user_id)
        )

    assert captured["path"] == "/api/ListUsers"
    assert captured["body"] == {"query": "nguyễn an", "limit": 20, "after": user_id}
    assert result.items is not None
    assert len(result.items) == 1
    assert result.items[0].status is UserLifecycleState.Suspended
    assert result.items[0].display_name == "Nguyễn Văn An"
    assert result.items[0].managed_domain == "acme.test"
    assert result.before == user_id
    assert result.after is None


@pytest.mark.parametrize(
    ("operation", "status"),
    [
        ("SuspendUser", UserLifecycleState.Suspended),
        ("UnsuspendUser", UserLifecycleState.Active),
    ],
)
async def test_user_lifecycle_methods_route_through_kiota(
    operation: str, status: UserLifecycleState
) -> None:
    captured: list[httpx.Request] = []
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"userId": str(user_id), "status": status.value})

    result: SuspendUserResponse | UnsuspendUserResponse
    async with _client(httpx.MockTransport(handler)) as cas:
        if operation == "SuspendUser":
            result = await cas.suspend_user(SuspendUserRequest(user_id=user_id))
            assert isinstance(result, SuspendUserResponse)
        else:
            result = await cas.unsuspend_user(UnsuspendUserRequest(user_id=user_id))
            assert isinstance(result, UnsuspendUserResponse)

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert request.url.path == f"/api/{operation}"
    assert request.headers["authorization"] == "Bearer at-test"
    assert request.headers["content-type"] == "application/json"
    assert IDEMPOTENCY_KEY_PATTERN.fullmatch(request.headers["x-nx1-idempotency-key"])
    assert json.loads(request.content) == {"userId": str(user_id)}
    assert result.user_id == user_id
    assert result.status is status


async def test_remove_user_and_list_my_tenants_route_through_kiota() -> None:
    captured: list[httpx.Request] = []
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")
    tenant_id = "0193fabc-1234-7def-abcd-1234567890a1"

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path == "/api/RemoveUser":
            return httpx.Response(204)
        return httpx.Response(
            200,
            json={"tenants": [{"tenantId": tenant_id, "displayName": "Acme", "isOwner": True}]},
        )

    async with _client(httpx.MockTransport(handler)) as cas:
        removed = await cas.remove_user(RemoveUserRequest(user_id=user_id))
        tenants = await cas.list_my_tenants()

    assert removed is None
    remove, listing = captured
    assert remove.url.path == "/api/RemoveUser"
    assert remove.headers["authorization"] == "Bearer at-test"
    assert IDEMPOTENCY_KEY_PATTERN.fullmatch(remove.headers["x-nx1-idempotency-key"])
    assert json.loads(remove.content) == {"userId": str(user_id)}
    assert listing.url.path == "/api/ListMyTenants"
    assert json.loads(listing.content) == {}
    assert tenants.tenants is not None
    assert [(str(t.tenant_id), t.display_name, t.is_owner) for t in tenants.tenants] == [
        (tenant_id, "Acme", True)
    ]


async def test_owner_change_methods_route_through_kiota() -> None:
    captured: list[tuple[str, object]] = []
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")
    change_id = UUID("0193fabc-1234-7def-abcd-1234567890ae")
    change = {
        "changeId": str(change_id),
        "description": "Make Bob an owner of Acme?",
        "expiresAt": "2026-12-02T10:10:00Z",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.url.path, json.loads(request.content)))
        if request.url.path in ("/api/SendChangeCode", "/api/ConfirmChange"):
            return httpx.Response(204)
        return httpx.Response(200, json=change)

    async with _client(httpx.MockTransport(handler)) as cas:
        added = await cas.add_tenant_owner(TenantOwnerChangeRequest(user_id=user_id))
        removed = await cas.remove_tenant_owner(TenantOwnerChangeRequest(user_id=user_id))
        await cas.send_change_code(SendChangeCodeRequest(change_id=change_id))
        await cas.confirm_change(ConfirmChangeRequest(change_id=change_id, code="035790"))

    assert added.change_id == removed.change_id == change_id
    assert added.description == "Make Bob an owner of Acme?"
    assert captured == [
        ("/api/AddTenantOwner", {"userId": str(user_id)}),
        ("/api/RemoveTenantOwner", {"userId": str(user_id)}),
        ("/api/SendChangeCode", {"changeId": str(change_id)}),
        ("/api/ConfirmChange", {"changeId": str(change_id), "code": "035790"}),
    ]


async def test_company_sign_in_methods_route_through_kiota() -> None:
    captured: list[tuple[str, object, str | None]] = []
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890b1")
    change_id = UUID("0193fabc-1234-7def-abcd-1234567890b0")
    organization_id = UUID("0193fabc-1234-7def-abcd-1234567890b2")
    identity = f"microsoft:3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01:{user_id}"
    continue_at = f"https://auth.test/t/confirm-change/{change_id}"
    change = {
        "changeId": str(change_id),
        "description": "Take Acme Prod out of the organization Acme?",
        "expiresAt": "2026-12-03T10:10:00Z",
        "passkeyRequest": None,
        "continueAt": continue_at,
    }
    links = {
        "organization": {
            "id": str(organization_id),
            "name": "Acme",
            "directory": {
                "provider": "microsoft",
                "id": "3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01",
                "name": "acme.example",
            },
            "canManage": True,
        },
        "ownersManagedElsewhere": True,
        "deviceSignIn": {
            "available": True,
            "enabled": False,
        },
        "items": [
            {
                "userId": str(user_id),
                "displayName": "Bob Tran",
                "email": "bob@acme.example",
                "kind": "Member",
                "status": "Active",
                "identity": identity,
                "directoryAddress": "bob@acme.example",
                "pinnedAt": "2026-12-03T09:00:00Z",
            }
        ],
        "after": "cursor-2",
        "before": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.url.path,
                json.loads(request.content),
                request.headers.get("X-Nx1-Idempotency-Key"),
            )
        )
        if request.url.path == "/api/ListDirectoryLinks":
            return httpx.Response(200, json=links)
        return httpx.Response(200, json=change)

    link = DirectoryLinkRequest(user_id=user_id, identity=identity)
    async with _client(httpx.MockTransport(handler)) as cas:
        changes = [
            await cas.set_tenant_device_sign_in(SetTenantDeviceSignInRequest(enabled=True)),
            await cas.leave_organization(LeaveOrganizationRequest(organization_id=organization_id)),
            await cas.approve_directory_link(link),
            await cas.reject_directory_link(link),
            await cas.clear_directory_pin(link),
        ]
        listed = await cas.list_directory_links(ListDirectoryLinksRequest(limit=50))

    assert [c.continue_at for c in changes] == [continue_at] * 5
    assert listed.organization is not None
    assert listed.organization.id == organization_id
    assert listed.organization.directory is not None
    assert listed.organization.directory.id == "3c9a4f6e-1b2d-4e8a-9f70-5d6c7b8a9e01"
    assert listed.organization.can_manage is True
    assert listed.owners_managed_elsewhere is True
    assert listed.device_sign_in.available is True
    assert listed.device_sign_in.enabled is False
    assert [(i.user_id, i.identity, i.pinned_at) for i in listed.items] == [
        (user_id, identity, datetime(2026, 12, 3, 9, 0, tzinfo=UTC))
    ]
    assert listed.after == "cursor-2"
    link_body = {"identity": identity, "userId": str(user_id)}
    assert [(path, body) for path, body, _ in captured] == [
        ("/api/SetTenantDeviceSignIn", {"enabled": True}),
        ("/api/LeaveOrganization", {"organizationId": str(organization_id)}),
        ("/api/ApproveDirectoryLink", link_body),
        ("/api/RejectDirectoryLink", link_body),
        ("/api/ClearDirectoryPin", link_body),
        ("/api/ListDirectoryLinks", {"limit": 50}),
    ]
    # Every change carries its own key; the read carries none.
    keys = [key for _, _, key in captured]
    assert all(key is not None and IDEMPOTENCY_KEY_PATTERN.match(key) for key in keys[:5])
    assert len(set(keys[:5])) == 5
    assert keys[5] is None


@pytest.mark.parametrize("operation", ["SuspendUser", "UnsuspendUser"])
async def test_user_lifecycle_methods_reject_missing_response_body(operation: str) -> None:
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")
    async with _client(httpx.MockTransport(lambda _: httpx.Response(204))) as cas:
        with pytest.raises(RuntimeError, match=f"CAS {operation} returned no response body"):
            if operation == "SuspendUser":
                await cas.suspend_user(SuspendUserRequest(user_id=user_id))
            else:
                await cas.unsuspend_user(UnsuspendUserRequest(user_id=user_id))


@pytest.mark.parametrize("inject_http", [False, True])
async def test_cas_client_observes_server_date_and_preserves_http_hooks(
    monkeypatch: pytest.MonkeyPatch, inject_http: bool
) -> None:
    context = ClientContext()
    server_time = (datetime.now(UTC) + timedelta(minutes=5)).replace(microsecond=0)
    observed_statuses: list[int] = []

    async def existing_hook(response: httpx.Response) -> None:
        observed_statuses.append(response.status_code)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"users": []},
            headers={"Date": format_datetime(server_time, usegmt=True)},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        event_hooks={"response": [existing_hook]},
    ) as http:
        if not inject_http:
            def create_http(*, base_url: str, **_kwargs: object) -> httpx.AsyncClient:
                assert base_url == "https://auth.test"
                return http

            monkeypatch.setattr("onenexus_cas_client.client.httpx.AsyncClient", create_http)

        async with CasClient(
            base_url="https://auth.test",
            credentials=_credentials(),
            context=context,
            http_client=http if inject_http else None,
        ) as cas:
            await cas.list_users()

        assert http.is_closed is (not inject_http)

    assert observed_statuses == [200]
    assert abs((context.clock.server_now() - server_time).total_seconds()) < 5


async def test_assume_s3_role_parses_kiota_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "accessKeyId": "AKIA",
                "secretAccessKey": "secret",
                "sessionToken": "token",
                "expiration": "2026-05-13T11:00:00Z",
            },
            headers={"content-type": "application/json"},
        )

    async with _client(httpx.MockTransport(handler)) as cas:
        result = await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))

    assert result.access_key_id == "AKIA"
    assert result.session_token == "token"


async def test_assume_s3_role_routes_global_token_to_global_issuer() -> None:
    requests: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(
            200,
            json={
                "accessKeyId": "AKIA",
                "secretAccessKey": "secret",
                "sessionToken": "token",
                "expiration": "2026-05-13T11:00:00Z",
            },
            headers={"content-type": "application/json"},
        )

    access_token = _unsigned_access_token("https://auth.onenexus.test")
    async with _client(
        httpx.MockTransport(handler),
        base_url="https://auth.onenexus.test",
        access_token=access_token,
    ) as cas:
        await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))

    assert requests == [
        ("https://auth.onenexus.test/api/AssumeS3Role", f"Bearer {access_token}")
    ]


async def test_assume_s3_role_uses_one_token_for_routing_and_authorization() -> None:
    requests: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(
            200,
            json={
                "accessKeyId": "AKIA",
                "secretAccessKey": "secret",
                "sessionToken": "token",
                "expiration": "2026-05-13T11:00:00Z",
            },
            headers={"content-type": "application/json"},
        )

    regional_access_token = _unsigned_access_token("https://auth.ric1.onenexus.test")
    global_access_token = _unsigned_access_token("https://auth.onenexus.test")
    credentials = RotatingCredentials(
        AccessToken(regional_access_token, datetime(2030, 1, 1, tzinfo=UTC)),
        AccessToken(global_access_token, datetime(2030, 1, 1, tzinfo=UTC)),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://auth.onenexus.test",
    ) as http_client:
        async with CasClient(
            base_url="https://auth.onenexus.test",
            credentials=credentials,
            http_client=http_client,
        ) as cas:
            await cas.assume_s3_role(AssumeS3RoleRequest(role_name="reader"))

    assert credentials.resolve_calls == 1
    assert requests == [
        (
            "https://auth.ric1.onenexus.test/api/AssumeS3Role",
            f"Bearer {regional_access_token}",
        )
    ]


def test_assume_s3_role_requires_global_auth_base_url() -> None:
    with pytest.raises(ValueError, match=r"global auth\.<domain> endpoint"):
        resolve_assume_s3_role_base_url("https://cas.onenexus.test", "opaque-token")


def test_assume_s3_role_rejects_regional_configured_base_for_global_token() -> None:
    access_token = _unsigned_access_token("https://auth.onenexus.test")

    with pytest.raises(ValueError, match=r"global auth\.<domain> endpoint"):
        resolve_assume_s3_role_base_url(
            "https://auth.ric1.onenexus.test",
            access_token,
        )


def test_assume_s3_role_rejects_issuer_outside_configured_root_domain() -> None:
    access_token = _unsigned_access_token("https://auth.ric1.attacker.test")

    with pytest.raises(ValueError, match="not trusted"):
        resolve_assume_s3_role_base_url(
            "https://auth.onenexus.test",
            access_token,
        )


async def test_authorization_and_user_list_methods_route_through_kiota() -> None:
    captured_paths: list[str] = []
    captured_bodies: dict[str, object] = {}
    captured_idempotency_keys: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_paths.append(request.url.path)
        captured_bodies[request.url.path] = json.loads(request.content)
        idempotency_key = request.headers.get("x-nx1-idempotency-key")
        if idempotency_key is not None:
            captured_idempotency_keys.append((request.url.path, idempotency_key))
        return httpx.Response(
            200,
            json={},
            headers={"content-type": "application/json"},
        )

    role_uri = "onenexus:role/Reader"
    assignee = AuthorizationAssignee(
        kind=AuthorizationAssigneeKind.User,
        uri="onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
    )
    policy_ref = AuthorizationPolicyReference(
        kind=AuthorizationPolicyKind.TenantManaged,
        name="object-reader",
    )

    async with _client(httpx.MockTransport(handler)) as cas:
        await cas.list_users()
        await cas.create_role(CreateAuthorizationRoleRequest(name="Reader"))
        await cas.update_role_description(
            UpdateAuthorizationRoleDescriptionRequest(
                role_uri=role_uri,
                description="Read-only access",
            )
        )
        await cas.list_roles()
        await cas.delete_role(DeleteAuthorizationRoleRequest(role_uri=role_uri))
        await cas.assign_role(AssignRoleRequest(role_uri=role_uri, assignee=assignee))
        await cas.remove_role_assignment(
            RemoveRoleAssignmentRequest(
                role_uri=role_uri,
                assignee=assignee,
                expected_state_token="state-1",
            )
        )
        await cas.list_role_assignments(
            ListRoleAssignmentsRequest(role_uri=role_uri, limit=25)
        )
        await cas.attach_policy_to_role(
            AttachPolicyToRoleRequest(policy=policy_ref, role_uri=role_uri)
        )
        await cas.detach_policy_from_role(
            DetachPolicyFromRoleRequest(
                policy=policy_ref,
                role_uri=role_uri,
                expected_state_token="state-2",
            )
        )
        await cas.list_policy_attachments(ListPolicyAttachmentsRequest(policy=policy_ref))
        await cas.list_role_policies(ListRolePoliciesRequest(role_uri=role_uri))

    assert captured_paths == [
        "/api/ListUsers",
        "/api/CreateRole",
        "/api/UpdateRoleDescription",
        "/api/ListRoles",
        "/api/DeleteRole",
        "/api/AssignRole",
        "/api/RemoveRoleAssignment",
        "/api/ListRoleAssignments",
        "/api/AttachPolicyToRole",
        "/api/DetachPolicyFromRole",
        "/api/ListPolicyAttachments",
        "/api/ListRolePolicies",
    ]
    assert [path for path, _ in captured_idempotency_keys] == [
        "/api/CreateRole",
        "/api/UpdateRoleDescription",
        "/api/DeleteRole",
        "/api/AssignRole",
        "/api/RemoveRoleAssignment",
        "/api/AttachPolicyToRole",
        "/api/DetachPolicyFromRole",
    ]
    assert captured_bodies["/api/ListRoleAssignments"] == {
        "limit": 25,
        "roleUri": role_uri,
    }
    assert all(
        IDEMPOTENCY_KEY_PATTERN.fullmatch(key) for _, key in captured_idempotency_keys
    )


async def test_policy_read_methods_route_through_kiota() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured[request.url.path] = json.loads(request.content)
        if request.url.path == "/api/ListPolicies":
            return httpx.Response(
                200,
                json={"items": [{"name": "reader"}]},
                headers={"content-type": "application/json"},
            )
        if request.url.path == "/api/GetPolicy":
            return httpx.Response(
                200,
                json={"policy": {"name": "reader"}},
                headers={"content-type": "application/json"},
            )
        raise AssertionError(f"unexpected request: {request.url.path}")

    async with _client(httpx.MockTransport(handler)) as cas:
        policies = await cas.list_policies(ListPoliciesRequest(limit=25))
        policy = await cas.get_policy(
            GetPolicyRequest(kind=AuthorizationPolicyKind.TenantManaged, name="reader")
        )

    assert captured == {
        "/api/ListPolicies": {"limit": 25},
        "/api/GetPolicy": {"kind": "TenantManaged", "name": "reader"},
    }
    assert policies.items is not None
    assert policies.items[0].name == "reader"
    assert policy.policy is not None
    assert policy.policy.name == "reader"


async def test_service_client_key_management_and_invitation_resend_route_through_kiota() -> None:
    captured: list[tuple[str, dict[str, object], str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.url.path,
                json.loads(request.content),
                request.headers.get("x-nx1-idempotency-key"),
            )
        )
        if request.url.path == "/api/ResendUserInvitation":
            return httpx.Response(204)
        return httpx.Response(
            200,
            json={"serviceClient": {}},
            headers={"content-type": "application/json"},
        )

    service_client_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")
    async with _client(httpx.MockTransport(handler)) as cas:
        await cas.create_service_client(
            CreateServiceClientRequest(display_name="worker", public_jwk="{}")
        )
        await cas.add_service_client_key(
            AddServiceClientKeyRequest(service_client_id=service_client_id, public_jwk="{}")
        )
        await cas.remove_service_client_key(
            RemoveServiceClientKeyRequest(service_client_id=service_client_id, kid="key-1")
        )
        await cas.disable_service_client(
            DisableServiceClientRequest(service_client_id=service_client_id)
        )
        await cas.resend_user_invitation(
            ResendUserInvitationRequest(
                user_id=UUID("0193fabc-1234-7def-abcd-1234567890ac")
            )
        )

    assert [(path, body) for path, body, _ in captured] == [
        ("/api/CreateServiceClient", {"displayName": "worker", "publicJwk": "{}"}),
        (
            "/api/AddServiceClientKey",
            {"publicJwk": "{}", "serviceClientId": str(service_client_id)},
        ),
        (
            "/api/RemoveServiceClientKey",
            {"serviceClientId": str(service_client_id), "kid": "key-1"},
        ),
        ("/api/DisableServiceClient", {"serviceClientId": str(service_client_id)}),
        (
            "/api/ResendUserInvitation",
            {"userId": "0193fabc-1234-7def-abcd-1234567890ac"},
        ),
    ]
    assert all(
        key is not None and IDEMPOTENCY_KEY_PATTERN.fullmatch(key)
        for _, _, key in captured
    )


async def test_policy_and_profile_methods_route_through_kiota() -> None:
    captured: list[tuple[str, dict[str, object], str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.url.path,
                json.loads(request.content),
                request.headers.get("x-nx1-idempotency-key"),
            )
        )
        response = {"displayName": "Updated User"} if request.url.path == "/account/profile" else {}
        return httpx.Response(
            200,
            json=response,
            headers={"content-type": "application/json"},
        )

    async with _client(httpx.MockTransport(handler)) as cas:
        await cas.publish_policy(
            PublishPolicyRequest(name="object-reader", document=JsonElement())
        )
        await cas.update_policy(
            UpdatePolicyRequest(
                name="object-reader",
                document=JsonElement(),
                expected_content_state_token="state-1",
            )
        )
        await cas.delete_policy(
            DeletePolicyRequest(
                name="object-reader",
                expected_content_state_token="state-2",
            )
        )
        profile = await cas.update_profile(
            UpdateProfileRequest(
                update_mask=["displayName"],
                display_name="Updated User",
            )
        )

    assert [path for path, _, _ in captured] == [
        "/api/PublishPolicy",
        "/api/UpdatePolicy",
        "/api/DeletePolicy",
        "/account/profile",
    ]
    assert captured[-1][1] == {
        "displayName": "Updated User",
        "updateMask": ["displayName"],
    }
    assert all(
        key is not None and IDEMPOTENCY_KEY_PATTERN.fullmatch(key)
        for _, _, key in captured
    )
    assert profile.display_name == "Updated User"


@pytest.mark.parametrize("operation", ["CreateUser", "SuspendUser", "UnsuspendUser", "RemoveUser"])
@pytest.mark.parametrize("retry_status", [429, 503, 504])
async def test_idempotency_key_is_reused_when_kiota_retries(
    monkeypatch: pytest.MonkeyPatch, operation: str, retry_status: int
) -> None:
    attempts: list[str] = []
    uuid_calls = 0
    user_id = UUID("0193fabc-1234-7def-abcd-1234567890ab")
    expected_body = (
        {"email": "a@b.c", "displayName": "A B"}
        if operation == "CreateUser" else {"userId": str(user_id)}
    )

    def fake_uuid4() -> UUID:
        nonlocal uuid_calls
        uuid_calls += 1
        return UUID(int=uuid_calls)

    async def skip_retry_delay(_: float) -> None:
        return None

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == f"/api/{operation}"
        body = json.loads(request.content)
        assert body == expected_body
        assert "requestId" not in body
        assert "clientToken" not in body
        attempts.append(request.headers["x-nx1-idempotency-key"])
        if len(attempts) % 2 == 1:
            return httpx.Response(
                retry_status,
                json={"title": "temporarily unavailable"},
                headers={"content-type": "application/problem+json"},
            )
        return httpx.Response(
            200,
            json={},
            headers={"content-type": "application/json"},
        )

    monkeypatch.setattr("onenexus_sdk_core.http.transport.uuid4", fake_uuid4)
    monkeypatch.setattr("onenexus_sdk_core.http.transport.asyncio.sleep", skip_retry_delay)
    retry_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://cas.test",
    )

    async with retry_http:
        cas = CasClient(
            base_url="https://cas.test",
            credentials=_credentials(),
            http_client=retry_http,
            retry=RetryConfig(limit=1, base_delay=timedelta(0)),
        )
        create_request = CreateUserRequest(email="a@b.c", display_name="A B")
        suspend_request = SuspendUserRequest(user_id=user_id)
        unsuspend_request = UnsuspendUserRequest(user_id=user_id)
        remove_request = RemoveUserRequest(user_id=user_id)
        for _ in range(2):
            if operation == "CreateUser":
                await cas.create_user(create_request)
            elif operation == "SuspendUser":
                await cas.suspend_user(suspend_request)
            elif operation == "UnsuspendUser":
                await cas.unsuspend_user(unsuspend_request)
            else:
                await cas.remove_user(remove_request)

    first_key, second_key = UUID(int=1).hex, UUID(int=2).hex
    assert uuid_calls == 2
    assert attempts == [first_key, first_key, second_key, second_key]
    assert first_key != second_key
    assert all(IDEMPOTENCY_KEY_PATTERN.fullmatch(key) for key in attempts)
