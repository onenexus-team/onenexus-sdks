from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from onenexus_sdk_core import AccessToken, TokenGrantCredentials

from onenexus_cas_client import (
    CasClient,
    PublishPolicyRequest,
    PublishPolicyResponse,
    UpdatePolicyRequest,
)
from onenexus_cas_client.generated.models.authorization_policy_publication_disposition import (
    AuthorizationPolicyPublicationDisposition,
)
from onenexus_cas_client.generated.models.json_element import JsonElement


def _credentials() -> TokenGrantCredentials:
    return TokenGrantCredentials(
        token=AccessToken(
            access_token="at-static",
            token_type="Bearer",
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )


async def test_rejected_policy_responses_preserve_null_content_state_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path in ("/api/PublishPolicy", "/api/UpdatePolicy")
        return httpx.Response(
            200,
            json={
                "disposition": "Rejected",
                "reasonCode": "invalid_policy",
                "diagnostics": ["Action is required."],
                "contentStateToken": None,
            },
            headers={"content-type": "application/json"},
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        base_url="https://cas.test",
    ) as http_client:
        cas = CasClient(
            base_url="https://cas.test",
            credentials=_credentials(),
            http_client=http_client,
        )
        publish_result = await cas.publish_policy(
            PublishPolicyRequest(name="object-reader", document=JsonElement())
        )
        update_result = await cas.update_policy(
            UpdatePolicyRequest(
                name="object-reader",
                document=JsonElement(),
                expected_content_state_token="state-1",
            )
        )

    assert publish_result.disposition == AuthorizationPolicyPublicationDisposition.Rejected
    assert publish_result.reason_code == "invalid_policy"
    assert publish_result.diagnostics == ["Action is required."]
    assert publish_result.content_state_token is None

    assert update_result.disposition == AuthorizationPolicyPublicationDisposition.Rejected
    assert update_result.reason_code == "invalid_policy"
    assert update_result.diagnostics == ["Action is required."]
    assert update_result.content_state_token is None


def test_required_nullable_field_remains_required_in_constructor() -> None:
    with pytest.raises(TypeError):
        PublishPolicyResponse(  # type: ignore[call-arg]
            disposition=AuthorizationPolicyPublicationDisposition.Rejected,
            reason_code="invalid_policy",
            diagnostics=[],
        )
