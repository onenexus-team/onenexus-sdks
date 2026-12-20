# Changelog

All notable NexusAI changes are recorded here. The project follows semantic
versioning and the compatibility policy in `COMPATIBILITY.md`.

## Unreleased

- Fixed: `nexusai login --client-id/--key-id/--credential-file` (and
  `OneNexusClient.from_saved_login()` after it) signed the client assertion
  with RS256 for every key, so an EC (P-256) service-client key, which CAS
  accepts, failed with `InvalidKeyError`. The algorithm now follows the key:
  RS256 for RSA, ES256 for P-256 (ES384/ES512 for P-384/P-521). A credential
  file that is not an unencrypted PEM private key is refused with a clear
  error.

## 1.7.0

- Breaking: the CLI no longer accepts a static access token. `nexusai login
  --token`, the global `--token` option and the `NEXUSAI_TOKEN` /
  `ONENEXUS_TOKEN` environment variables are gone, and a token saved in
  `~/.nexusai/token` by an earlier version is ignored (a new login or `nexusai
  logout` deletes it). People sign in with `nexusai login` (browser) or
  `nexusai login --use-device-code`; CI, servers and workloads use the
  service-client login (`--client-id`, `--key-id`, `--credential-file`).
  `OneNexusClient.from_saved_login()` follows the same rule.
  `OneNexusClient(token=...)` stays for applications that already hold a CAS
  access token. `nexusai.auth.load_token`, `save_token`, `save_login` and
  `prompt_token` are removed.

## 1.6.2

- Fixed: the S3 endpoint no longer defaults to dev for every environment.
  `OneNexusClient`, `from_credentials`, `from_saved_login`, the CLI and the
  workload helpers now derive it from the CAS URL (`https://auth.<domain>` ->
  `https://s3.<domain>`), so a prod login (`auth.onenexus.cloud`) uploads to and
  downloads from `s3.onenexus.cloud` instead of sending prod credentials to dev
  S3. `ONENEXUS_S3_ENDPOINT_URL` and an explicit `s3_endpoint_url` still win;
  other CAS hosts keep the previous default.
- Fixed: `nexusai login --use-device-code` no longer aborts on a single network
  error, `429` or `5xx` while waiting for approval. Polling backs off by 5
  seconds per failure (RFC 8628 section 3.5) and still stops when the code
  expires.

## 1.6.1

- Fixed: `create_tenant_workspace` (and `nexusai TenantWorkspace
  CreateTenantWorkspace`) failed with `TypeError` on the server's `202 Accepted`
  reply even though the workspace was created. It now returns
  `TenantWorkspaceActionResult` (`resource_id`, `status`, `message_code`); poll
  `get_tenant_workspace` until the workspace is `ACTIVE`.
- Fixed: `TenantWorkspaceSummary` and `TenantWorkspaceDetail` no longer fail
  when the server omits a null `message_code`, which now defaults to `None`.
- `OneNexusAPIError.reason` and `OneNexusAPIError.errors` expose the problem
  `reason` and per-field validation errors. The CLI prints them as `Reason` and
  `Field error` rows.
- A contract test now parses every response model the SDK uses against both
  sparse (all nullable fields omitted, as the server sends them) and full
  payloads built from `specs/mlops/openapi.json`.
- Refreshed `specs/mlops/openapi.json` from the live dev MLOps spec (additive
  only for the SDK surface): `Flavor.gpu_sku` and `Flavor.gpu_vendor`,
  `InferenceMetricsResult.grafana_catalog_metrics_offered`, and
  `InferenceEndpoint.message_code` and `InferenceEndpoint.playground_ready`.
  Missing optional fields parse as `None` (booleans as `False`).
- Inference: `list_inference_instances(served_model_name=...)` and
  `nexusai Inference ListInferenceInstances --served-model-name` filter by
  served model name.
- The spec also carries the new `/v1/ToolCatalog/*` RPCs; NexusAI does not
  wrap them yet.

## 1.6.0

- Refreshed `specs/mlops/openapi.json` from MLOps `main` (identical to dev):
  `kv_transport` on inference runtime configs, `can_revoke` on inference
  keys and `pd_pool` on flavors (`Flavor.pd_pool`).
