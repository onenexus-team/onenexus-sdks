# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class CreateServiceClientRequest(Parsable):
    """
    Request body for `CreateServiceClient`.
    """
    # Human-readable name for the service client.
    display_name: str
    # Public JWK JSON generated in the browser. Private key fields are rejected.
    public_jwk: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> CreateServiceClientRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: CreateServiceClientRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = CreateServiceClientRequest.__new__(CreateServiceClientRequest)
        for _f in fields(CreateServiceClientRequest):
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
            "publicJwk": lambda n : setattr(self, 'public_jwk', n.get_str_value()),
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
        writer.write_str_value("publicJwk", self.public_jwk)
    

