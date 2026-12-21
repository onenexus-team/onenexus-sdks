# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union
from uuid import UUID

if TYPE_CHECKING:
    from .tenant_directory import TenantDirectory

@dataclass(kw_only=True)
class TenantOrganization(Parsable):
    """
    The organization a tenant is under.
    """
    # Whether the calling owner holds an accepted role in this organization and can manage it on CAS.
    can_manage: bool
    # The organization's directory, which the tenant's door requires.
    directory: TenantDirectory
    # The id property
    id: UUID
    # The name property
    name: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> TenantOrganization:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: TenantOrganization
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = TenantOrganization.__new__(TenantOrganization)
        for _f in fields(TenantOrganization):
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
        from .tenant_directory import TenantDirectory

        from .tenant_directory import TenantDirectory

        fields: dict[str, Callable[[Any], None]] = {
            "canManage": lambda n : setattr(self, 'can_manage', n.get_bool_value()),
            "directory": lambda n : setattr(self, 'directory', n.get_object_value(TenantDirectory)),
            "id": lambda n : setattr(self, 'id', n.get_uuid_value()),
            "name": lambda n : setattr(self, 'name', n.get_str_value()),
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
        writer.write_bool_value("canManage", self.can_manage)
        writer.write_object_value("directory", self.directory)
        writer.write_uuid_value("id", self.id)
        writer.write_str_value("name", self.name)
    

