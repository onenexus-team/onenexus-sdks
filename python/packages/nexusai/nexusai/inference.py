from typing import Any, Optional

from ._internal.http import APIClient
from .models import (
    InferenceActionResult,
    InferenceConfigurationPreview,
    InferenceEndpoint,
    InferenceInstanceDetail,
    InferenceInstanceSummary,
    InferenceInvocation,
    InferenceKey,
    InferenceKeyRevocation,
    InferenceLogsResult,
    InferenceMetricsResult,
    InferenceOperation,
    InferenceRevision,
    InferenceRuntimeConfig,
    MintedInferenceKey,
    Page,
)
from .wait import WaitPolicy, wait_for_status


def _clean(body: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in body.items() if value is not None}


class _Unset:
    """Marks a runtime-config field the caller left out, as distinct from None (clear)."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNSET"


UNSET: Any = _Unset()


def _set_fields(body: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in body.items() if value is not UNSET}


class InferenceClient:
    def __init__(self, api: APIClient) -> None:
        self._api = api

    def create_inference_instance(
        self,
        name: str,
        model_id: str,
        served_model_name: str,
        flavor: str,
        model_version_id: Optional[str] = None,
        configuration: Optional[dict[str, Any]] = None,
        extras_data: Optional[dict[str, Any]] = None,
    ) -> InferenceActionResult:
        return self._api.post_model(
            "/v1/Inference/CreateInferenceInstance",
            InferenceActionResult,
            body=_clean(
                {
                    "name": name,
                    "model_id": model_id,
                    "model_version_id": model_version_id,
                    "served_model_name": served_model_name,
                    "flavor": flavor,
                    "configuration": configuration or {},
                    "extras_data": extras_data,
                }
            ),
        )

    def list_inference_instances(
        self,
        page: Optional[int] = None,
        limit: Optional[int] = None,
        name: Optional[str] = None,
        model_id: Optional[str] = None,
        model_version_id: Optional[str] = None,
        status: Optional[str] = None,
        start_time: Optional[str] = None,
        end_time: Optional[str] = None,
        served_model_name: Optional[str] = None,
    ) -> Page[InferenceInstanceSummary]:
        return self._api.post_page(
            "/v1/Inference/ListInferenceInstances",
            InferenceInstanceSummary,
            body=_clean(
                {
                    "page": page,
                    "limit": limit,
                    "name": name,
                    "model_id": model_id,
                    "model_version_id": model_version_id,
                    "status": status,
                    "start_time": start_time,
                    "end_time": end_time,
                    "served_model_name": served_model_name,
                }
            ),
        )

    def get_inference_instance(
        self,
        inference_instance_id: str,
    ) -> InferenceInstanceDetail:
        return self._api.post_model(
            "/v1/Inference/GetInferenceInstance",
            InferenceInstanceDetail,
            body={"inference_instance_id": inference_instance_id},
        )

    def wait_for_inference_instance(
        self,
        inference_instance_id: str,
        *,
        target_statuses: set[str] | frozenset[str] = frozenset(
            {"RUNNING", "FAILED", "STOPPED", "FINALIZED"}
        ),
        policy: WaitPolicy | None = None,
    ) -> InferenceInstanceDetail:
        return wait_for_status(
            lambda: self.get_inference_instance(inference_instance_id),
            status_of=lambda instance: instance.status,
            target_statuses=target_statuses,
            policy=policy or WaitPolicy(),
            description=f"inference instance {inference_instance_id}",
        )

    def update_inference_instance(
        self,
        inference_instance_id: str,
        name: Optional[str] = None,
        model_id: Optional[str] = None,
        model_version_id: Optional[str] = None,
        clear_model_version_id: bool = False,
        served_model_name: Optional[str] = None,
        flavor: Optional[str] = None,
        configuration: Optional[dict[str, Any]] = None,
        extras_data: Optional[dict[str, Any]] = None,
    ) -> InferenceActionResult:
        return self._api.post_model(
            "/v1/Inference/UpdateInferenceInstance",
            InferenceActionResult,
            body=_clean(
                {
                    "inference_instance_id": inference_instance_id,
                    "name": name,
                    "model_id": model_id,
                    "model_version_id": model_version_id,
                    "clear_model_version_id": clear_model_version_id,
                    "served_model_name": served_model_name,
                    "flavor": flavor,
                    "configuration": configuration,
                    "extras_data": extras_data,
                }
            ),
        )

    def stop_inference_instance(
        self, inference_instance_id: str
    ) -> InferenceActionResult:
        return self._action("StopInferenceInstance", inference_instance_id)

    def restart_inference_instance(
        self, inference_instance_id: str
    ) -> InferenceActionResult:
        return self._action("RestartInferenceInstance", inference_instance_id)

    def finalize_inference_instance(
        self, inference_instance_id: str
    ) -> InferenceActionResult:
        return self._action("FinalizeInferenceInstance", inference_instance_id)

    def delete_inference_instance(
        self, inference_instance_id: str
    ) -> Optional[InferenceActionResult]:
        return self._api.post_optional_model(
            "/v1/Inference/DeleteInferenceInstance",
            InferenceActionResult,
            body={"inference_instance_id": inference_instance_id},
        )

    def get_inference_instance_endpoint(
        self,
        inference_instance_id: str,
    ) -> InferenceEndpoint:
        return self._api.post_model(
            "/v1/Inference/GetInferenceInstanceEndpoint",
            InferenceEndpoint,
            body={"inference_instance_id": inference_instance_id},
        )

    def get_inference_instance_logs(
        self,
        inference_instance_id: str,
        start_timestamp: Optional[str] = None,
        end_timestamp: Optional[str] = None,
    ) -> InferenceLogsResult:
        return self._api.post_model(
            "/v1/Inference/GetInferenceInstanceLogs",
            InferenceLogsResult,
            body=_clean(
                {
                    "inference_instance_id": inference_instance_id,
                    "start_timestamp": start_timestamp,
                    "end_timestamp": end_timestamp,
                }
            ),
        )

    def get_inference_instance_metrics(
        self,
        inference_instance_id: str,
        start_timestamp: Optional[str] = None,
        end_timestamp: Optional[str] = None,
    ) -> InferenceMetricsResult:
        return self._api.post_model(
            "/v1/Inference/GetInferenceInstanceMetrics",
            InferenceMetricsResult,
            body=_clean(
                {
                    "inference_instance_id": inference_instance_id,
                    "start_timestamp": start_timestamp,
                    "end_timestamp": end_timestamp,
                }
            ),
        )

    def get_inference_runtime_config(
        self, inference_instance_id: str
    ) -> InferenceRuntimeConfig:
        return self._api.post_model(
            "/v1/Inference/GetInferenceRuntimeConfig",
            InferenceRuntimeConfig,
            body={"inference_instance_id": inference_instance_id},
        )

    def update_inference_runtime_config(
        self,
        inference_instance_id: str,
        *,
        server_image: Optional[str] = UNSET,
        server_image_pull_secret: Optional[str] = UNSET,
        env: Optional[dict[str, Any]] = UNSET,
        additional_args: Optional[list[str]] = UNSET,
        kv_transport: Optional[str] = UNSET,
        prefill: Optional[dict[str, Any]] = UNSET,
        decode: Optional[dict[str, Any]] = UNSET,
        sgl_router_additional_args: list[str] = UNSET,
        sgl_router_env: dict[str, Any] = UNSET,
    ) -> InferenceInstanceDetail:
        """Change the runtime of a deployment.

        A field left out keeps its current value; ``None`` clears it.
        ``sgl_router_additional_args=[]`` restores the platform defaults and
        ``sgl_router_env={}`` clears the custom router environment.
        """
        return self._api.post_model(
            "/v1/Inference/UpdateInferenceRuntimeConfig",
            InferenceInstanceDetail,
            body=_set_fields(
                {
                    "inference_instance_id": inference_instance_id,
                    "server_image": server_image,
                    "server_image_pull_secret": server_image_pull_secret,
                    "env": env,
                    "additional_args": additional_args,
                    "kv_transport": kv_transport,
                    "prefill": prefill,
                    "decode": decode,
                    "sgl_router_additional_args": sgl_router_additional_args,
                    "sgl_router_env": sgl_router_env,
                }
            ),
        )

    def resolve_inference_configuration(
        self,
        *,
        model_id: Optional[str] = None,
        model_version_id: Optional[str] = None,
        flavor: Optional[str] = None,
        runtime: Optional[str] = None,
        recipe: Optional[str] = None,
        configuration: Optional[dict[str, Any]] = None,
    ) -> InferenceConfigurationPreview:
        """Preview the configuration a create or update would deploy, without deploying."""
        return self._api.post_model(
            "/v1/Inference/ResolveInferenceConfiguration",
            InferenceConfigurationPreview,
            body=_clean(
                {
                    "model_id": model_id,
                    "model_version_id": model_version_id,
                    "flavor": flavor,
                    "runtime": runtime,
                    "recipe": recipe,
                    "configuration": configuration,
                }
            ),
        )

    def get_inference_operation(
        self, inference_instance_id: str, operation_id: str
    ) -> InferenceOperation:
        return self._api.post_model(
            "/v1/Inference/GetInferenceOperation",
            InferenceOperation,
            body={
                "inference_instance_id": inference_instance_id,
                "operation_id": operation_id,
            },
        )

    def list_inference_revisions(
        self,
        inference_instance_id: str,
        page: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Page[InferenceRevision]:
        return self._api.post_page(
            "/v1/Inference/ListInferenceRevisions",
            InferenceRevision,
            body=_clean(
                {
                    "inference_instance_id": inference_instance_id,
                    "page": page,
                    "limit": limit,
                }
            ),
        )

    def get_inference_revision(
        self, inference_instance_id: str, revision_id: str
    ) -> InferenceRevision:
        return self._api.post_model(
            "/v1/Inference/GetInferenceRevision",
            InferenceRevision,
            body={
                "inference_instance_id": inference_instance_id,
                "revision_id": revision_id,
            },
        )

    def create_inference_key(
        self,
        *,
        kind: Optional[str] = None,
        inference_instance_ids: Optional[list[str]] = None,
        ttl_seconds: Optional[int] = None,
        username: Optional[str] = None,
    ) -> MintedInferenceKey:
        """Mint an inference key. The token is returned only by this call; store it now."""
        return self._api.post_model(
            "/v1/Inference/CreateInferenceKey",
            MintedInferenceKey,
            body=_clean(
                {
                    "kind": kind,
                    "inference_instance_ids": inference_instance_ids,
                    "ttl_seconds": ttl_seconds,
                    "username": username,
                }
            ),
        )

    def list_inference_keys(
        self,
        kind: Optional[str] = None,
        page: Optional[int] = None,
        limit: Optional[int] = None,
    ) -> Page[InferenceKey]:
        return self._api.post_page(
            "/v1/Inference/ListInferenceKeys",
            InferenceKey,
            body=_clean({"kind": kind, "page": page, "limit": limit}),
        )

    def revoke_inference_key(self, lookup_id: str) -> InferenceKeyRevocation:
        return self._api.post_model(
            "/v1/Inference/RevokeInferenceKey",
            InferenceKeyRevocation,
            body={"lookup_id": lookup_id},
        )

    def invoke_inference_endpoint(
        self,
        inference_instance_id: str,
        payload: dict[str, Any],
        *,
        api_key: str,
        path: Optional[str] = None,
    ) -> InferenceInvocation:
        """Send one request to the instance's OpenAI-compatible endpoint with an inference key.

        Runs inference and can consume quota. ``path`` defaults to
        ``v1/chat/completions`` on the server.
        """
        return self._api.post_model(
            "/v1/Inference/InvokeInferencePublicEndpoint",
            InferenceInvocation,
            body=_clean(
                {
                    "inference_instance_id": inference_instance_id,
                    "payload": payload,
                    "api_key": api_key,
                    "path": path,
                }
            ),
        )

    def _action(
        self, operation: str, inference_instance_id: str
    ) -> InferenceActionResult:
        return self._api.post_model(
            f"/v1/Inference/{operation}",
            InferenceActionResult,
            body={"inference_instance_id": inference_instance_id},
        )
