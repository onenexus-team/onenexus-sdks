# `ts/` — TypeScript SDKs

pnpm workspace containing the TypeScript client SDKs for the OneNexus platform.

The credential object system that underpins every client is documented in
[`../README.md`](../README.md). This workspace implements client authentication
and service calls; server-side token validation belongs to the services.

## Packages

| Package | Description |
| --- | --- |
| `@onenexus-team/sdk-core` | `OneNexusSdk`, `ServiceCatalog`, credential primitives (`AccessToken`, `Credentials`, `ClientContext`), `ClientBase`, paging helpers (`paginateByCursor`, `paginateByPageNumber`), Kiota `FetchRequestAdapter` factory + platform middleware pipeline (`ProblemDetailsMiddleware`, `PlatformTransportMiddleware`), RFC 9457 error mapping. |
| `@onenexus-team/sdk-core/node` | Node-only subpath. Exports `WorkloadIdentityFileCredentials` (reads a runtime-mounted token file off disk). |
| `@onenexus-team/cas-client` | Generated client for the Central Auth Service, built from `specs/cas/openapi.json` via Kiota (`1.40.0`) + strict public model post-generation. |
| `@onenexus-team/chronicle-client` | Generated client for the Chronicle Customer Audit History API (`/api/ListAuditEvents`, `/api/GetAuditEvent`), built from `specs/chronicle/openapi.json` via Kiota (`1.40.0`) + strict public model post-generation. |

## Prerequisites

- Node.js > 24.17
- pnpm ≥ 11.7 (pinned via `packageManager` in `package.json`)
- .NET 11 SDK (pinned in `global.json`; only needed for regenerating clients via the shared Kiota tool manifest in `python/dotnet-tools.json` and `scripts/strict-kiota-models.cs`; activated automatically by `source scripts/dev-env.sh`)

## Commands

Run from `ts/`:

```sh
pnpm install              # install workspace dependencies
pnpm typecheck            # run TypeScript 7 (`tsc --noEmit`) across all packages
pnpm lint                 # run type-aware Oxlint across all packages
pnpm build                # bundle ESM + `.d.ts` with tsdown
pnpm test                 # run Vitest across all packages
pnpm package              # sync version, typecheck, lint, build, test, and pack tarballs to .local-packages/
```

`pnpm package` is the single pre-release/local-consumption command. It
synchronizes package versions from `../VERSION`, runs `tsc --noEmit`, type-aware
`oxlint`, builds every package with `tsdown`, runs the package tests, and writes
local tarballs under `ts/.local-packages/`.

## Release packages

Local TypeScript package versions are synchronized from the repository-level
`../VERSION` file before packaging. Pushing an unused stable tag such as
`v1.2.0` on `main` triggers the unified SDK release workflow
(`workflow_dispatch` runs a dry-run build without publishing), which derives
`1.2.0` from the tag and uses it as every release package's version. Do not
pre-create the GitHub Release manually; the workflow builds and tests all
languages, publishes the packages to GitHub Packages' npm registry, and creates
the immutable GitHub Release with all `.tgz` tarballs and `SHA256SUMS`
attached.

Consumers using GitHub Packages need an npm token that can read packages and a
scope mapping for the OneNexus packages:

```sh
@onenexus-team:registry=https://npm.pkg.github.com
//npm.pkg.github.com/:_authToken=${GITHUB_TOKEN_OR_PAT}
```

Then install package versions normally:

```sh
pnpm add @onenexus-team/sdk-core@1.2.0 @onenexus-team/cas-client@1.2.0
```

The generated release also contains tarballs that can be installed directly from
the GitHub release assets when registry consumption is not desired.

## Architecture

The hand-written facade and Kiota-generated request builders/models live in each
service package; shared credentials and the Kiota HTTP middleware pipeline live
in `sdk-core`:

