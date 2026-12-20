# OneNexus SDKs

## Install packages from GitHub Packages

TypeScript SDK packages are published to the OneNexus GitHub Packages npm
registry. To install them from a consuming application, configure npm for the
`@onenexus-team` scope before running your package manager.

Add your GitHub personal access token and scope mapping to your home `.npmrc`
(`~/.npmrc`):

```ini
@onenexus-team:registry=https://npm.pkg.github.com
//npm.pkg.github.com/:_authToken=<YOUR_GITHUB_PAT>
always-auth=true
```

Use a personal access token with `read:packages` access; if the package or
repository is private, the token may also need repository read access. Do not
commit token values to source control.

Then install the packages normally:

```sh
pnpm add @onenexus-team/sdk-core @onenexus-team/cas-client
```

Python SDK packages are distributed as wheel assets on GitHub releases rather
than through the npm registry. See [`python/README.md`](python/README.md) for
the direct wheel URL format.

This repository contains the client SDKs that apps use to call OneNexus platform services.

## Client convention & generation

The SDKs expose typed operations for OneNexus services. CAS customer operations
usually use `POST /api/<OperationName>` with a JSON request and response, for example:

```http
POST /api/CreateUser HTTP/1.1
Host: auth.acme.com
Authorization: Bearer <access-token>
Content-Type: application/json
X-Nx1-Idempotency-Key: 0193fabc-1234-7def-abcd-1234567890ab

{
    "email": "a@b.c",
    "displayName": "A B"
}
```

```http
HTTP/1.1 200 OK
Content-Type: application/json

{
    "user": {
        "userId": "0193fabc-1234-7def-abcd-1234567890ab",
        "userUri": "onenexus:user/0193fabc-1234-7def-abcd-1234567890ab",
        "tenantId": "0193fabc-1234-7def-abcd-1234567890ac",
        "email": "a@b.c",
        "displayName": "A B",
        "emailConfirmed": false,
        "createdAt": "2026-05-13T10:00:00Z"
    }
}
```

The committed OpenAPI specs define each operation's path, request, response, and
required headers. Account profile updates use `/account/profile`. The MLOps client uses public RPC paths under `/api/v1/<Domain>/<Operation>`,
plus the GET routes in `specs/mlops/openapi.json`.

CAS failures use RFC 9457 Problem Details. Successful operations usually return
JSON, but some, such as `ResendUserInvitation` and `RemoveUser`, return no body.
Every CAS operation requires a CAS bearer token. Invitations are accepted on
CAS's own invitation page, not through the API.
The current CAS specs and generated clients do not use `X-Api-Version`.

Mutation operations that require `X-Nx1-Idempotency-Key` receive a new key from
the hand-written client wrapper. The same key is retained for transport retries
within that call. A separate method invocation gets a new key by default. All
three language SDKs (.NET, TypeScript, and Python) also accept an explicit key
to replay the same logical request. There is no `clientToken` request-body field
for these operations.

Applications construct a client with a service URL and credentials (or via a
shared `OneNexusSdk` host), then call its typed methods. This **TypeScript**
function performs the request above using credentials supplied by the application:

```typescript
import { CasClient, type CreateUserRequest, type CreateUserResponse } from '@onenexus-team/cas-client';
import type { Credentials } from '@onenexus-team/sdk-core';

async function inviteUser(credentials: Credentials): Promise<CreateUserResponse> {
    const cas = new CasClient({ baseUrl: 'https://auth.acme.com', credentials });
    const request: CreateUserRequest = { email: 'a@b.c', displayName: 'A B' };
    return await cas.createUser(request);
}
```

And in **Python**:

```python
from onenexus_cas_client import CasClient, CreateUserRequest, CreateUserResponse
from onenexus_sdk_core import Credentials


async def invite_user(credentials: Credentials) -> CreateUserResponse:
    async with CasClient(base_url="https://auth.acme.com", credentials=credentials) as cas:
        return await cas.create_user(CreateUserRequest(email="a@b.c", display_name="A B"))
```

### OpenAPI & Code generation
To make client development quick, we utilize OpenAPI specs and generator tools to generate client SDK for the services.
The OpenAPI specs are published at `specs/<service-name>/openapi.json`.
The client SDK code lives under each language workspace, such as `python/` and `ts/`.
For each language, there is a "core" library that implements shared logic such as credentials, transports, resiliency etc.
and service-specific client library package. 
Refer to README.md file in each language for instructions on how to generate & build the code. 

