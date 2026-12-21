# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class SetTenantDeviceSignInRequest(Parsable):
    """
    Request body for `POST /api/SetTenantDeviceSignIn`.
    """
    # Whether NexusAI CLI device-code sign-in should be allowed for the caller's tenant.
    enabled: bool
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> SetTenantDeviceSignInRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: SetTenantDeviceSignInRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = SetTenantDeviceSignInRequest.__new__(SetTenantDeviceSignInRequest)
        for _f in fields(SetTenantDeviceSignInRequest):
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
            "enabled": lambda n : setattr(self, 'enabled', n.get_bool_value()),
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
        writer.write_bool_value("enabled", self.enabled)
    

