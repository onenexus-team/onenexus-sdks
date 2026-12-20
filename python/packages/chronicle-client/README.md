# `onenexus-chronicle-client`

Typed async client for the OneNexus Chronicle Customer Audit History API
(`/api/ListAuditEvents` and `/api/GetAuditEvent`), built directly on
`onenexus-sdk-core`'s `ClientBase` (no Kiota runtime dependency).

To query both global (`https://chronicle.<domain>`) and regional
(`https://chronicle.<region>.<domain>`) Chronicle deployments, construct one
`ChronicleClient` per origin sharing the same `OneNexusSdk` and `Credentials`.

## Usage

```python
from datetime import UTC, datetime, timedelta

from onenexus_chronicle_client import ChronicleClient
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
            async for item in chronicle.list_all_audit_events(
                start=now - timedelta(days=7),
                end=now,
                service="CAS",
                page_size=50,
            ):
                print(item.occurred_at, item.service, item.action, item.outcome)
```
