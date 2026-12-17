from __future__ import annotations

import argparse
import json
import os
from typing import Any

from onenexus_sdk_core import default_client_context

from .auth import (
    CredentialLogin,
    create_private_key_jwt_credentials,
    delete_token,
    end_session,
    load_session_credentials,
    login_with_browser,
    login_with_device_code,
    revoke_session,
    saved_session,
    session_file,
    session_profile,
    load_api_url,
    load_cas_url,
    load_credential_login,
    load_token,
    prompt_token,
    save_credential_login,
    save_login,
    token_profile,
)
from .client import OneNexusClient
from .config import CAS_BASE_URL, PLATFORM_BASE_URL
from .models import ExistingRunOutputModel, NewRunOutputModel, RunOutputModel

PROMPT_FOR_TOKEN = "\0prompt"


def handle_login(args: argparse.Namespace) -> Any:
    api_url = args.url or args.base_url or PLATFORM_BASE_URL
    cas_url = args.cas_url or CAS_BASE_URL
    client_id = getattr(args, "client_id", None)
    key_id = getattr(args, "key_id", None)
    credential_file = getattr(args, "credential_file", None)
    use_device_code = bool(getattr(args, "use_device_code", False))
    credential_values = (client_id, key_id, credential_file)
    token_requested = args.token is not None
    chosen = [
        name
        for name, used in (
            ("--token", token_requested),
            ("--client-id", any(credential_values)),
            ("--use-device-code", use_device_code),
        )
        if used
    ]
    if len(chosen) > 1:
        raise ValueError(f"{' and '.join(chosen)} are mutually exclusive")
    browser_options = getattr(args, "no_browser", False) or getattr(args, "port", 0) or getattr(args, "tenant", None)
    if chosen and browser_options:
        raise ValueError("--no-browser, --port and --tenant apply only to the browser sign-in")

    # A new login replaces the saved session. Revoke the old one only once the new login succeeded,
    # so a cancelled or failed sign-in leaves the person signed in as before.
    previous = saved_session()
    result = _login(
        args,
        api_url=api_url,
        cas_url=cas_url,
        credential_values=credential_values,
        token_requested=token_requested,
        use_device_code=use_device_code,
    )
    warning = revoke_session(previous) if previous is not None else None
    if warning:
        result["warning"] = warning
    return result


def _login(
    args: argparse.Namespace,
    *,
    api_url: str,
    cas_url: str,
    credential_values: tuple[str | None, str | None, str | None],
    token_requested: bool,
    use_device_code: bool,
) -> dict[str, Any]:
    client_id, key_id, credential_file = credential_values
    if any(credential_values):
        if not all(credential_values):
            raise ValueError(
                "--client-id, --key-id, and --credential-file are required together"
            )
        assert isinstance(client_id, str)
        assert isinstance(key_id, str)
        assert isinstance(credential_file, str)
        login = CredentialLogin(
            client_id=client_id,
            key_id=key_id,
            credential_file=credential_file,
        )
        credentials = create_private_key_jwt_credentials(login, cas_url=cas_url)
        token = credentials.resolve_sync(default_client_context()).access_token
        save_credential_login(
            client_id=login.client_id,
            key_id=login.key_id,
            credential_file=login.credential_file,
            api_url=api_url,
            cas_url=cas_url,
        )
        return {
            "logged_in": True,
            "authentication_method": "private_key_jwt",
            "api_url": api_url,
            "cas_url": cas_url,
            **token_profile(token),
        }

    if token_requested:
        token = prompt_token() if args.token == PROMPT_FOR_TOKEN else args.token
        save_login(token=token, api_url=api_url, cas_url=cas_url)
        return {
            "logged_in": True,
            "authentication_method": "token",
            "api_url": api_url,
            "cas_url": cas_url,
            **token_profile(token),
        }

    if use_device_code:
        session = login_with_device_code(cas_url=cas_url, api_url=api_url)
    else:
        session = login_with_browser(
            cas_url=cas_url,
            api_url=api_url,
            port=getattr(args, "port", 0) or 0,
            tenant=getattr(args, "tenant", None),
            open_browser=not getattr(args, "no_browser", False),
        )
    saved = load_session_credentials(cas_url)
    assert saved is not None
    return {
        "logged_in": True,
        "authentication_method": session.method,
        "api_url": api_url,
        "cas_url": cas_url,
        **session_profile(saved),
    }