```mermaid
flowchart LR
    subgraph cas["@onenexus-team/cas-client"]
        direction LR
        client["CasClient<br/>(hand-written facade)"]
        gen["src/generated/<br/>(Kiota request builders +<br/>strict public-models.ts)"]
        client -- wraps --> gen
    end

    subgraph core["@onenexus-team/sdk-core"]
        coreNode["Credentials interface + concrete types<br/>(TokenGrantCredentials, PrivateKeyJwtCredentials,<br/>WorkloadIdentityFileCredentials via /node)<br/><br/>ClientBase(config)<br/>— owns ClientContext + Kiota FetchRequestAdapter<br/><br/>createKiotaAdapter(config)<br/>— isolated JSON registries + middleware pipeline:<br/>  1. ProblemDetailsMiddleware (outer)<br/>  2. PlatformTransportMiddleware (auth, clock skew,<br/>     retries with full jitter, timeout, AbortSignal,<br/>     TokenRouteOption)<br/>  3. Custom middlewares (optional)<br/><br/>PlatformError + 9 subclasses + HttpResponseError<br/>(keyed by RFC 9457 'code')"]
    end

    client -- "passes RequestConfiguration<br/>(headers + RequestSignalOption / TokenRouteOption)" --> gen
    gen -- "executes via FetchRequestAdapter" --> coreNode
```

**Call flow for a single CAS RPC** (e.g. `cas.createUser(req)`):

1. `CasClient.createUser` attaches either the caller's `options.idempotencyKey`
   or one freshly generated `X-Nx1-Idempotency-Key` UUID per logical call via
   `this.mutationConfig(options)`. `ClientBase.requestConfig` translates caller
   `{ signal }` into a Kiota `RequestSignalOption` so the middleware pipeline can
   enforce cancellation.
2. Kiota's `FetchRequestAdapter` serializes the request body with its isolated
   `PlatformJsonSerializationWriterFactory` and sends the request through the
   middleware chain created by `createKiotaAdapter`.
3. `ProblemDetailsMiddleware` (outermost) delegates to the rest of the chain and
   inspects the final `Response`. For non-2xx responses with a Problem Details
   body it throws the matching `PlatformError` subclass (otherwise
   `HttpResponseError`).
