# Static access tokens removed from the CLI (next release)

The CLI and `OneNexusClient.from_saved_login()` no longer use a static access
token: `nexusai login --token`, `nexusai --token`, `NEXUSAI_TOKEN`,
`ONENEXUS_TOKEN` and `~/.nexusai/token` are gone or ignored. Replace them with:

- a person at a machine with a browser: `nexusai login`;
- a person on a host without a browser: `nexusai login --use-device-code` (the
  tenant owner turns device sign-in on in CAS), or forward the loopback port
  and use `nexusai login --no-browser --port <port>`;
- CI, servers and workloads: `nexusai login --client-id ... --key-id ...
  --credential-file ...` with a CAS service client;
- Python code that already holds a CAS access token:
  `OneNexusClient(token=access_token)`, which is unchanged.

# Interactive sign-in (1.6.0)

`nexusai login` with no options now opens the CAS sign-in page in the browser
instead of prompting for a token. Scripts that piped a token into the prompt
should pass it explicitly (`nexusai login --token "$TOKEN"`) or use
`NEXUSAI_TOKEN`; `nexusai login --token` alone still prompts. Service-client
login (`--client-id`, `--key-id`, `--credential-file`) is unchanged.

# Migrating to NexusAI 0.1

NexusAI 0.1 aligns the SDK with the bounded public MLOps response contract.

## Public clients

Use `DataHubClient`, `ModelRegistryClient`, `TrainingClient`,
`InferenceClient`, `TenantWorkspaceClient`, and `PlatformCatalogClient` through
`OneNexusClient`. Do not import the former `Rpc*Client` classes.

## Typed results

Public methods now return typed Summary, Detail, Action, Monitoring, Page,
Upload, and Download results instead of arbitrary dictionaries. Replace:

```python
run_id = response["id"]
status = response.get("status")
```

with:

```python
run_id = response.resource_id
status = run.status
```

## Internal lifecycle data

Execution IDs, upload sessions, leases, checkpoint processes, Kubernetes
resources, storage locations, credentials, and background job records are no
longer public. Use projected `status`, `status_message`, attempt monitoring, and
high-level upload/download methods.

`nexusai.http`, `nexusai.storage`, and `nexusai.cas_storage` are no longer
public modules. Applications should use domain clients and high-level transfer
methods. Workload containers use the protected `nexusai._internal` contract.

## CLI output

CLI output now defaults to tables. Add `--output json` for machine-readable
output or `--field <path>` for a scalar. JSON mode never includes ANSI color.

## Retry behavior

Read calls retry transient failures by default. Mutating calls now receive an
automatic `Idempotency-Key` header that remains stable across retries and is
deduplicated by the MLOps API. Pass `RetryPolicy(enabled=False)` to retain
caller-managed retries.
