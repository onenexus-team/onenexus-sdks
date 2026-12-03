# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .directory_intent import DirectoryIntent

@dataclass(kw_only=True)
class ConnectTenantDirectoryRequest(Parsable):
    """
    Request body for `POST /api/ConnectTenantDirectory`.
    """
    # How `ConnectTenantDirectory` connects the directory.
    intent: DirectoryIntent
    # `google` or `microsoft`. For DirectoryIntent.Require, the connected directory's.
    provider: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ConnectTenantDirectoryRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ConnectTenantDirectoryRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ConnectTenantDirectoryRequest.__new__(ConnectTenantDirectoryRequest)
        for _f in fields(ConnectTenantDirectoryRequest):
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
        from .directory_intent import DirectoryIntent

        from .directory_intent import DirectoryIntent

        fields: dict[str, Callable[[Any], None]] = {
            "intent": lambda n : setattr(self, 'intent', n.get_enum_value(DirectoryIntent)),
            "provider": lambda n : setattr(self, 'provider', n.get_str_value()),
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
        writer.write_enum_value("intent", self.intent)
        writer.write_str_value("provider", self.provider)
    

