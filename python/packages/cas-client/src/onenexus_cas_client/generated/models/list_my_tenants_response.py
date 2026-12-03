# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .my_tenant import MyTenant

@dataclass(kw_only=True)
class ListMyTenantsResponse(Parsable):
    """
    Response body for `POST /api/ListMyTenants`.
    """
    # The tenants the person can use, by display name.
    tenants: list[MyTenant]
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ListMyTenantsResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ListMyTenantsResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ListMyTenantsResponse.__new__(ListMyTenantsResponse)
        for _f in fields(ListMyTenantsResponse):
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
        from .my_tenant import MyTenant

        from .my_tenant import MyTenant

        fields: dict[str, Callable[[Any], None]] = {
            "tenants": lambda n : setattr(self, 'tenants', n.get_collection_of_object_values(MyTenant)),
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
        writer.write_collection_of_object_values("tenants", self.tenants)
    