## Development environment

This repository includes a direnv-compatible activation script for a repo-local
toolchain. On activation it installs the pinned .NET SDK into `.dotnet/`,
installs the pinned Node.js runtime under `.tools/`, installs the pinned pnpm
version into that local Node.js installation, installs the pinned `uv` binary
into `.tools/uv/`, and exports the environment variables needed by the Python
and TypeScript workspaces.

Install and configure direnv on Ubuntu/Debian with bash:

```sh
sudo apt install direnv
echo 'eval "$(direnv hook bash)"' >> ~/.bashrc
exec bash
```

Install and configure direnv on macOS with Homebrew and zsh:

```sh
brew install direnv
echo 'eval "$(direnv hook zsh)"' >> ~/.zshrc
exec zsh
```

Then allow this repository's environment file once:

```sh
direnv allow
```

After that, entering the repository activates the environment automatically.
Without direnv, source the same script manually:

```sh
source scripts/dev-env.sh
```

The script sets `DOTNET_HOME` and `DOTNET_ROOT` to the repository's `.dotnet/`
directory, keeps NuGet packages under `.nuget/`, and keeps uv state under
`.uv-cache/`. Node.js, pnpm, Corepack state when available, and npm caches stay
under `.tools/`. The .NET SDK version is read from `global.json`, the Node.js
version is read from `.node-version`, the pnpm version is read from
`ts/package.json`, and the `uv` version is pinned in `scripts/dev-env.sh`. They
can be overridden with `ONENEXUS_DOTNET_SDK_VERSION`, `ONENEXUS_NODE_VERSION`,
`ONENEXUS_PNPM_VERSION`, and `ONENEXUS_UV_VERSION`.

## Publishing SDK packages

Local SDK versions come from `VERSION`. Pushing an unused stable `vX.Y.Z` tag
on `main` triggers [`.github/workflows/sdk-release.yml`](.github/workflows/sdk-release.yml)
(`workflow_dispatch` runs a dry-run build without publishing). Do not pre-create
the GitHub Release manually; the workflow validates every language, generates
`SHA256SUMS` and build provenance attestations, publishes each registry
destination, and creates the immutable GitHub Release with all artifacts
attached.

| Package | Destination |
|---|---|
| Python SDKs (`sdk-core`, `cas-client`, `chronicle-client`, `boto3`, `nexusai`) | GitHub Release assets |
| TypeScript SDKs (`sdk-core`, `cas-client`, `chronicle-client`) | GitHub npm registry and Release assets |
| .NET SDKs (`Core`, `Cas`, `Chronicle`, `MLOps`) | GitHub NuGet registry and Release assets |
| Go Layer 1 core module (`sdkcore`) | Automatic `go/packages/sdkcore/vX.Y.Z` tag at the SDK commit and Release ZIP |

PR/main checks use the same build workflow without publishing. Existing releases are retained.

For local builds and consumption examples, see [`python/README.md`](python/README.md),
[`ts/README.md`](ts/README.md), and [`dotnet/README.md`](dotnet/README.md).

## Credentials systems

Authenticated platform API calls carry a short-lived bearer token issued by
the Central Auth Service (CAS). The auth architecture defines these scenarios:

| Scenario | Caller | Grant |
|---|---|---|
| 3.1a | A human user via browser / mobile / CLI | Authorization Code + PKCE |
| 3.1b | A customer's backend with a registered keypair | Client Credentials + `private_key_jwt` |
| 3.2  | A platform pod calling another platform service | Custom workload-identity grant with a runtime-mounted token |
| 3.3  | A platform service acting on behalf of a user | Token Exchange (RFC 8693) |
| 3.4  | A customer workload running on the platform | Same mechanics as 3.2, tenant-scoped at CAS |

The credential system gives apps **one mental model and one extension point**
for the grant patterns currently exposed through the SDK. App authors pick the
right credential object for their situation; the SDK does the rest. Interactive
auth flows are owned by login libraries and then handed to the SDK as token
grants.

---

### Core concepts

The model has three shared pieces: a narrow **access-token value**, a
**credential producer**, and a per-client **context**.

#### `AccessToken` — the API value

