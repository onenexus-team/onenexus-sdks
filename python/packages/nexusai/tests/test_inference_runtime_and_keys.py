from __future__ import annotations

import json
from argparse import Namespace
from pathlib import Path
from typing import Any

import pytest
from nexusai import (
    GPUSKU,
    Flavor,
    InferenceKey,
    InferenceRuntimeConfig,
    MintedInferenceKey,
)
from nexusai.cli import build_parser
from nexusai.cli_handlers import (
    handle_create_inference_key,
    handle_update_inference_runtime_config,
)
from nexusai.inference import InferenceClient
from nexusai.platform_catalog import PlatformCatalogClient

OPENAPI = json.loads(
    (Path(__file__).resolve().parents[4] / "specs" / "mlops" / "openapi.json").read_text()
)


class FakeAPI:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def post_model(self, path: str, model: Any, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, body))
        return model

    def post_page(self, path: str, model: Any, body: dict[str, Any] | None = None) -> Any:
        self.calls.append((path, body))
        return model


def _request_fields(operation: str) -> set[str]:
    schema = OPENAPI["paths"][f"/api{operation}"]["post"]["requestBody"]["content"]["application/json"]["schema"]
    name = schema["$ref"].split("/")[-1]
    return set(OPENAPI["components"]["schemas"][name]["properties"])


def test_new_inference_calls_send_only_documented_fields() -> None:
    api = FakeAPI()
    client = InferenceClient(api)  # type: ignore[arg-type]

    client.get_inference_runtime_config("inf-1")
    client.update_inference_runtime_config("inf-1", kv_transport="mooncake", env=None)
    client.resolve_inference_configuration(model_id="m-1", flavor="1x1", runtime="sglang")
    client.get_inference_operation("inf-1", "op-1")
    client.list_inference_revisions("inf-1", page=2)
    client.get_inference_revision("inf-1", "rev-1")
    client.create_inference_key(kind="inference", inference_instance_ids=["inf-1"], ttl_seconds=60)
    client.list_inference_keys(kind="platform")
    client.revoke_inference_key("lk-1")
    client.invoke_inference_endpoint("inf-1", {"messages": []}, api_key="secret")

    for path, body in api.calls:
        assert body is not None
        assert set(body) <= _request_fields(path), path

    assert api.calls[1] == (
        "/v1/Inference/UpdateInferenceRuntimeConfig",
        {"inference_instance_id": "inf-1", "env": None, "kv_transport": "mooncake"},
    )
    assert api.calls[4][1] == {"inference_instance_id": "inf-1", "page": 2}
    assert api.calls[6][1] == {"kind": "inference", "inference_instance_ids": ["inf-1"], "ttl_seconds": 60}
    assert api.calls[9][1] == {"inference_instance_id": "inf-1", "payload": {"messages": []}, "api_key": "secret"}


def test_runtime_config_update_omits_fields_left_out() -> None:
    api = FakeAPI()
    InferenceClient(api).update_inference_runtime_config("inf-1", sgl_router_env={})  # type: ignore[arg-type]
    assert api.calls == [
        ("/v1/Inference/UpdateInferenceRuntimeConfig", {"inference_instance_id": "inf-1", "sgl_router_env": {}})
    ]


def test_list_skus() -> None:
    api = FakeAPI()
    PlatformCatalogClient(api).list_skus(limit=5)  # type: ignore[arg-type]
    assert api.calls == [("/v1/PlatformCatalog/ListSKUs", {"limit": 5})]
    assert {"page", "limit"} == _request_fields("/v1/PlatformCatalog/ListSKUs")


def _response_fields(schema_name: str) -> set[str]:
    return set(OPENAPI["components"]["schemas"][schema_name]["properties"])


@pytest.mark.parametrize(
    ("model", "schema"),
    [
        (InferenceRuntimeConfig, "InferenceRuntimeConfigPublicResponse"),
        (InferenceKey, "InferenceKeyPublicResponse"),
        (MintedInferenceKey, "MintedInferenceKeyPublicResponse"),
        (GPUSKU, "GPUSKUOptionResponse"),
        (Flavor, "FlavorOptionResponse"),
    ],
)
def test_models_match_the_public_contract(model: Any, schema: str) -> None:
    assert set(model.__dataclass_fields__) == _response_fields(schema)


def test_runtime_config_parses_nested_pools() -> None:
    config = InferenceRuntimeConfig.from_dict(
        {
            "inference_instance_id": "inf-1",
            "kv_transport": "mooncake",
            "pd_enabled": True,
            "prefill": {"server_image": "img:1", "env": {"A": "1"}, "additional_args": ["--x"]},
            "decode": None,
            "live_pools": [{"role": "prefill", "image": "img:1", "command": ["python"], "replicas": 2}],
            "unknown_internal_field": "dropped",
        }
    )
    assert config.kv_transport == "mooncake"
    assert config.prefill is not None and config.prefill.env == {"A": "1"}
    assert config.decode is None
    assert config.live_pools[0].replicas == 2


def test_key_parses_scopes_and_hides_the_minted_token() -> None:
    key = InferenceKey.from_dict(
        {
            "lookup_id": "lk-1",
            "kind": "inference",
            "can_revoke": True,
            "scoped_instances": [{"inference_instance_id": "inf-1", "stale": True}],
        }
    )
    assert key.can_revoke is True
    assert key.scoped_instances is not None and key.scoped_instances[0].stale is True
    minted = MintedInferenceKey.from_dict({"lookup_id": "lk-1", "token": "nx-secret"})
    assert "nx-secret" not in repr(minted)


def test_cli_update_runtime_config_maps_json_options() -> None:
    args = build_parser().parse_args(
        [
            "Inference",
            "UpdateInferenceRuntimeConfig",
            "--inference-instance-id",
            "inf-1",
            "--kv-transport",
            "mooncake",
            "--env-json",
            "{}",
            "--sgl-router-additional-args-json",
            "[]",
        ]
    )
    seen: dict[str, Any] = {}

    class Inference:
        def update_inference_runtime_config(self, instance_id: str, **changes: Any) -> str:
            seen.update(instance_id=instance_id, **changes)
            return "ok"

    handle_update_inference_runtime_config(Namespace(inference=Inference()), args)  # type: ignore[arg-type]
    assert seen == {"instance_id": "inf-1", "kv_transport": "mooncake", "env": {}, "sgl_router_additional_args": []}


def test_cli_update_runtime_config_requires_a_change() -> None:
    args = build_parser().parse_args(
        ["Inference", "UpdateInferenceRuntimeConfig", "--inference-instance-id", "inf-1"]
    )
    with pytest.raises(ValueError, match="at least one"):
        handle_update_inference_runtime_config(object(), args)  # type: ignore[arg-type]


def test_cli_create_key_prints_the_token_once() -> None:
    args = build_parser().parse_args(
        ["Inference", "CreateInferenceKey", "--inference-instance-id", "a", "--inference-instance-id", "b"]
    )

    class Inference:
        def create_inference_key(self, **kwargs: Any) -> MintedInferenceKey:
            assert kwargs["inference_instance_ids"] == ["a", "b"]
            return MintedInferenceKey(lookup_id="lk-1", token="nx-secret")

    result = handle_create_inference_key(Namespace(inference=Inference()), args)  # type: ignore[arg-type]
    assert result == {"lookup_id": "lk-1", "token": "nx-secret"}
