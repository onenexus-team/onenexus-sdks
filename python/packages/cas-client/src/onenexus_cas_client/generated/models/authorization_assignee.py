# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_assignee_kind import AuthorizationAssigneeKind

@dataclass(kw_only=True)
class AuthorizationAssignee(Parsable):
    """
    A canonical role assignee supplied to an administration API.
    """
    # The strict kind of principal represented by string AuthorizationAssignee.Uri.
    kind: AuthorizationAssigneeKind
    # The complete canonical OneNexus URI.
    uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AuthorizationAssignee:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AuthorizationAssignee
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AuthorizationAssignee.__new__(AuthorizationAssignee)
        for _f in fields(AuthorizationAssignee):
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
        from .authorization_assignee_kind import AuthorizationAssigneeKind

        from .authorization_assignee_kind import AuthorizationAssigneeKind

        fields: dict[str, Callable[[Any], None]] = {
            "kind": lambda n : setattr(self, 'kind', n.get_enum_value(AuthorizationAssigneeKind)),
            "uri": lambda n : setattr(self, 'uri', n.get_str_value()),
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
        writer.write_enum_value("kind", self.kind)
        writer.write_str_value("uri", self.uri)
    

