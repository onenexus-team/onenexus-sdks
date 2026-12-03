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
    from .authorization_assignee import AuthorizationAssignee

@dataclass(kw_only=True)
class AuthorizationRoleAssignment(Parsable):
    """
    One direct role assignment returned by CAS.
    """
    # When the assignment was created, in UTC.
    assigned_at_utc: datetime.datetime
    # URI of the principal that made the assignment.
    assigned_by_uri: str
    # User or service client that receives the role.
    assignee: AuthorizationAssignee
    # Stable identifier of this direct role assignment.
    assignment_id: UUID
    # URI of the assigned role.
    role_uri: str
    # Concurrency token required to remove this assignment.
    state_token: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AuthorizationRoleAssignment:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AuthorizationRoleAssignment
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AuthorizationRoleAssignment.__new__(AuthorizationRoleAssignment)
        for _f in fields(AuthorizationRoleAssignment):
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
        from .authorization_assignee import AuthorizationAssignee

        from .authorization_assignee import AuthorizationAssignee

        fields: dict[str, Callable[[Any], None]] = {
            "assignedAtUtc": lambda n : setattr(self, 'assigned_at_utc', n.get_datetime_value()),
            "assignedByUri": lambda n : setattr(self, 'assigned_by_uri', n.get_str_value()),
            "assignee": lambda n : setattr(self, 'assignee', n.get_object_value(AuthorizationAssignee)),
            "assignmentId": lambda n : setattr(self, 'assignment_id', n.get_uuid_value()),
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
        writer.write_datetime_value("assignedAtUtc", self.assigned_at_utc)
        writer.write_str_value("assignedByUri", self.assigned_by_uri)
        writer.write_object_value("assignee", self.assignee)
        writer.write_uuid_value("assignmentId", self.assignment_id)
        writer.write_str_value("roleUri", self.role_uri)
        writer.write_str_value("stateToken", self.state_token)
    

