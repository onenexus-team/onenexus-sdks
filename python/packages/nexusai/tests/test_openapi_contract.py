from __future__ import annotations

import ast
import inspect
import json
from dataclasses import fields
from pathlib import Path
from types import ModuleType

from nexusai import models as sdk_models
from nexusai import data_hub, inference, model_registry, platform_catalog
from nexusai import tenant_workspace, training
from nexusai.models import (
    DatasetDetail,
    DatasetSizeResult,
    DatasetSummary,
    ExperimentDetail,
    ExperimentSummary,
    FileItem,
    Flavor,
    InferenceConfiguration,
    InferenceActionResult,
    InferenceEndpoint,
    InferenceInstanceDetail,
    InferenceInstanceSummary,
    InferenceLogsResult,
    InferenceMetricsResult,
    ModelDetail,
    ModelSummary,
    ModelVersionDetail,
    ModelVersionSizeResult,
    ModelVersionSummary,
    RunCheckpoint,
    RunDetail,
    RunMonitoringResult,
    RunSummary,
    RunTokenizer,
    TenantWorkspaceActionResult,
    TenantWorkspaceDetail,
    TenantWorkspaceSummary,
    TrainingConfiguration,
    UploadInstruction,
    ActionResult,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
OPENAPI_PATH = REPOSITORY_ROOT / "specs" / "mlops" / "openapi.json"
PUBLIC_CLIENT_MODULES = (
    tenant_workspace,
    data_hub,
    model_registry,
    training,
    inference,
    platform_catalog,
)
PUBLIC_MODEL_SCHEMAS = {
    TenantWorkspaceSummary: "TenantWorkspaceSummaryResponse",
    TenantWorkspaceActionResult: "TenantWorkspaceActionResponse",
    TenantWorkspaceDetail: "TenantWorkspaceDetailResponse",
    DatasetSummary: "DatasetSummaryResponse",
    DatasetDetail: "DatasetDetailResponse",
    ModelSummary: "ModelSummaryResponse",
    ModelDetail: "ModelDetailResponse",
    ModelVersionSummary: "ModelVersionSummaryResponse",
    ModelVersionDetail: "ModelVersionDetailResponse",
    ExperimentSummary: "ExperimentSummaryResponse",
    ExperimentDetail: "ExperimentDetailResponse",
    RunSummary: "RunSummaryResponse",
    RunDetail: "RunDetailResponse",
    RunCheckpoint: "RunCheckpointPublicResponse",
    RunTokenizer: "RunTokenizerPublicResponse",
    InferenceInstanceSummary: "InferenceInstanceSummaryResponse",
    InferenceInstanceDetail: "InferenceInstanceDetailResponse",
    Flavor: "FlavorOptionResponse",
    TrainingConfiguration: "TrainingConfigurationOptionResponse",
    InferenceConfiguration: "InferenceConfigurationOptionResponse",
    FileItem: "DatasetFileResponse",
    UploadInstruction: "UploadDatasetInstructionResponse",
    ActionResult: "TrainingActionResponse",
    InferenceActionResult: "InferenceActionResponse",
    DatasetSizeResult: "DatasetSizeResponse",
    ModelVersionSizeResult: "ModelVersionSizeResponse",
    RunMonitoringResult: "RunLogsResponse",
    InferenceLogsResult: "InferenceLogsPublicResponse",
    InferenceMetricsResult: "InferenceMetricsPublicResponse",
    InferenceEndpoint: "InferenceEndpointPublicResponse",
}


def _openapi() -> dict:
    return json.loads(OPENAPI_PATH.read_text())


def _literal_rpc_paths(module: ModuleType) -> set[str]:
    source_path = Path(module.__file__ or "")
    tree = ast.parse(source_path.read_text())
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("/v1/")
    }


def test_public_client_rpc_paths_exist_in_committed_openapi() -> None:
    openapi_paths = set(_openapi()["paths"])
    client_paths = {
        f"/api{path}"
        for module in PUBLIC_CLIENT_MODULES
        for path in _literal_rpc_paths(module)
    }
    dynamic_prefixes = {path for path in client_paths if path.endswith("/")}
    exact_paths = client_paths - dynamic_prefixes

    assert client_paths
    assert exact_paths <= openapi_paths
    assert all(
        any(path.startswith(prefix) for path in openapi_paths)
        for prefix in dynamic_prefixes
    )


def test_public_sdk_models_match_backend_schema_fields() -> None:
    schemas = _openapi()["components"]["schemas"]

    for model, schema_name in PUBLIC_MODEL_SCHEMAS.items():
        assert {field.name for field in fields(model)} == set(
            schemas[schema_name]["properties"]
        )


def test_list_inference_instances_filters_match_backend_request() -> None:
    schemas = _openapi()["components"]["schemas"]
    parameters = set(
        inspect.signature(inference.InferenceClient.list_inference_instances).parameters
    )

    assert parameters - {"self"} == set(
        schemas["RpcListInferenceInstancesRequest"]["properties"]
    )


def test_committed_openapi_excludes_internal_contracts() -> None:
    spec = _openapi()
    paths = set(spec["paths"])
    schema_names = set(spec["components"]["schemas"])

    assert not any("/workload/" in path for path in paths)
    assert not any("/protected/" in path for path in paths)
    assert not any(
        marker in schema_name.lower()
        for schema_name in schema_names
        for marker in (
            "execution",
            "uploadsession",
            "checkpointprocess",
            "transfertarget",
        )
    )


