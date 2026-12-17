from nexusai.models import TenantWorkspaceActionResult
from nexusai.tenant_workspace import TenantWorkspaceClient


class FakeAPI:
    def __init__(self):
        self.calls = []

    def post_model(self, path, _model, body=None):
        self.calls.append(("POST", path, body))
        return object()

    def post_page(self, path, _model, body=None):
        self.calls.append(("POST", path, body))
        return object()


def test_tenant_workspace_create_uses_pascal_case_endpoint():
    api = FakeAPI()
    client = TenantWorkspaceClient(api)

    client.create_tenant_workspace(
        name="tenant-a",
        model_registry_bucket="models-a",
        datahub_bucket="data-a",
        checkpoint_bucket="checkpoints-a",
        tokenizer_bucket="tokenizers-a",
        extras_data={"team": "ml"},
    )

    assert api.calls == [
        (
            "POST",
            "/v1/TenantWorkspace/CreateTenantWorkspace",
            {
                "name": "tenant-a",
                "model_registry_bucket": "models-a",
                "datahub_bucket": "data-a",
                "checkpoint_bucket": "checkpoints-a",
                "tokenizer_bucket": "tokenizers-a",
                "extras_data": {"team": "ml"},
            },
        )
    ]


def test_tenant_workspace_get_and_list_paths():
    api = FakeAPI()
    client = TenantWorkspaceClient(api)

    client.get_tenant_workspace("workspace-1")
    client.list_tenant_workspaces(name="tenant", limit=20)

    assert api.calls == [
        (
            "POST",
            "/v1/TenantWorkspace/GetTenantWorkspace",
            {"workspace_id": "workspace-1"},
        ),
        (
            "POST",
            "/v1/TenantWorkspace/ListTenantWorkspaces",
            {"limit": 20, "name": "tenant"},
        ),
    ]


class ParsingAPI:
    """Feeds a canned `data` payload through the real model parser."""

    def __init__(self, payload):
        self.payload = payload

    def post_model(self, _path, model, body=None):
        return model.from_dict(self.payload)

    def post_page(self, _path, model, body=None):
        return [model.from_dict(self.payload)]


def test_create_tenant_workspace_returns_accepted_action():
    client = TenantWorkspaceClient(
        ParsingAPI(
            {
                "resource_id": "workspace-1",
                "status": "PROVISIONING",
                "message_code": "WORKSPACE_PROVISIONING",
            }
        )
    )

    result = client.create_tenant_workspace(
        name="tenant-a",
        model_registry_bucket="models-a",
        datahub_bucket="data-a",
        checkpoint_bucket="checkpoints-a",
        tokenizer_bucket="tokenizers-a",
    )

    assert isinstance(result, TenantWorkspaceActionResult)
    assert result.resource_id == "workspace-1"
    assert result.status == "PROVISIONING"


def test_workspace_without_message_code_parses():
    payload = {
        "id": "workspace-1",
        "name": "tenant-a",
        "status": "ACTIVE",
        "num_models": 0,
        "num_model_versions": 0,
        "num_datasets": 0,
        "num_experiments": 0,
        "num_experiment_runs": 0,
        "created_at": "2026-12-17T00:00:00Z",
        "updated_at": "2026-12-17T00:00:00Z",
    }
    client = TenantWorkspaceClient(ParsingAPI(payload))

    assert client.get_tenant_workspace("workspace-1").message_code is None
    assert client.list_tenant_workspaces()[0].message_code is None