4. `PlatformTransportMiddleware` manages the retry loop for each logical call:
   - resolves credentials with the client's `ClientContext` inside the retry
     loop and injects `Authorization: Bearer <token>` on every attempt (reusing
     any single-call `TokenRouteOption` origin rewrite when present);
   - composes the caller `AbortSignal` with one logical total deadline
     (`timeoutMs`, default `30_000` ms across credential resolution, HTTP
     attempts, and retry waits) and forwards the signal to `fetch` and OIDC calls;
   - records the server `Date` header in `context.clock` on every response
     (including `401`, service errors, and rejected OIDC exchanges), so
     subsequent credential expiry checks and `private_key_jwt` assertions use
     observed server time;
   - on `401`, invalidates the refused token (`Credentials.invalidate`, see
     [Renewal and rejected tokens](../README.md#renewal-and-rejected-tokens));
     for non-routed requests it then re-resolves credentials and retries once,
     only if the returned token value actually changed;
   - retries `408`, `429`, `500`, `502`, `503`, `504` and transient non-abort
     network errors on replayable requests (`GET`/`HEAD`/`OPTIONS` or requests
     carrying `X-Nx1-Idempotency-Key`), honoring `Retry-After` headers when
     within `maxRetryDelayMs` (otherwise returning the response) and falling back
     to exponential backoff with full jitter
     (`random * min(300 * 2^attempt, maxRetryDelayMs)`, default `maxRetryDelayMs`
     = `5_000 ms`, default `maxRetries` = `2`), reusing the exact same
     idempotency key across retries;
   - fails fast on `StaleCredentialsError`, `AuthenticationError` (including
     OAuth 400 `invalid_grant` / `invalid_client`), caller aborts, and logical
     timeouts.
5. On a 2xx response, Kiota's `FetchRequestAdapter` deserializes the JSON body
   into the typed response object (`Date` instances for OpenAPI `date-time`,
   explicit JSON `null` preserved, `undefined` for `204 No Content`).

`AssumeS3Role` attaches a `TokenRouteOption` so `PlatformTransportMiddleware`
resolves one token for both endpoint selection and authorization, routes
regional tokens to their trusted CAS issuer, and excludes `401` from retries.
The configured `baseUrl` for that operation must be the global `auth.<domain>`
endpoint. Service calls and built-in credentials both honor the caller `AbortSignal`:
aborting a caller's signal stops only that caller's wait without cancelling an
in-flight single-flight token refresh shared by other callers.

## Adding a new service client

Follow this recipe for a new service (using `mlops-client` as the example).

### 1. Spec lives outside this workspace

The OpenAPI spec must already exist at `specs/<service>/openapi.json`.
It is not generated here.

### 2. Register the service in `scripts/generate-ts-clients.sh`

Add a `case` entry for `<service>` in
[`scripts/generate-ts-clients.sh`](../scripts/generate-ts-clients.sh) mapping
it to its package directory (`<service>-client`) and generated client class name
(`<Service>GeneratedClient`). The script runs the pinned Kiota CLI from
`python/dotnet-tools.json` and then executes
[`scripts/strict-kiota-models.cs`](../scripts/strict-kiota-models.cs)
(`--language typescript`) to tighten `src/generated/models/index.ts` in place
and emit the thin `src/generated/public-models.ts` re-export barrel.

### 3. Create the package directory

Copy `packages/cas-client/` to `packages/<service>-client/` (or scaffold from
scratch). Each service-client package contains:

```
packages/<service>-client/
├── package.json
├── tsconfig.json
├── tsdown.config.ts
├── vitest.config.ts
├── src/
│   ├── index.ts       # exports the client class + strict public models
│   ├── client.ts      # hand-written facade class extending ClientBase
│   └── generated/     # Kiota output + public-models.ts — committed
└── test/
```

### 4. Update `package.json`

```jsonc
{
    "name": "@onenexus-team/<service>-client",
    "version": "0.0.0",
    "type": "module",
    "exports": {
        ".": {
            "development": "./src/index.ts", // ← reads source during tsc/vitest
            "types": "./dist/index.d.ts",
            "import": "./dist/index.js",
        },
    },
    "files": ["dist"],
    "publishConfig": {
        "registry": "https://npm.pkg.github.com",
        "exports": {
            ".": {
                "types": "./dist/index.d.ts",
                "import": "./dist/index.js",
            },
        },
    },
    "scripts": {
        "build": "tsdown",
        "typecheck": "tsc --noEmit",
        "lint": "oxlint",
        "test": "vitest run --passWithNoTests",
        "generate": "bash ../../../scripts/generate-ts-clients.sh <service>",
    },
    "dependencies": {
        "@microsoft/kiota-abstractions": "1.0.0-preview.117",
        "@onenexus-team/sdk-core": "workspace:^",
    },
}
```

The `development` condition is what lets sibling workspace packages and
`tsc`/`vitest` read sources without a build step — paired with
`customConditions: ["development"]` in `tsconfig.base.json` and an explicit
`resolve.conditions` in `vitest.config.ts` (step 5 below).

### 5. Configure tsdown, tsconfig, vitest

**`tsdown.config.ts`** — externalize `@onenexus-team/sdk-core` and
`@microsoft/kiota-abstractions` so neither is bundled into the service-client's
`dist`:

```ts
import { defineConfig } from 'tsdown';

export default defineConfig({
    entry: { index: 'src/index.ts' },
    outDir: 'dist',
    format: ['esm'],
    platform: 'neutral',
    fixedExtension: false,
    target: 'es2022',
    dts: true,
    clean: true,
    sourcemap: true,
    treeshake: true,
    failOnWarn: true,
    deps: {
        neverBundle: ['@onenexus-team/sdk-core', '@microsoft/kiota-abstractions'],
    },
});
```

**`tsconfig.json`** — extends the base and includes config files so `tsc` and Oxlint see them:

```jsonc
{
    "extends": "../../tsconfig.base.json",
    "include": ["src/**/*", "test/**/*", "tsdown.config.ts", "vitest.config.ts"],
}
```

**`vitest.config.ts`** — explicit `resolve.conditions` so vitest (Vite under
the hood) honours the `development` export condition the same way `tsc` does:

```ts
import { defineConfig } from 'vitest/config';

export default defineConfig({
    resolve: {
        conditions: ['development', 'import', 'module', 'node', 'default'],
    },
    test: {
        include: ['test/**/*.test.ts'],
        environment: 'node',
        coverage: {
            provider: 'v8',
            include: ['src/**/*.ts'],
            exclude: ['src/generated/**', 'src/**/index.ts'],
            reporter: ['text', 'html'],
        },
    },
});
```

Without this, vitest tries to resolve `@onenexus-team/sdk-core` to `dist/index.js`,
which may not exist or be stale. With it, vitest reads from source.

### 6. Run codegen

```sh
pnpm install                                   # picks up the new package
pnpm --filter @onenexus-team/<service>-client run generate
```

The generated files land under `src/generated/`. **Commit them.** The root-level
`pnpm package` command regenerates every service client before build/test/package,
so spec drift shows up as a generated-code diff.

### 7. Write `src/client.ts` and `src/index.ts`

Hand-written facade class binding the generated Kiota request builders. See
`packages/cas-client/src/client.ts` for the template. The shape:

```ts
import { ClientBase, type PlatformMutationOptions, type PlatformRequestOptions, type ServiceClientOptions } from '@onenexus-team/sdk-core';
import { create<Service>GeneratedClient, type <Service>GeneratedClient } from './generated/<service>GeneratedClient.js';
import type { SomethingRequest, SomethingResponse } from './generated/public-models.js';

export type <Service>ClientConfig = ServiceClientOptions;

export type <Service>RequestOptions = PlatformRequestOptions;
export type <Service>MutationOptions = PlatformMutationOptions;

export class <Service>Client extends ClientBase {
    private readonly api: <Service>GeneratedClient;

    constructor(config: <Service>ClientConfig) {
        super(config, { name: '<service>', defaultEndpoint: 'https://<service>.onenexus.cloud' });
        this.api = create<Service>GeneratedClient(this.adapter);
    }

    // One wrapper per operation. Method names follow the OpenAPI operationId.
    createSomething = (
        req: SomethingRequest,
        options?: <Service>RequestOptions,
    ): Promise<SomethingResponse> =>
        this.required<SomethingResponse>(
            this.api.api.createSomething.post(req, this.requestConfig(options)),
        );
}
```

`ServiceClientOptions` includes `credentials`, optional `sdk?: OneNexusSdk`, and optional `baseUrl?: string`. Shared transport and endpoint settings live on `OneNexusSdk`:

- `endpoints?` (`ServiceCatalog` mapping case-insensitive service names to base URLs)
- `context?` for sharing a `ClientContext` (clock + `refreshLeewayMs`, default `30_000` ms)
- `timeoutMs?` (logical total deadline in milliseconds covering OIDC, attempts, and retry waits; default `30_000`, `Infinity` disables)
- `maxRetries?` (default `2`)
- `maxRetryDelayMs?` (default `5_000`)
- `fetch?` (custom Fetch-compatible function used by both service calls and OIDC requests)
- `middlewares?` (array of `PlatformMiddlewareFactory` factories instantiated once per client)

`src/index.ts` re-exports the client class and strict public models (including
companion enum runtime values and types):

```ts
export { <Service>Client, type <Service>ClientConfig, type <Service>RequestOptions } from './client.js';
export * from './generated/public-models.js';
```

For operations with a required `X-Nx1-Idempotency-Key` header, accept
`PlatformMutationOptions` and pass `this.mutationConfig(options)` (which accepts
an optional caller-supplied `idempotencyKey` or generates one UUID per call):

```ts
this.required<CreateUserResponse>(
    this.api.api.createUser.post(req, this.mutationConfig(options)),
);
```

The key must be created outside transport retry middleware so retries reuse it.

### 8. Register the package for releases

Add the new package's `package.json` path to `packagePaths` in
[`scripts/sync-ts-package-versions.mjs`](../scripts/sync-ts-package-versions.mjs),
add it to `scripts/build-sdk-artifacts.sh` and `EXPECTED["typescript"]` in
[`scripts/verify-sdk-artifacts.py`](../scripts/verify-sdk-artifacts.py), and
add it to `NPM_PACKAGES` in
[`scripts/sdk-release-ops.py`](../scripts/sdk-release-ops.py) after any
packages it depends on. These lists are explicit; creating a workspace
directory does not update them. Keep release packages publishable by omitting
`"private": true` and retaining the `publishConfig` shown above.

### 9. Verify and package

```sh
pnpm install
pnpm package
```

The root `pnpm package` command already picks up the new client package via the
`--filter './packages/*-client'` glob during generation, then builds, tests, and
packs all SDK packages.

## Design notes (gotchas worth remembering)

Captured here so the next service client doesn't rediscover them.

**Tracking note — shared strict-models post-processor (`scripts/strict-kiota-models.cs`):**
Kiota currently emits every model property as optional/nullable across
TypeScript, C#, and Python, even when OpenAPI marks a property `required` and
non-nullable. Its generated TypeScript `models/index.ts` and
`*GeneratedClient.ts` also do not yet compile cleanly under
`exactOptionalPropertyTypes: true` (`TS2412`) and `TS2774`. To preserve
ergonomic, strict public types across languages without hand-editing generated
code, [`scripts/generate-ts-clients.sh`](../scripts/generate-ts-clients.sh)
runs the shared .NET 11 single-file post-processor
[`scripts/strict-kiota-models.cs`](../scripts/strict-kiota-models.cs)
(`--language typescript`) immediately after Kiota to:

1. tighten `required` / non-nullable interface properties **in place** inside
   `src/generated/models/index.ts` and emit a thin `src/generated/public-models.ts`
   re-export barrel (exposing only public model types and companion enum `const`
   + `type` exports while keeping internal Kiota serializers/deserializers
   private); and
2. prepend `// @ts-nocheck` to Kiota's internal `models/index.ts` and
   `*GeneratedClient.ts` while keeping `public-models.ts` and all hand-written
   code strictly typechecked.

**When to eliminate this tool:** Track the upstream Microsoft Kiota feature
requests below. Once Kiota ships native strict required/non-nullable model
generation across TypeScript, C#, and Python (and
`exactOptionalPropertyTypes`-clean TypeScript output), delete
`scripts/strict-kiota-models.cs`, remove its invocations from
`scripts/generate-ts-clients.sh`, `scripts/generate-dotnet-clients.sh`, and
`scripts/generate-python-clients.sh`, and re-export TypeScript models directly
from `./generated/models/index.js`:

- <https://github.com/microsoft/kiota/issues/3911> (Kiota v2.0 — non-nullable / required properties)
- <https://github.com/microsoft/kiota/issues/3492> (Kiota v3.0 — schema nullability / stricter model generation)

**Why a wrapper class around the Kiota generated client?** Kiota generates fluent
URL-shaped request builders (`api.api.createUser.post(...)`) that return
`Promise<T | undefined>` and expose Kiota `RequestConfiguration` internals.
`ClientBase` owns _this consumer's_ credentials, `baseUrl`, retry policy, and
`ClientContext`, while `CasClient` exposes a flat,
auto-bound RPC surface, generate per-call `X-Nx1-Idempotency-Key` headers, and
unwrap required responses via `this.required(...)`.

**Why `--serializer none --deserializer none` during Kiota generation?** Passing
TypeScript package names to Kiota's `--serializer` CLI flag does not emit valid
imports, and relying on Kiota's global default registries leaks state across
clients. Instead, `createKiotaAdapter` registers `PlatformJsonParseNodeFactory`
and `PlatformJsonSerializationWriterFactory` into fresh, per-client
`ParseNodeFactoryRegistry` and `SerializationWriterFactoryRegistry` instances so
every client is completely isolated while preserving explicit JSON `null`,
quoted decimal integer values, and plain-object untyped payloads.

**Why keep Kiota's default `--additional-data true`?** OpenAPI free-form object
schemas (such as `JsonElement` in CAS policies) rely on Kiota's
`AdditionalDataHolder` (`additionalData`) internally to round-trip arbitrary
JSON keys; the public facades expose plain `Record<string, unknown>` payloads
and translate at the client boundary.

**What retry policy do clients use?** `PlatformTransportMiddleware` retries
statuses `408`, `429`, `500`, `502`, `503`, and `504` and transient non-abort
network errors on replayable requests (safe methods `GET`/`HEAD`/`OPTIONS` or
requests carrying `X-Nx1-Idempotency-Key`), with default `maxRetries` `2`,
honoring `Retry-After` headers when within `maxRetryDelayMs` (default `5_000 ms`)
and otherwise using exponential backoff (`300 ms * 2^(attempt - 1)`) with full
jitter capped at `maxRetryDelayMs`. On `401`, it invalidates the refused token,
then re-resolves credentials at most once per call and retries only when the
access token changed. Configure
`maxRetries`, `maxRetryDelayMs`, and `timeoutMs` on `new OneNexusSdk({ ... })`
and pass `{ sdk }` to service clients. `AssumeS3Role` attaches a
`TokenRouteOption` that excludes `401` from retries and reuses the token chosen
for routing throughout the call.

**Why the `"development"` export condition?** Lets `tsc`, `oxlint`, and `vitest`
read `@onenexus-team/sdk-core` (and future workspace packages) directly from source
during development. No build-before-typecheck dance, no stale `dist/`. Set in
three places:

- `tsconfig.base.json` → `customConditions: ["development"]`
- Each package's `package.json` → `"development"` key first in `exports`
- Each service-client's `vitest.config.ts` → `resolve.conditions: ['development', ...]`

External consumers (after `pnpm pack` / publish) don't have `customConditions`
set, so they fall through to `types` + `import` and get the built `dist/` —
correct behaviour.

**Why `deps.neverBundle: ['@onenexus-team/sdk-core', '@microsoft/kiota-abstractions']` in tsdown?**
Don't bundle shared runtime peers into the service-client's `dist`. Consumers
install them via dependencies so auth, HTTP middleware, and Kiota abstractions
live in one place at runtime.

**Why is `WorkloadIdentityFileCredentials` on a `/node` subpath?** It's the
only credential that reads from `node:fs/promises` (the runtime-mounted identity
token file). Putting it behind `@onenexus-team/sdk-core/node` means SPA bundles
can't accidentally include it; every other credential works in both runtimes
via Web Crypto.

## Status

- `@onenexus-team/sdk-core` owns the credential primitives, `ClientBase`, Kiota
  `FetchRequestAdapter` + middleware pipeline (`ProblemDetailsMiddleware`,
  `PlatformTransportMiddleware`), and Problem Details error mapping.
- `@onenexus-team/cas-client` extends `ClientBase` and binds Kiota-generated
  request builders to the shared adapter.
- `@onenexus-team/chronicle-client` extends `ClientBase` and binds Kiota-generated
  Chronicle audit-history request builders to the shared adapter.
- Token exchange is not currently exported as an SDK credential type.
