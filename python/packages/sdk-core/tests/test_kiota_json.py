from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from kiota_abstractions.serialization import (
    AdditionalDataHolder,
    Parsable,
    ParseNode,
    SerializationWriter,
)

from onenexus_sdk_core import PlatformJsonParseNode, PlatformJsonParseNodeFactory


@dataclass
class _OpenModel(AdditionalDataHolder, Parsable):
    additional_data: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> _OpenModel:
        return _OpenModel()

    def get_field_deserializers(self) -> dict[str, Callable[[ParseNode], None]]:
        return {}

    def serialize(self, writer: SerializationWriter) -> None:
        writer.write_additional_data_value(self.additional_data)


def test_platform_json_parse_node_preserves_strings_and_callbacks() -> None:
    payload = {
        "effectiveDate": "2026-12-20",
        "expiresAt": "2026-12-31T23:59:59.123456Z",
        "userId": "0193fabc-1234-7def-abcd-1234567890ef",
        "nested": {"list": ["a", 1, True, None]},
    }
    factory = PlatformJsonParseNodeFactory()
    root = factory.get_root_parse_node(
        "application/json; charset=utf-8", json.dumps(payload).encode("utf-8")
    )
    seen: list[str] = []
    root.on_before_assign_field_values = lambda _v: seen.append("before")
    root.on_after_assign_field_values = lambda _v: seen.append("after")

    parsed = root.get_object_value(_OpenModel)
    assert parsed.additional_data == payload
    assert json.loads(json.dumps(parsed.additional_data)) == payload
    assert seen == ["before", "after"]

    child = root.get_child_node("nested")
    assert isinstance(child, PlatformJsonParseNode)
    assert child.on_before_assign_field_values is root.on_before_assign_field_values
    assert child.on_after_assign_field_values is root.on_after_assign_field_values


def test_platform_json_parse_node_rejects_wrong_structural_types() -> None:
    with pytest.raises(ValueError, match="Expected JSON object"):
        PlatformJsonParseNode([]).get_object_value(_OpenModel)

    with pytest.raises(ValueError, match="Expected JSON array"):
        PlatformJsonParseNode("not-a-list").get_collection_of_object_values(_OpenModel)

    with pytest.raises(ValueError, match="Expected JSON array"):
        PlatformJsonParseNode({"a": 1}).get_collection_of_primitive_values(str)
