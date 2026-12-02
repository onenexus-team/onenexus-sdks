from __future__ import annotations
from collections.abc import Callable
from dataclasses import dataclass, field
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union
from uuid import UUID

if TYPE_CHECKING:
    from .json_element import JsonElement

@dataclass
class ConfirmChangeRequest(Parsable):
    """
    Request body for `POST /api/ConfirmChange`: exactly one of a passkey answer and a code.
    """
    # The changeId property
    change_id: Optional[UUID] = None
    # The six-digit code `POST /api/SendChangeCode` emailed.
    code: Optional[str] = None
    # The passkeyAnswer property
    passkey_answer: Optional[JsonElement] = None
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ConfirmChangeRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ConfirmChangeRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        return ConfirmChangeRequest()
    
    def get_field_deserializers(self,) -> dict[str, Callable[[ParseNode], None]]:
        """
        The deserialization information for the current model
        Returns: dict[str, Callable[[ParseNode], None]]
        """
        from .json_element import JsonElement

        from .json_element import JsonElement

        fields: dict[str, Callable[[Any], None]] = {
            "changeId": lambda n : setattr(self, 'change_id', n.get_uuid_value()),
            "code": lambda n : setattr(self, 'code', n.get_str_value()),
            "passkeyAnswer": lambda n : setattr(self, 'passkey_answer', n.get_object_value(JsonElement)),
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
        writer.write_uuid_value("changeId", self.change_id)
        writer.write_str_value("code", self.code)
        writer.write_object_value("passkeyAnswer", self.passkey_answer)
    

