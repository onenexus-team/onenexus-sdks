# `onenexus-chronicle-client`

Typed async client for the OneNexus Chronicle Customer Audit History API
(`/api/ListAuditEvents` and `/api/GetAuditEvent`), the Python counterpart of
`@onenexus-team/chronicle-client` and `OneNexus.Sdk.Chronicle`.

- `ChronicleClient` (hand-written, in `client.py`) is the flat facade wired to
  `onenexus-sdk-core` (`OneNexusSdk`, `Credentials`, `ServiceCatalog`,
  `paginate_by_cursor`, and `PlatformError` parsing).
- `generated/` holds the committed Microsoft Kiota output produced from
  `specs/chronicle/openapi.json`. **Do not edit by hand.**

To query both global (`https://chronicle.<domain>`) and regional
(`https://chronicle.<region>.<domain>`) Chronicle deployments, construct one
`ChronicleClient` per origin sharing the same `OneNexusSdk` and `Credentials`.

## Regenerate

From the repository root:

```sh
source scripts/dev-env.sh
bash scripts/generate-python-clients.sh chronicle
```

Commit the regenerated `generated/` diff.

## Usage

```python
from datetime import UTC, datetime, timedelta

from onenexus_chronicle_client import ChronicleClient, ListAuditEventsRequest
from onenexus_sdk_core import OneNexusSdk


async def main() -> None:
    async with OneNexusSdk() as sdk:
        credentials = sdk.create_private_key_jwt_credentials(...)
        async with ChronicleClient(
            base_url="https://chronicle.onenexus.cloud",
            credentials=credentials,
            sdk=sdk,
        ) as chronicle:
            now = datetime.now(UTC)
            page = await chronicle.list_audit_events(
                ListAuditEventsRequest(
                    from_=(now - timedelta(days=7)).isoformat().replace("+00:00", "Z"),
                    to=now.isoformat().replace("+00:00", "Z"),
                    service="CAS",
                    page_size=50,
                )
            )
            for item in page.items:
                print(item.occurred_at, item.service, item.action, item.outcome)
```
