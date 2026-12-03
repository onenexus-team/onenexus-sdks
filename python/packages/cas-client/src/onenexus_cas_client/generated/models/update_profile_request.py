# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class UpdateProfileRequest(Parsable):
    """
    Request body for `POST /account/profile`.
    """
    # New display name when `updateMask` contains `displayName`.
    display_name: Optional[str] = None
    # Unique lower-camel JSON field names to update. Currently only`displayName` is supported.
    update_mask: list[str]
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> UpdateProfileRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: UpdateProfileRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = UpdateProfileRequest.__new__(UpdateProfileRequest)
        for _f in fields(UpdateProfileRequest):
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
        fields: dict[str, Callable[[Any], None]] = {
            "displayName": lambda n : setattr(self, 'display_name', n.get_str_value()),
            "updateMask": lambda n : setattr(self, 'update_mask', n.get_collection_of_primitive_values(str)),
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
        writer.write_str_value("displayName", self.display_name)
        writer.write_collection_of_primitive_values("updateMask", self.update_mask)
    

