# `python/` — Python SDKs

`uv` workspace for the OneNexus platform Python client SDKs.

The credential object system that underpins every client is documented in
[`../README.md`](../README.md). This workspace is the Python counterpart of
[`../ts/`](../ts/); it follows the same language-agnostic credential design but
uses idiomatic, modern, async Python (`asyncio`, `httpx`, `typing.Protocol`,
timezone-aware `datetime`).

## Packages

| Package             | Description                                                                                                                                     |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `onenexus-sdk-core` | Credential primitives (`AccessToken`, `Credentials`, `ClientContext`), `ClientBase`, an `httpx`-based async transport, RFC 9457 error mapping. |
| `onenexus-cas-client` | Kiota-generated async client for the CAS Customer API, with a small facade wired to `onenexus-sdk-core` credentials. |
| `onenexus-boto3` | boto3 credential bridge that exchanges OneNexus credentials for temporary S3 credentials through CAS. |
| `onenexus-observability-python` | Contract-backed structured logs and W3C context; [usage and validation](packages/observability/README.md). |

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
bash ../scripts/build-python-wheels.sh --version 0.0.5  # build release wheels for a given version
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
`--version`. Publishing a GitHub release with a tag such as `v0.0.6`
triggers the SDK release workflow, which derives `0.0.6` from the tag and
builds wheels for:

- `onenexus-sdk-core`
- `onenexus-cas-client`
- `onenexus-boto3`
- `onenexus-observability-python`

The workflow runs in parallel with the TypeScript release job, caches uv package
restores, uploads the wheels as a workflow artifact, and attaches them to the
GitHub release that triggered the workflow.

Consumers can install from the release asset URLs directly. For example, for
version `0.0.1`:

```txt
onenexus-sdk-core @ https://github.com/<owner>/<repo>/releases/download/v0.0.1/onenexus_sdk_core-0.0.1-py3-none-any.whl
onenexus-cas-client @ https://github.com/<owner>/<repo>/releases/download/v0.0.1/onenexus_cas_client-0.0.1-py3-none-any.whl
onenexus-boto3 @ https://github.com/<owner>/<repo>/releases/download/v0.0.1/onenexus_boto3-0.0.1-py3-none-any.whl
```

Include the internal OneNexus dependencies your selected package needs. For
example, `onenexus-cas-client` needs `onenexus-sdk-core`, and `onenexus-boto3`
needs both `onenexus-sdk-core` and `onenexus-cas-client`.

### Shared logging package

After the logging package is merged and included in a new SDK release, install
its versioned wheel using the same URL pattern as the SDKs above.
`onenexus-observability-python` includes its logging rules and validators.
The consuming service declares only that wheel and installs its ordinary public dependencies.

See [logging release and consumption](packages/observability/README.md#release-and-consumption)
for the requirements template, version boundaries and validation gates.
