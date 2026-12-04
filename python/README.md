# `python/` — Python SDKs

`uv` workspace for the OneNexus platform Python client SDKs.

The credential object system that underpins every client is documented in
[`../README.md`](../README.md). This workspace is the Python counterpart of
[`../ts/`](../ts/); it follows the same language-agnostic credential design but
uses idiomatic, modern, async Python (`asyncio`, `httpx`, `typing.Protocol`,
timezone-aware `datetime`).

## Packages

| Package | Description |
| --- | --- |
| `onenexus-sdk-core` | `OneNexusSdk`, `ServiceCatalog`, credential primitives (`AccessToken`, `Credentials`, `ClientContext`), `ClientBase`, paging helpers (`paginate_by_cursor`, `paginate_by_page_number`), unified `httpx` + Kiota resilient transport (30s logical timeout, full-jitter retries, `Retry-After`, clock-skew observation), RFC 9457 `PlatformError` mapping. |
| `onenexus-cas-client` | Kiota-generated async client for the CAS Customer API, with a hand-written facade wired to `onenexus-sdk-core` (`OneNexusSdk`, explicit `idempotency_key` support on mutations, auto-paging `list_all_*` async iterators). |
| `onenexus-boto3` | boto3 credential bridge that exchanges OneNexus credentials for temporary S3 credentials through CAS (with lazy first refresh, finite default timeouts, and server clock observation). |
| `onenexus-observability-python` | Contract-backed structured logs and W3C context; [usage and validation](packages/observability/README.md). |
| `nexusai` | NexusAI MLOps SDK and CLI; [usage and installation](packages/nexusai/README.md). |

## Quick start (`OneNexusSdk`)

Applications can share endpoint configuration, HTTP connection pools, retry
policies, and server-clock skew observations across credentials and service
clients via `OneNexusSdk`:

```python
from onenexus_cas_client import CasClient
from onenexus_sdk_core import OneNexusSdk

async with OneNexusSdk(endpoints={"cas": "https://auth.example.com"}) as sdk:
    credentials = sdk.create_private_key_jwt_credentials(
        client_id="svc-client",
        signing_key=pem_private_key,
        signing_key_id="kid-1",
    )
    async with CasClient(credentials=credentials, sdk=sdk) as cas:
        async for user in cas.list_all_users():
            print(user.email)
```

`CasClient` and `ClientBase` share the same transport pipeline in
`onenexus_sdk_core.http.transport`:

- Finite `30s` default logical request timeout (`10s` connect timeout) bounding
  credential resolution, HTTP attempts, and retry waits; redirects disabled by
  default.
- Exponential backoff with full jitter (`max_delay = 5s`, `limit = 2`) honoring
  `Retry-After` headers when within `backoff_limit` (failing fast otherwise).
- Retries `408`/`429`/`500`/`502`/`503`/`504` and transport errors on
  replayable calls (`GET`/`HEAD`/`OPTIONS` or requests carrying
  `X-Nx1-Idempotency-Key`), plus connection failures (`ConnectError` /
  `ConnectTimeout`) before a request reaches the server.
- Retries `401` once only when re-resolving credentials produces a different
  bearer token (never on pinned/routed calls like `assume_s3_role`).
- Maps non-2xx responses to typed `PlatformError` subclasses (RFC 9457 Problem
  Details) and records the `Date` header on every response (including errors and
  OIDC exchanges).

## Prerequisites

- Python >= 3.11
- [`uv`](https://docs.astral.sh/uv/)
- .NET 11 SDK (pinned in `global.json`; only needed for regenerating clients via `scripts/generate-python-clients.sh`, which runs the pinned Kiota tool and `scripts/strict-kiota-models.cs`)

## Commands

Run from `python/`:

```sh
uv sync --all-extras          # create the venv and install workspace + dev deps
uv sync --all-extras --group examples  # also install example-only deps such as boto3
uv run pytest                 # run the test suite
uv run mypy packages          # type-check (strict)
uv run ruff check .           # lint
bash ../scripts/build-python-wheels.sh --version 1.2.0  # build release wheels for a given version
```

Regenerate the CAS client from the repository root (runs Kiota plus
[`scripts/strict-kiota-models.cs`](../scripts/strict-kiota-models.cs)
`--language python` to enforce OpenAPI `required` and non-nullable fields on
the generated dataclasses; track `microsoft/kiota#3911` and
`microsoft/kiota#3492` for native upstream support):

```sh
source scripts/dev-env.sh
bash scripts/generate-python-clients.sh
```

Without `uv`:

```sh
python -m venv .venv
.venv/bin/python -m ensurepip --upgrade
.venv/bin/python -m pip install -e 'packages/sdk-core[dev]' boto3
.venv/bin/pytest packages/sdk-core
```

## Release wheels

Local Python wheel builds pass the package version explicitly via
`--version`. Pushing a stable tag such as `v1.2.0` on `main` triggers the
unified SDK release workflow (`workflow_dispatch` runs a dry-run build without
publishing), which derives `1.2.0` from the tag and builds wheels for:

- `onenexus-sdk-core`
- `onenexus-cas-client`
- `onenexus-boto3`
- `onenexus-observability-python`
- `nexusai` (with `onenexus-sdk-core` and `onenexus-cas-client` automatically pinned to the same release URLs and SHA-256 hashes)

The workflow builds and validates all languages in parallel, generates
`SHA256SUMS` and build provenance attestations, publishes registry packages,
and creates the immutable GitHub release with all artifacts attached.

Consumers can install from the release asset URLs directly. For example, for
version `1.2.0`:

```txt
onenexus-sdk-core @ https://github.com/<owner>/<repo>/releases/download/v1.2.0/onenexus_sdk_core-1.2.0-py3-none-any.whl
onenexus-cas-client @ https://github.com/<owner>/<repo>/releases/download/v1.2.0/onenexus_cas_client-1.2.0-py3-none-any.whl
onenexus-boto3 @ https://github.com/<owner>/<repo>/releases/download/v1.2.0/onenexus_boto3-1.2.0-py3-none-any.whl
```

Include the internal OneNexus dependencies your selected package needs. For
example, `onenexus-cas-client` needs `onenexus-sdk-core`, and `onenexus-boto3`
needs both `onenexus-sdk-core` and `onenexus-cas-client`. The `nexusai` wheel
embeds same-release URLs and SHA-256 digests for `onenexus-sdk-core` and
`onenexus-cas-client` so it can be installed from its single wheel URL.

### Shared logging package

After the logging package is merged and included in a new SDK release, install
its versioned wheel using the same URL pattern as the SDKs above.
`onenexus-observability-python` includes its logging rules and validators.
The consuming service declares only that wheel and installs its ordinary public dependencies.

See [logging release and consumption](packages/observability/README.md#release-and-consumption)
for the requirements template, version boundaries and validation gates.
