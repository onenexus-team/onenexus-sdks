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
    from .authorization_policy_reference import AuthorizationPolicyReference

@dataclass(kw_only=True)
class AuthorizationPolicyAttachment(Parsable):
    """
    One policy-to-role attachment returned by CAS.
    """
    # When the attachment was created, in UTC.
    attached_at_utc: datetime.datetime
    # URI of the principal that made the attachment.
    attached_by_uri: str
    # Stable identifier of this direct policy-to-role attachment.
    attachment_id: UUID
    # Policy attached to the role.
    policy: AuthorizationPolicyReference
    # URI of the role that receives the policy.
    role_uri: str
    # Concurrency token required to remove this attachment.
    state_token: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AuthorizationPolicyAttachment:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AuthorizationPolicyAttachment
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AuthorizationPolicyAttachment.__new__(AuthorizationPolicyAttachment)
        for _f in fields(AuthorizationPolicyAttachment):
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
            "attachedAtUtc": lambda n : setattr(self, 'attached_at_utc', n.get_datetime_value()),
            "attachedByUri": lambda n : setattr(self, 'attached_by_uri', n.get_str_value()),
            "attachmentId": lambda n : setattr(self, 'attachment_id', n.get_uuid_value()),
            "policy": lambda n : setattr(self, 'policy', n.get_object_value(AuthorizationPolicyReference)),
            "roleUri": lambda n : setattr(self, 'role_uri', n.get_str_value()),
            "stateToken": lambda n : setattr(self, 'state_token', n.get_str_value()),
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
        writer.write_datetime_value("attachedAtUtc", self.attached_at_utc)
        writer.write_str_value("attachedByUri", self.attached_by_uri)
        writer.write_uuid_value("attachmentId", self.attachment_id)
        writer.write_object_value("policy", self.policy)
        writer.write_str_value("roleUri", self.role_uri)
        writer.write_str_value("stateToken", self.state_token)
    

