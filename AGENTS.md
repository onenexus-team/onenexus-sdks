# AGENTS.md — OneNexus SDKs

Guidance for AI coding agents working in the standalone OneNexus SDK repository.

## Repository shape

- `README.md` documents the language-agnostic SDK architecture and credential model.
- `tests/logging/` owns shared behavior scenarios and the independent result checker.
- Each language logging package owns its `schema.json`. Update all four schemas together; shared tests compare their parsed JSON for equality and run the same behavior scenarios across languages.
- `specs/` contains committed OpenAPI specifications used for code generation.
- `python/` is a `uv` workspace for Python SDK packages.
- `ts/` is a `pnpm` workspace for TypeScript SDK packages.
- `go/packages/sdkcore/` is the stdlib-only Go Layer 1 SDK core module (`SDK`, `ServiceCatalog`, `Transport`, `AuthorizedClient`, endpoint validation, `TokenCache`, `TokenGrantCredentials`, `PrivateKeyJWTCredentials`, `WorkloadIdentityCredentials`, `SubjectTokenFromFile`, `AuthenticationError`, `OIDCError`, `ErrIssuerMismatch`). Run `bash scripts/check-go-sdkcore.sh`.
- `go/packages/observability/` is the opt-in Go `slog` and trace-context module. Run `bash scripts/check-go-observability.sh`.
- `dotnet/OneNexus.Sdk.slnx` groups the .NET CAS, CAS Support and MLOps clients and their shared credentials under `src/`, with corresponding projects under `tests/`. Run `bash scripts/check-dotnet-clients.sh`.
- `dotnet/packages/observability/` contains the self-contained `ILogger` package, source, unit tests and local integration probes; run `bash scripts/check-dotnet-observability.sh`.

## Core rules

1. SDK changes affect downstream apps. Keep changes minimal, versionable, and covered by tests.
2. Apps must consume SDKs through package artifacts/version pins, not by importing source paths.
3. Every new SDK function needs unit tests in the corresponding package `tests/` or `test/` directory.
4. Do not add a new package manager, framework, or third-party dependency unless the existing workspace cannot solve the problem.
5. No secrets in code, config, tests, docs, or commit messages. If you find hardcoded credentials, stop and tell the user.
6. Do not publish packages (`npm publish`, `pnpm publish`, `uv publish`, etc.) unless explicitly asked.

## Common commands

Run Python commands from `python/`:

```sh
uv sync --all-extras
uv run pytest
uv run mypy packages
uv run ruff check .
```

Run TypeScript commands from `ts/`:

```sh
pnpm install
pnpm package
```

## Logging and SDK release checks

```sh
python3 -m unittest discover -s tests/logging -p 'test_*.py'
python3 scripts/test-sdk-release.py
bash scripts/build-sdk-artifacts.sh python
bash scripts/build-sdk-artifacts.sh typescript
bash scripts/build-sdk-artifacts.sh dotnet
bash scripts/build-sdk-artifacts.sh go
```

Use fresh artifact output directories for a full build. Run language checks independently while iterating.
SDK release tag `vX.Y.Z` on `main` triggers the unified `sdk-release.yml` workflow (`workflow_dispatch` runs a dry-run build without publishing) and assigns `X.Y.Z` to every SDK package (including `nexusai`, Go `sdkcore`, and all four logging packages). Go also needs the automatically created `go/packages/observability/vX.Y.Z` and `go/packages/sdkcore/vX.Y.Z` module tags at the same commit. There is no separate logging-contract or `nexusai` release workflow.
Never delete or replace already published packages/tags. Publishing still requires explicit user authorization.
Applications consume installed packages, never repository source overrides. Test source and installed artifacts before publication. Shared scenarios must call actual logging/context APIs; passing these checks does not prove live service adoption.
Keep package probes under the language's test/integration directory. SDK checks run locally without service credentials or clusters; live end-to-end raw_tests belong in consuming service repositories.