- Inference: `get_inference_runtime_config`, `update_inference_runtime_config`
  (fields left out stay unchanged, `None` clears), `resolve_inference_configuration`,
  `get_inference_operation`, `list_inference_revisions`, `get_inference_revision`,
  `create_inference_key`, `list_inference_keys`, `revoke_inference_key` and
  `invoke_inference_endpoint`, with matching `nexusai Inference` commands.
- Platform catalog: `list_skus`.
- `MintedInferenceKey.token` is the only time a key's token is returned and is
  left out of `repr`.
- `nexusai login` signs in through the system browser with the CAS client
  `nexusai-cli` (authorization code, S256 PKCE, loopback callback on
  `127.0.0.1`). `--no-browser`, `--port` and `--tenant` cover remote hosts and
  accounts with several tenants.
- `nexusai login --use-device-code` signs in with a code approved on another
  device (RFC 8628), for tenants whose owner turned device sign-in on.
- Browser and device sessions are saved in `~/.nexusai/session.json` (mode
  600) and refresh themselves; concurrent processes refresh under a lock file
  so a rotated refresh token is never replayed.
- A saved session refreshes once a service refuses its access token (HTTP 401),
  through the sdk-core `invalidate` hook.
- API requests answered with HTTP 401 now report the refused token to the
  credentials, resolve once more and retry once when that gave a new token, as
  the sdk-core transport does. This covers token, session and service-client
  logins.
- A refused sign-in shows the reason CAS gives (for example no access to the
  named tenant) instead of a fixed message.
- `nexusai logout` revokes the session's refresh token at CAS; `nexusai
  whoami` reports the session's user from the CAS userinfo endpoint.
- Added `OneNexusClient.from_saved_login()`.
- Behavior change: `nexusai login` without options now opens the browser
  instead of prompting for a token. Use `nexusai login --token` for the prompt.

## 1.1.1

- `download_dataset` now refuses datasets that are not `FINALIZED`, `READY` or
  `IN_USE`, and fails closed when a delete starts during the download: files are
  staged, the dataset status is checked again, and nothing is written to the
  destination unless the dataset is still downloadable.
- Replaced the expired `api.onenexus.vn` RFC 7807 namespace with the canonical
  MLOps API domain.
- Kept read compatibility for known problem identifiers returned by older
  MLOps deployments; legacy identifiers remain opaque and are never fetched.

## 1.1.0

- Added CAS service-client login using a registered RSA private key and
  `private_key_jwt` client credentials.
- Added public `OneNexusClient.from_credentials(...)` construction for
  refreshable SDK credential providers.
- Credential login stores only client metadata and the private-key path; it
  never persists the private key or minted access tokens.

## 1.0.1

- Publish model uploads with the complete versioned serving manifest required
  for integrity and inference compatibility checks.
- Added model architecture, runtime, and accelerator options to model upload
  APIs and CLI commands.

## 1.0.0

- Aligned every MLOps client with the public PascalCase RPC surface and strict
  `data`/`items` success envelopes.
- Added typed RFC 7807 problem identifiers and stable lifecycle message-code
  constants.
- Removed legacy success/error envelope decoding and caller-authored request
  IDs.
- Made synchronous delete operations return `None` for `204 No Content` and
  asynchronous deletes return their public lifecycle action.

## 0.1.4

- Keep checkpoint uploads retryable when a post-transfer source validation
  detects an async checkpoint write still in progress.

## 0.1.2

- Fixed `nexusai login` to use the current default CAS URL unless `--cas-url`
  is explicitly supplied.

## 0.1.1

- Changed the default Platform API and CAS URLs to the `ric1` environment.

## 0.1.0

- Added typed public Summary, Detail, Action, Monitoring, Page, Upload, and
  Download result models.
- Removed transport-oriented RPC client names from public imports.
- Removed workload-only clients and internal lifecycle records from the public
  client surface.
- Moved HTTP, CAS storage exchange, and object-transfer implementations under
  `nexusai._internal`; public transfer files contain only relative paths and
  byte sizes.
- Added table-first CLI output, JSON and scalar modes, stable error tables, and
  documented exit codes.
- Added bounded retry policy with automatic stable idempotency headers for
  mutation retries.
- Added training and inference waiters.
- Added atomic, size-verified downloads and upload symlink/path protections.
- Preserved response pagination and request metadata.
- Added typed package metadata and the `py.typed` marker.