`AccessToken` is a plain, immutable value carrying only what is needed to call
OneNexus APIs: the bearer token string, token type, and absolute expiry time.
It has **no behavior** and deliberately does not carry grant metadata such as
refresh token, ID token, or scopes.

Design note: **expiry is absolute** (`expiresAt`), not relative (`expires_in`).
Absolute timestamps are unambiguous across process restarts, log records, and
clock observations; relative durations are not.

#### `TokenGrantCredentials` — externally obtained grants

`TokenGrantCredentials` is the credential used when the application already has
a token grant from CAS or from an external login library. It owns the access
token plus optional grant metadata (`refreshToken`, `idToken`, `scopes`). If it
has enough refresh-token configuration, it refreshes transparently when the
access token is near expiry. If the access token is stale and cannot be
refreshed, it raises `StaleCredentialsError`.

Interactive Authorization Code + PKCE is handled outside the service SDKs, for
example by `oidc-client-ts` in TypeScript browser applications. The resulting
grant can be wrapped in `TokenGrantCredentials`; there is no separate
authorization-code credential type in the service SDKs.

#### `Credentials` — the producer interface

`Credentials` is the interface every credential source implements:

```typescript
resolve(context: ClientContext, signal?: AbortSignal): Promise<AccessToken>
```

Active implementations cache tokens and coordinate concurrent refreshes so
callers share one refresh. `ClientContext` supplies the clock used for expiry
decisions. Python credentials expose both async `resolve(context)` and
`resolve_sync(context)` for synchronous integrations such as boto3, coordinating
async and sync refreshes so they do not race.

TypeScript service calls and built-in credentials honor the caller's
`AbortSignal` during discovery, refresh, and API requests, while keeping a
shared in-flight refresh alive for other callers if one caller aborts. Python
async credentials use normal `asyncio` task cancellation with the same
caller-isolated single-flight semantics.

#### Renewal and rejected tokens

Every built-in credential caches its access token with the same rules in every
language. Two moments before expiry matter, each clamped to half the token's
lifetime when the lifetime is known: the **renewal window** opens 5 minutes
before expiry, and the **refresh leeway** (30 seconds by default, see
`ClientContext`) is the last stretch in which a token is no longer used.

| Time left on the cached token | What resolving does |
| --- | --- |
| More than 5 minutes | Returns it. |
| 5 minutes down to the refresh leeway | Returns it at once. If the credential can refresh, no refresh is running, and no refresh failed in the last 10 seconds, it starts one that the caller does not wait for. A failed renewal reaches no caller: the token stays in use, and the next caller at least 10 seconds later tries again. |
| The refresh leeway or less, no token, or a rejected token | Every caller waits for one shared refresh and gets its token or its error. |

So an outage of the token source (CAS, or the SPIRE agent behind a workload
identity) that starts and ends inside the renewal window fails no request, and
no request waits for a routine renewal. A refresh leeway of 5 minutes or more
leaves no renewal window. Python's `resolve_sync()` has nothing to run a renewal
in the background, so the synchronous caller that starts one runs it and waits for
it, and still gets the current token if it fails; other callers do not wait.

A service can refuse a token before it expires: CAS removed the key that signed
it, or the grant behind it was revoked. **Invalidating** the token tells the
credential so (`invalidate(token)`; `Invalidate` in .NET and Go, where it is the
optional `Invalidator` interface). If the token is still the cached one, was
obtained at least 10 seconds ago, and the credential can get another, the
credential stops using it and the next resolve waits for a new one. A refresh
token is kept. Otherwise invalidating does nothing; it never throws, blocks or
starts a refresh itself.

- The 10-second age bounds token requests to one per 10 seconds per credential
  when a new token does not cure the refusal (a revoked role binding, a
  misconfigured service).
- A credential that cannot refresh (a static token, a grant without a refresh
  token) ignores it: dropping a token it cannot replace would turn one service's
  `401` into `StaleCredentialsError` on every later call.

SDK transports invalidate the token of every `401` response before their one
re-resolve-and-retry, so the retry carries a new token. The Go `Transport` does
not retry: it invalidates, and the next request gets a new token. Code that
sends the token itself, for example over gRPC, invalidates it on its own `401`
or `UNAUTHENTICATED`.

