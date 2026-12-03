# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_policy_reference import AuthorizationPolicyReference

@dataclass(kw_only=True)
class AttachPolicyToRoleRequest(Parsable):
    """
    Request body for `POST /api/AttachPolicyToRole`.
    """
    # Policy to attach.
    policy: AuthorizationPolicyReference
    # URI of the role that will receive the policy.
    role_uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AttachPolicyToRoleRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AttachPolicyToRoleRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AttachPolicyToRoleRequest.__new__(AttachPolicyToRoleRequest)
        for _f in fields(AttachPolicyToRoleRequest):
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
        from .authorization_policy_reference import AuthorizationPolicyReference

        from .authorization_policy_reference import AuthorizationPolicyReference

        fields: dict[str, Callable[[Any], None]] = {
            "policy": lambda n : setattr(self, 'policy', n.get_object_value(AuthorizationPolicyReference)),
            "roleUri": lambda n : setattr(self, 'role_uri', n.get_str_value()),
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
        writer.write_object_value("policy", self.policy)
        writer.write_str_value("roleUri", self.role_uri)
    

