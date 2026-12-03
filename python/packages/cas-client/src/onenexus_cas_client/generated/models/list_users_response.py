# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .tenant_user_summary import TenantUserSummary

@dataclass(kw_only=True)
class ListUsersResponse(Parsable):
    """
    Response body for `POST /api/ListUsers`.
    """
    # Cursor for the next page, if one exists.
    after: Optional[str] = None
    # Cursor for the previous page, if one exists.
    before: Optional[str] = None
    # Users in the caller's tenant, ordered by user id. Deleted users are not listed.
    items: list[TenantUserSummary]
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ListUsersResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ListUsersResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ListUsersResponse.__new__(ListUsersResponse)
        for _f in fields(ListUsersResponse):
            if _f.default is not MISSING:
                setattr(instance, _f.name, _f.default)
            elif _f.default_factory is not MISSING:
                setattr(instance, _f.name, _f.default_factory())
        return instance
    
    def get_field_deserializers(self,) -> dict[str, Callable[[ParseNode], None]]:
        """
        The deserialization information for the current model
        Returns: dict[str, Callable[[ParseNode], None]]
        """
        from .tenant_user_summary import TenantUserSummary

        from .tenant_user_summary import TenantUserSummary

        fields: dict[str, Callable[[Any], None]] = {
            "after": lambda n : setattr(self, 'after', n.get_str_value()),
            "before": lambda n : setattr(self, 'before', n.get_str_value()),
            "items": lambda n : setattr(self, 'items', n.get_collection_of_object_values(TenantUserSummary)),
        }
        return fields
    
    def serialize(self,writer: SerializationWriter) -> None:
        """
        Serializes information the current object
        param writer: Serialization writer to use to serialize this model
        Returns: None
        """
        if writer is None:
            raise TypeError("writer cannot be null.")
        writer.write_str_value("after", self.after)
        writer.write_str_value("before", self.before)
        writer.write_collection_of_object_values("items", self.items)
    

