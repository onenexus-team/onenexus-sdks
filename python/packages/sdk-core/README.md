# `onenexus-sdk-core`

Credential primitives, an async HTTP transport, and a Kiota adapter for OneNexus
Python SDKs. The Python counterpart of `@onenexus-team/sdk-core`.

The language-agnostic credential design is documented in
the [repository README](https://github.com/onenexus-team/onenexus-sdks/blob/main/README.md).

## Design

- **Interfaces are `typing.Protocol`** (PEP 544). `Credentials`, `Clock`, and the
  transport `Transport` are structural protocols — implementations satisfy them
  without inheriting. `Credentials` and `Clock` are `@runtime_checkable`.
- **Async-first, sync-capable credentials.** SDK clients use `resolve()`, while sync-only integrations such as botocore use the same credential object through `resolve_sync()`.
- **Absolute expiry.** `AccessToken.expires_at` is a timezone-aware `datetime`.
- **Server-clock skew correction.** The transport records the server `Date`
  header into the per-client `Clock`, so credential expiry checks use server time.

## Credential types

| Class                                  | Scenario | Behaviour |
| -------------------------------------- | -------- | --------- |
| `TokenGrantCredentials`                | seeded   | Wraps an externally obtained grant; refreshes via refresh token when configured. |
| `PrivateKeyJwtCredentials`             | 3.1b     | Signs `private_key_jwt` client assertions for the client-credentials grant. |
| `WorkloadIdentityFileCredentials`           | 3.2/3.4  | Exchanges a runtime-mounted token file under the custom workload-identity grant. |

All three cache the access token, share one refresh among concurrent async and
sync callers, and raise `StaleCredentialsError` / `AuthenticationError` per the
credential contract.

### Renewal and rejected tokens

The built-in credentials follow the shared rules in
[Renewal and rejected tokens](https://github.com/onenexus-team/onenexus-sdks/blob/main/README.md#renewal-and-rejected-tokens).
From 5 minutes before expiry (at most half the token's lifetime) until the refresh
leeway, `resolve()` returns the current token at once and starts one renewal in the
background, if the credential can refresh, no refresh is running, and none failed in
the last 10 seconds. `resolve_sync()` has nothing to run a renewal in, so the
synchronous caller that finds the token due runs it and waits for it, and still gets
the current token if it fails; every other caller gets the current token at once.

When a service refuses a token, `invalidate(token)` on `TokenGrantCredentials`,
`PrivateKeyJwtCredentials`, and the workload-identity credentials makes the next
resolve wait for a new one. It acts only if the token is still the cached one, is at
least 10 seconds old, and the credential can refresh; the refresh token is kept.
Otherwise it does nothing, and it never raises, blocks, or starts a refresh. The
transport behind `ClientBase` and the Kiota adapter calls it on every `401`, even
one it does not retry. Code that sends the token itself should call it on its own
`401`. `invalidate` is optional and not part of the `Credentials` protocol, so
custom credentials without it keep working.

## Building a service client

For a client using the core transport directly, subclass `ClientBase` and bind
operations to `request`. This provides `RetryConfig` and `PlatformError` mapping.
The existing `CasClient` instead uses `create_kiota_request_adapter` with Kiota's
generated request builders and error models; see its
[package README](../cas-client/README.md).

The following example assumes application-defined `CreateThingRequest` and
`CreateThingResponse` types with `to_dict()` and `from_dict()` methods:

```python
from onenexus_sdk_core import ClientBase


class ExampleClient(ClientBase):
    async def create_thing(self, request: CreateThingRequest) -> CreateThingResponse:
        response = await self.request("POST", "/api/CreateThing", json=request.to_dict())
        return CreateThingResponse.from_dict(response.json())
```

```python
import asyncio
from datetime import datetime, timedelta, timezone

from onenexus_sdk_core import AccessToken, TokenGrantCredentials


async def main() -> None:
    credentials = TokenGrantCredentials(
        token=AccessToken(
            access_token="...",
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        ),
    )
    async with ExampleClient(base_url="https://auth.acme.com", credentials=credentials) as client:
        ...


asyncio.run(main())
```