TypeScript clients use the shared Kiota `FetchRequestAdapter` with custom
platform middleware (`ProblemDetailsMiddleware` and `PlatformTransportMiddleware`).
Python clients (`ClientBase` and Kiota-backed clients like `CasClient`) share the
same `onenexus_sdk_core.http.transport` pipeline (`send_authorized_request`).
Both default to a `30s` logical request timeout, up to 2 retries with exponential
backoff and full jitter capped at 5 seconds (`Retry-After` honored when within
the backoff cap), `401` retry only when re-resolving credentials after
invalidating the refused token produces a new token, and replay-safe retry gating (`GET`/`HEAD`/`OPTIONS` or requests carrying
`X-Nx1-Idempotency-Key`, plus pre-transmission connection failures in Python).
`AssumeS3Role` resolves one token for both routing and authorization and does not
retry `401` responses.

Two credential errors are part of the contract:

- **`StaleCredentialsError`** — the held token is stale by expiry rules and the
  current credential cannot refresh it itself.
- **`AuthenticationError`** — a refresh or mint attempt was rejected by the
  authentication authority. Retrying the same credential source is not expected
  to recover.

#### `ClientContext` and `Clock`

Each service client owns a `ClientContext` containing a clock corrected by
observed server time and a preemptive refresh window, defaulting to 30 seconds
(clamped to half the token lifetime for short-lived tokens). TypeScript uses
`clock.serverNow()` and `refreshLeewayMs`; Python uses `clock.server_now()` and
a `timedelta` named `refresh_leeway`. Both languages' transports and OIDC
exchanges record response `Date` headers in this clock, including on error
responses.

Applications can share a `ClientContext`, HTTP transport, retry defaults, and
service endpoint catalog across credentials and service clients via `OneNexusSdk`
(available in .NET, TypeScript, and Python). Both languages'
`TokenGrantCredentials` also accept a credential-specific refresh-window override.

---

#### The concrete credential types

The currently supported credential types are:

- **`TokenGrantCredentials`** — wraps an externally obtained token grant and,
  when configured with a refresh token plus issuer/client metadata, refreshes
  it transparently.

- **`PrivateKeyJwtCredentials`** — Scenario 3.1b. Holds a private key
  registered with CAS, signs short-lived client assertions for the Client
  Credentials grant, and caches the resulting access token.

- **`WorkloadIdentityFileCredentials`** — Scenarios 3.2 and 3.4. Reads a
  runtime-mounted identity token from disk on each CAS exchange (on Kubernetes,
  the projected ServiceAccount token), presents it under the custom workload-identity
  grant, and caches the resulting access token until shortly before expiry.

Scenario 3.3 token exchange remains part of the auth architecture, but there is
no token-exchange credential type in the SDK yet. It will be added when the CAS
token-exchange contract is ready to expose through the client libraries.

### Use cases (pseudocode)

The pseudocode below is illustrative. Field names, constructor shapes, and
imports are not fixed by this document.

#### Scenario 3.1a — interactive browser flow
Please use https://github.com/authts/oidc-client-ts library for this flow. 

#### Scenario 3.1b — customer backend with a registered keypair

```typescript
let credentials = new PrivateKeyJwtCredentials({
    issuer:       "https://auth.example.com",
    clientId:     "acme-overnight-batch",
    audience:     "inference-api",
    scopes:       ["inference:run"],
    signingKey:   loadPrivateKey("/etc/secrets/acme.pem"),
    signingKeyId: "acme-2025-01",
})

let inference = new InferenceClient({ baseUrl: ..., credentials })
```

#### Scenario 3.2 — pod calling another platform service

```typescript
let credentials = new WorkloadIdentityFileCredentials({
    issuer:    env.CAS_ISSUER,
    tokenPath: "/var/run/secrets/onenexus/token",
    audience:  "datastore-api",
    scopes:    ["datastore:read"],
})

let datastore = new DatastoreClient({
    baseUrl:     env.DATASTORE_URL,
    credentials: credentials,
})

await datastore.query(...)
```

#### Scenario 3.3 — on-behalf-of a user

Token exchange is not exposed as a credential type yet. Until CAS's RFC 8693
surface is ready for SDK consumption, services that need on-behalf-of behavior
should use the service-specific CAS API/flow documented by the auth platform
team rather than constructing SDK credentials directly.