def handle_logout(args: argparse.Namespace) -> Any:
    warning = end_session()
    result: dict[str, Any] = {"logged_out": delete_token() or warning is not None}
    if warning:
        result["warning"] = warning
    return result


def handle_whoami(args: argparse.Namespace) -> Any:
    api_url = load_api_url(args.base_url)
    cas_url = load_cas_url(args.cas_url)
    token = load_token(args.token)
    session = None if token else load_session_credentials(cas_url)
    if session is not None:
        return {
            "logged_in": True,
            "authentication_method": _session_method(),
            "api_url": api_url,
            "cas_url": cas_url,
            **session_profile(session),
        }
    credential_login = None if token else load_credential_login()
    if credential_login:
        credentials = create_private_key_jwt_credentials(
            credential_login,
            cas_url=cas_url,
        )
        token = credentials.resolve_sync(default_client_context()).access_token
    profile = token_profile(token) if token else {}
    return {
        "logged_in": bool(token),
        "authentication_method": (
            "private_key_jwt" if credential_login else "token" if token else None
        ),
        "api_url": api_url,
        "cas_url": cas_url,
        **profile,
    }


def _session_method() -> str | None:
    saved = session_file().read()
    return saved.method if saved else None


def handle_create_tenant_workspace(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.tenant_workspace.create_tenant_workspace(
        name=args.name,
        model_registry_bucket=args.model_registry_bucket,
        datahub_bucket=args.datahub_bucket,
        checkpoint_bucket=args.checkpoint_bucket,
        tokenizer_bucket=args.tokenizer_bucket,
        extras_data=parse_json(args.extras_json),
    )


def handle_get_tenant_workspace(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.tenant_workspace.get_tenant_workspace(args.workspace_id)


def handle_list_tenant_workspaces(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.tenant_workspace.list_tenant_workspaces(
        page=args.page,
        limit=args.limit,
        name=args.name,
        start_time=args.start_time,
        end_time=args.end_time,
    )


def handle_create_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.create_dataset(
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_list_datasets(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.list_datasets(
        page=args.page,
        limit=args.limit,
        name=args.name,
        start_time=args.start_time,
        end_time=args.end_time,
    )


def handle_get_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.get_dataset(args.dataset_id)


def handle_update_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.update_dataset(
        dataset_id=args.dataset_id,
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_delete_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.delete_dataset(args.dataset_id)


def handle_start_dataset_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.data_hub.start_dataset_upload(
        dataset_id=args.dataset_id,
        idempotency_key=args.idempotency_key,
    )


def handle_finalize_dataset_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.data_hub.finalize_dataset_upload(
        dataset_id=args.dataset_id,
    )


def handle_fail_dataset_upload(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.fail_dataset_upload(
        dataset_id=args.dataset_id,
        failure_reason=args.failure_reason,
    )


def handle_cancel_dataset_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.data_hub.cancel_dataset_upload(
        dataset_id=args.dataset_id,
        cancel_reason=args.cancel_reason,
    )


def handle_dataset_files(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.list_dataset_files(args.dataset_id)


def handle_dataset_size(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.get_dataset_size(args.dataset_id)


def handle_upload_dataset_instruction(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.data_hub.upload_dataset_instruction(args.dataset_id)


def handle_upload_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.upload_dataset(
        name=args.name,
        source_path=args.source_path,
        extras_data=parse_json(args.extras_json),
    )


def handle_upload_to_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.upload_to_dataset(
        dataset_id=args.dataset_id,
        source_path=args.source_path,
    )


def handle_download_dataset(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.data_hub.download_dataset(
        dataset_id=args.dataset_id,
        destination_path=args.destination_path,
    )


def handle_create_model(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.create_model(
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_list_models(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.list_models(
        page=args.page,
        limit=args.limit,
        name=args.name,
        start_time=args.start_time,
        end_time=args.end_time,
    )


def handle_get_model(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.get_model(args.model_id)


def handle_update_model(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.update_model(
        model_id=args.model_id,
        name=args.name,
        latest_version_id=args.latest_version_id,
        extras_data=parse_json(args.extras_json),
    )


def handle_delete_model(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.delete_model(args.model_id)


def handle_create_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.create_model_version(
        model_id=args.model_id,
        name=args.name,
        training_experiment_name=args.training_experiment_name,
        training_run_name=args.training_run_name,
        extras_data=parse_json(args.extras_json),
    )


def handle_create_model_version_from_checkpoint(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.create_model_version_from_checkpoint(
        model_id=args.model_id,
        name=args.name,
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_name=args.checkpoint_name,
        extras_data=parse_json(args.extras_json),
    )


def handle_list_model_versions(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.list_model_versions(
        model_id=args.model_id,
        page=args.page,
        limit=args.limit,
        name=args.name,
        start_time=args.start_time,
        end_time=args.end_time,
        training_experiment_name=args.training_experiment_name,
        training_run_name=args.training_run_name,
    )


def handle_get_model_version(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.get_model_version(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
    )


def handle_update_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.update_model_version(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_delete_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.delete_model_version(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
    )


def handle_start_model_version_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.start_model_version_upload(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        idempotency_key=args.idempotency_key,
    )


def handle_finalize_model_version_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.finalize_model_version_upload(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        artifact_format=args.artifact_format,
    )


def handle_fail_model_version_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.fail_model_version_upload(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        failure_reason=args.failure_reason,
        failure_message=args.failure_message,
    )


def handle_cancel_model_version_upload(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.cancel_model_version_upload(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        failure_reason=args.failure_reason,
        failure_message=args.failure_message,
    )


def handle_model_version_files(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.list_model_version_files(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
    )


def handle_model_version_size(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.get_model_version_size(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
    )


def handle_upload_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.upload_model_version(
        model_name=args.model_name,
        version_name=args.version_name,
        source_path=args.source_path,
        model_extras_data=parse_json(args.model_extras_json),
        version_extras_data=parse_json(args.version_extras_json),
        expires_in=args.expires_in,
        artifact_format=args.artifact_format,
        model_architecture=args.model_architecture,
        runtime=args.runtime,
        accelerators=tuple(args.accelerator or ("amd",)),
    )


def handle_upload_model_version_by_id(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.upload_model_version_by_id(
        model_id=args.model_id,
        version_name=args.version_name,
        source_path=args.source_path,
        version_extras_data=parse_json(args.version_extras_json),
        expires_in=args.expires_in,
        artifact_format=args.artifact_format,
        model_architecture=args.model_architecture,
        runtime=args.runtime,
        accelerators=tuple(args.accelerator or ("amd",)),
    )


def handle_upload_to_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.upload_to_model_version(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        source_path=args.source_path,
        expires_in=args.expires_in,
        artifact_format=args.artifact_format,
        model_architecture=args.model_architecture,
        runtime=args.runtime,
        accelerators=tuple(args.accelerator or ("amd",)),
    )


def handle_download_model(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.model_registry.download_model(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        destination_path=args.destination_path,
        expires_in=args.expires_in,
    )


def handle_download_model_version(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.model_registry.download_model_version(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        destination_path=args.destination_path,
        expires_in=args.expires_in,
    )


def handle_create_experiment(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.create_experiment(
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_list_experiments(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.list_experiments(
        page=args.page,
        limit=args.limit,
        name=args.name,
        start_time=args.start_time,
        end_time=args.end_time,
    )


def handle_get_experiment(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_experiment(args.experiment_id)


def handle_update_experiment(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.update_experiment(
        experiment_id=args.experiment_id,
        name=args.name,
        extras_data=parse_json(args.extras_json),
    )


def handle_delete_experiment(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.delete_experiment(args.experiment_id)


def handle_create_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    output_model = _create_run_output_model(args)
    return client.training.create_run(
        experiment_id=args.experiment_id,
        name=args.name,
        dataset_id=args.dataset_id,
        training_type=args.training_type,
        flavor=args.flavor,
        input_model_id=args.input_model_id,
        input_model_version_id=args.input_model_version_id,
        hyperparameters=parse_json(args.hyperparameters_json) or {},
        num_checkpoint=args.num_checkpoint,
        output_model=output_model,
        extras_data=parse_json(args.extras_json),
    )


def _create_run_output_model(args: argparse.Namespace) -> RunOutputModel | None:
    output_type = args.output_model_type
    model_name = args.output_model_name
    model_id = args.output_model_id
    version_name = args.output_model_version_name
    if output_type is None:
        if any((model_name, model_id, version_name)):
            raise ValueError(
                "--output-model-type is required when configuring an output model"
            )
        return None
    if not version_name:
        raise ValueError("--output-model-version-name is required")
    if output_type == "new":
        if not model_name or model_id:
            raise ValueError(
                "new output models require --output-model-name and do not accept "
                "--output-model-id"
            )
        return NewRunOutputModel(
            model_name=model_name,
            model_version_name=version_name,
        )
    if not model_id or model_name:
        raise ValueError(
            "existing output models require --output-model-id and do not accept "
            "--output-model-name"
        )
    return ExistingRunOutputModel(
        model_id=model_id,
        model_version_name=version_name,
    )


def handle_list_runs(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.list_runs(
        experiment_id=args.experiment_id,
        page=args.page,
        limit=args.limit,
        name=args.name,
        training_type=args.training_type,
        dataset_name=args.dataset_name,
        output_model_name=args.output_model_name,
        output_model_version_name=args.output_model_version_name,
        status=args.status,
        start_time=args.start_time,
        end_time=args.end_time,
    )


def handle_get_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_run(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_stop_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.stop_run(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_cancel_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.cancel_run(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_delete_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.delete_run(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_resume_run(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.resume_run(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_name=args.checkpoint_name,
        hyperparameters=parse_json(args.hyperparameters_json),
        extras_data=parse_json(args.extras_json),
    )


def handle_get_run_logs(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_run_logs(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        start_timestamp=args.start_timestamp,
        end_timestamp=args.end_timestamp,
    )


def handle_get_run_metrics(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_run_metrics(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        start_timestamp=args.start_timestamp,
        end_timestamp=args.end_timestamp,
    )


def handle_list_run_checkpoints(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.list_run_checkpoints(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_get_run_checkpoint(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_run_checkpoint(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_id=args.checkpoint_id,
    )


def handle_upload_to_checkpoint(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.upload_to_checkpoint(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_name=args.checkpoint_name,
        source_path=args.source_path,
        checkpoint_step=args.checkpoint_step,
        idempotency_key=args.idempotency_key,
    )


def handle_delete_run_checkpoints(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.delete_run_checkpoints(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_list_run_checkpoint_files(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.list_run_checkpoint_files(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_name=args.checkpoint_name,
    )


def handle_delete_run_checkpoint(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.delete_run_checkpoint(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        checkpoint_name=args.checkpoint_name,
    )


def handle_get_run_tokenizer(client: OneNexusClient, args: argparse.Namespace) -> Any:
    return client.training.get_run_tokenizer(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_upload_to_run_tokenizer(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.upload_to_run_tokenizer(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
        source_path=args.source_path,
    )


def handle_delete_run_tokenizer(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.training.delete_run_tokenizer(
        experiment_id=args.experiment_id,
        run_id=args.run_id,
    )


def handle_create_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.create_inference_instance(
        name=args.name,
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        served_model_name=args.served_model_name,
        flavor=args.flavor,
        configuration=parse_json(args.configuration_json),
        extras_data=parse_json(args.extras_json),
    )


def handle_list_inference_instances(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.list_inference_instances(
        page=args.page,
        limit=args.limit,
        name=args.name,
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        status=args.status,
        start_time=args.start_time,
        end_time=args.end_time,
        served_model_name=args.served_model_name,
    )


def handle_get_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_instance(args.inference_instance_id)


def handle_update_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.update_inference_instance(
        inference_instance_id=args.inference_instance_id,
        name=args.name,
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        clear_model_version_id=args.clear_model_version_id,
        served_model_name=args.served_model_name,
        flavor=args.flavor,
        configuration=parse_json(args.configuration_json),
        extras_data=parse_json(args.extras_json),
    )


def handle_stop_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.stop_inference_instance(args.inference_instance_id)


def handle_restart_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.restart_inference_instance(args.inference_instance_id)


def handle_finalize_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.finalize_inference_instance(args.inference_instance_id)


def handle_delete_inference_instance(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.delete_inference_instance(args.inference_instance_id)


def handle_get_inference_instance_endpoint(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_instance_endpoint(args.inference_instance_id)


def handle_get_inference_instance_logs(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_instance_logs(
        inference_instance_id=args.inference_instance_id,
        start_timestamp=args.start_timestamp,
        end_timestamp=args.end_timestamp,
    )


def handle_get_inference_instance_metrics(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_instance_metrics(
        inference_instance_id=args.inference_instance_id,
        start_timestamp=args.start_timestamp,
        end_timestamp=args.end_timestamp,
    )


def parse_json(value: str | None) -> dict[str, Any] | None:
    if value is None:
        return None
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise ValueError("JSON value must be an object")
    return parsed


def handle_get_inference_runtime_config(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_runtime_config(args.inference_instance_id)


def handle_update_inference_runtime_config(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    changes: dict[str, Any] = {}
    for name in ("server_image", "server_image_pull_secret", "kv_transport"):
        value = getattr(args, name)
        if value is not None:
            changes[name] = value
    for name in (
        "env",
        "additional_args",
        "prefill",
        "decode",
        "sgl_router_additional_args",
        "sgl_router_env",
    ):
        raw = getattr(args, f"{name}_json")
        if raw is not None:
            changes[name] = json.loads(raw)
    if not changes:
        raise ValueError("pass at least one runtime field to change")
    return client.inference.update_inference_runtime_config(
        args.inference_instance_id, **changes
    )


def handle_resolve_inference_configuration(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.resolve_inference_configuration(
        model_id=args.model_id,
        model_version_id=args.model_version_id,
        flavor=args.flavor,
        runtime=args.runtime,
        recipe=args.recipe,
        configuration=parse_json(args.configuration_json),
    )


def handle_get_inference_operation(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_operation(
        args.inference_instance_id, args.operation_id
    )


def handle_list_inference_revisions(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.list_inference_revisions(
        args.inference_instance_id, page=args.page, limit=args.limit
    )


def handle_get_inference_revision(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.get_inference_revision(
        args.inference_instance_id, args.revision_id
    )


def handle_create_inference_key(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    minted = client.inference.create_inference_key(
        kind=args.kind,
        inference_instance_ids=args.inference_instance_ids,
        ttl_seconds=args.ttl_seconds,
        username=args.username,
    )
    # The token is shown only once; the CLI never saves it.
    return {"lookup_id": minted.lookup_id, "token": minted.token}


def handle_list_inference_keys(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.list_inference_keys(
        kind=args.kind, page=args.page, limit=args.limit
    )


def handle_revoke_inference_key(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    return client.inference.revoke_inference_key(args.lookup_id)


def handle_invoke_inference_public_endpoint(
    client: OneNexusClient, args: argparse.Namespace
) -> Any:
    api_key = args.api_key or os.getenv("NEXUSAI_INFERENCE_KEY")
    if not api_key:
        raise ValueError("pass --api-key or set NEXUSAI_INFERENCE_KEY")
    payload = json.loads(args.payload_json)
    if not isinstance(payload, dict):
        raise ValueError("--payload-json must be a JSON object")
    return client.inference.invoke_inference_endpoint(
        args.inference_instance_id, payload, api_key=api_key, path=args.path
    )
