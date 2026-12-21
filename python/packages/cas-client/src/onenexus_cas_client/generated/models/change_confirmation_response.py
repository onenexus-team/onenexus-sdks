# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
import datetime
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union
from uuid import UUID

if TYPE_CHECKING:
    from .json_element import JsonElement

@dataclass(kw_only=True)
class ChangeConfirmationResponse(Parsable):
    """
    A pending sensitive change waiting for the caller to confirm it on CAS at Uri? ChangeConfirmationResponse.ContinueAt.
    """
    # The changeId property
    change_id: UUID
    # CAS's confirmation page for this change (always populated). Clientsperform a top-level browser navigation to this URL with an encoded`returnUrl` query parameter on a registered Console origin (or anexplicit loopback Console origin in Development or Staging); CASredirects back to `returnUrl` once confirmation finishes.
    continue_at: Optional[str] = None
    # The change as a question in the caller's language, such as "Make Bob Tran (bob@alice-labs.com) an owner of alice-labs?".
    description: str
    # When the change can no longer be confirmed, ten minutes after it was asked for.
    expires_at: datetime.datetime
    # The passkeyRequest property
    passkey_request: Optional[JsonElement] = None
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ChangeConfirmationResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ChangeConfirmationResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ChangeConfirmationResponse.__new__(ChangeConfirmationResponse)
        for _f in fields(ChangeConfirmationResponse):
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
        from .json_element import JsonElement

        from .json_element import JsonElement

        fields: dict[str, Callable[[Any], None]] = {
            "changeId": lambda n : setattr(self, 'change_id', n.get_uuid_value()),
            "continueAt": lambda n : setattr(self, 'continue_at', n.get_str_value()),
            "description": lambda n : setattr(self, 'description', n.get_str_value()),
            "expiresAt": lambda n : setattr(self, 'expires_at', n.get_datetime_value()),
            "passkeyRequest": lambda n : setattr(self, 'passkey_request', n.get_object_value(JsonElement)),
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
        writer.write_str_value("continueAt", self.continue_at)
        writer.write_str_value("description", self.description)
        writer.write_datetime_value("expiresAt", self.expires_at)
        writer.write_object_value("passkeyRequest", self.passkey_request)
    

