# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
import datetime
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union
from uuid import UUID

@dataclass(kw_only=True)
class User(Parsable):
    """
    Wire shape for a user returned by the `CreateUser` family of RPCs.
    """
    # UTC instant when the row was created.
    created_at: datetime.datetime
    # Display name shown in UIs.
    display_name: str
    # The user's email (verbatim, not normalised).
    email: str
    # Whether the person's account has proved its address. A new invitee'sis `false` until they join.
    email_confirmed: bool
    # Owning tenant's UUID v7 primary key.
    tenant_id: UUID
    # UUID v7 primary key.
    user_id: UUID
    # Canonical principal URI used when assigning authorization roles tothis user.
    user_uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> User:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: User
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = User.__new__(User)
        for _f in fields(User):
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
            "createdAt": lambda n : setattr(self, 'created_at', n.get_datetime_value()),
            "displayName": lambda n : setattr(self, 'display_name', n.get_str_value()),
            "email": lambda n : setattr(self, 'email', n.get_str_value()),
            "emailConfirmed": lambda n : setattr(self, 'email_confirmed', n.get_bool_value()),
            "tenantId": lambda n : setattr(self, 'tenant_id', n.get_uuid_value()),
            "userId": lambda n : setattr(self, 'user_id', n.get_uuid_value()),
            "userUri": lambda n : setattr(self, 'user_uri', n.get_str_value()),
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
        writer.write_datetime_value("createdAt", self.created_at)
        writer.write_str_value("displayName", self.display_name)
        writer.write_str_value("email", self.email)
        writer.write_bool_value("emailConfirmed", self.email_confirmed)
        writer.write_uuid_value("tenantId", self.tenant_id)
        writer.write_uuid_value("userId", self.user_id)
        writer.write_str_value("userUri", self.user_uri)
    