def test_create_run_openapi_does_not_expose_internal_storage_paths() -> None:
    properties = _openapi()["components"]["schemas"]["RpcCreateRunRequest"][
        "properties"
    ]

    assert "checkpoint_path" not in properties
    assert "tokenizer_path" not in properties
    assert "output_model" in properties
    assert "output_model_name" not in properties
    assert "output_model_version_name" not in properties

    output_schema = properties["output_model"]["anyOf"][0]
    assert output_schema["discriminator"]["propertyName"] == "type"
    assert {item["$ref"].rsplit("/", 1)[-1] for item in output_schema["oneOf"]} == {
        "NewRunOutputModelRequest",
        "ExistingRunOutputModelRequest",
    }


# Public MLOps RPC routes serialise with response_model_exclude_none=True, so a
# nullable property may be missing from the JSON entirely. Every model the SDK
# parses a response with must accept both the sparsest and the fullest payload.
DYNAMIC_PATH_CALLS = {
    ("inference", "_action"): (
        "InferenceActionResult",
        "post_model",
        (
            "/v1/Inference/StopInferenceInstance",
            "/v1/Inference/RestartInferenceInstance",
            "/v1/Inference/FinalizeInferenceInstance",
        ),
    ),
    ("training", "_run_action"): (
        "ActionResult",
        "post_model",
        ("/v1/Training/StopRun", "/v1/Training/CancelRun"),
    ),
    ("training", "_run_monitoring"): (
        "RunMonitoringResult",
        "post_model",
        ("/v1/Training/GetRunLogs", "/v1/Training/GetRunMetrics"),
    ),
}


def _schemas() -> dict:
    return _openapi()["components"]["schemas"]


def _resolve(schema: dict) -> dict:
    schemas = _schemas()
    while "$ref" in schema:
        schema = schemas[schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def _is_nullable(schema: dict) -> bool:
    options = schema.get("anyOf", []) + schema.get("oneOf", [])
    return schema.get("type") == "null" or any(
        _resolve(option).get("type") == "null" for option in options
    )


def _non_null(schema: dict) -> dict:
    schema = _resolve(schema)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [
                _resolve(option)
                for option in schema[key]
                if _resolve(option).get("type") != "null"
            ]
            return options[0] if options else {"type": "null"}
    if "allOf" in schema:
        return _resolve(schema["allOf"][0])
    return schema


def _sample(schema: dict, *, full: bool, depth: int = 0):
    schema = _non_null(schema)
    if depth > 8:
        return None
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object" or "properties" in schema:
        return {
            name: _sample(prop, full=full, depth=depth + 1)
            for name, prop in schema.get("properties", {}).items()
            if full or not _is_nullable(prop)
        }
    if kind == "array":
        return (
            [_sample(schema.get("items", {}), full=full, depth=depth + 1)]
            if full
            else []
        )
    if kind == "string":
        return "2026-12-17T00:00:00Z" if schema.get("format") == "date-time" else "x"
    if kind == "integer":
        return 1
    if kind == "number":
        return 1.0
    if kind == "boolean":
        return True
    return {}


def _response_item_schema(path: str, method: str) -> dict:
    operation = _openapi()["paths"]["/api" + path]["post"]
    status = next(code for code in operation["responses"] if code.startswith("2"))
    envelope = _resolve(
        operation["responses"][status]["content"]["application/json"]["schema"]
    )
    if method == "post_page":
        return envelope["properties"]["items"]["items"]
    return envelope["properties"]["data"]


def _model_calls() -> list[tuple[str, str, str, str]]:
    calls = []
    for module in PUBLIC_CLIENT_MODULES:
        module_name = module.__name__.rsplit(".", 1)[-1]
        tree = ast.parse(Path(module.__file__ or "").read_text())
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            dynamic = DYNAMIC_PATH_CALLS.get((module_name, function.name))
            if dynamic:
                model_name, method, paths = dynamic
                calls += [
                    (f"{module_name}.{function.name}", path, method, model_name)
                    for path in paths
                ]
                continue
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "_api"
                    and node.func.attr
                    in {"post_model", "post_optional_model", "post_page"}
                ):
                    path_node, model_node = node.args[0], node.args[1]
                    assert isinstance(path_node, ast.Constant), (
                        f"{module_name}.{function.name}: add dynamic path to DYNAMIC_PATH_CALLS"
                    )
                    assert isinstance(model_node, ast.Name)
                    calls.append(
                        (
                            f"{module_name}.{function.name}",
                            path_node.value,
                            node.func.attr,
                            model_node.id,
                        )
                    )
    return calls


def test_every_response_model_parses_sparse_and_full_server_payloads() -> None:
    calls = _model_calls()
    failures = []

    for where, path, method, model_name in calls:
        model = getattr(sdk_models, model_name)
        schema = _response_item_schema(path, method)
        for full in (False, True):
            try:
                model.from_dict(_sample(schema, full=full))
            except Exception as error:  # noqa: BLE001 - collect every mismatch
                label = "full" if full else "sparse"
                failures.append(f"{where} {path} [{label}] {model_name}: {error}")

    assert len(calls) > 60
    assert failures == []
