# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .user import User

@dataclass(kw_only=True)
class CreateUserResponse(Parsable):
    """
    Response body for `POST /api/CreateUser`.
    """
    # The freshly-created user.
    user: User
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> CreateUserResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: CreateUserResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = CreateUserResponse.__new__(CreateUserResponse)
        for _f in fields(CreateUserResponse):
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
        from .user import User

        from .user import User

        fields: dict[str, Callable[[Any], None]] = {
            "user": lambda n : setattr(self, 'user', n.get_object_value(User)),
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
        writer.write_object_value("user", self.user)
    

