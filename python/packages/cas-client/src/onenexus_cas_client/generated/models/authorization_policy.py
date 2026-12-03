# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
import datetime
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_policy_kind import AuthorizationPolicyKind
    from .authorization_policy_lifecycle_status import AuthorizationPolicyLifecycleStatus
    from .json_element import JsonElement

@dataclass(kw_only=True)
class AuthorizationPolicy(Parsable):
    """
    Complete customer-visible authorization policy content.
    """
    # Optimistic concurrency token for policy content changes.
    content_state_token: str
    # Canonical principal URI that originally created the policy.
    created_by_uri: str
    # Human-readable policy description.
    description: str
    # Validated policy object containing exactly the required,case-sensitive `Effect` (`Allow` or `Deny`),`Action`, and `ResourceScope` fields plus optional`Condition`. `Action` and `ResourceScope` containnormalized non-empty string arrays; `Condition` groups conditionkeys by operator.
    document: JsonElement
    # SHA-256 hash of the canonically normalized policy document.
    document_hash: str
    # The catalogue that owns this policy.
    kind: AuthorizationPolicyKind
    # Immutable machine-readable policy name.
    name: str
    # UTC instant of the latest successful publication, when present.
    published_at_utc: Optional[datetime.datetime] = None
    # Current policy lifecycle state.
    status: AuthorizationPolicyLifecycleStatus
    # Canonical principal URI that most recently updated the policy.
    updated_by_uri: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AuthorizationPolicy:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AuthorizationPolicy
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AuthorizationPolicy.__new__(AuthorizationPolicy)
        for _f in fields(AuthorizationPolicy):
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
        from .authorization_policy_kind import AuthorizationPolicyKind
        from .authorization_policy_lifecycle_status import AuthorizationPolicyLifecycleStatus
        from .json_element import JsonElement

        from .authorization_policy_kind import AuthorizationPolicyKind
        from .authorization_policy_lifecycle_status import AuthorizationPolicyLifecycleStatus
        from .json_element import JsonElement

        fields: dict[str, Callable[[Any], None]] = {
            "contentStateToken": lambda n : setattr(self, 'content_state_token', n.get_str_value()),
            "createdByUri": lambda n : setattr(self, 'created_by_uri', n.get_str_value()),
            "description": lambda n : setattr(self, 'description', n.get_str_value()),
            "document": lambda n : setattr(self, 'document', n.get_object_value(JsonElement)),
            "documentHash": lambda n : setattr(self, 'document_hash', n.get_str_value()),
            "kind": lambda n : setattr(self, 'kind', n.get_enum_value(AuthorizationPolicyKind)),
            "name": lambda n : setattr(self, 'name', n.get_str_value()),
            "publishedAtUtc": lambda n : setattr(self, 'published_at_utc', n.get_datetime_value()),
            "status": lambda n : setattr(self, 'status', n.get_enum_value(AuthorizationPolicyLifecycleStatus)),
            "updatedByUri": lambda n : setattr(self, 'updated_by_uri', n.get_str_value()),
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
        writer.write_str_value("contentStateToken", self.content_state_token)
        writer.write_str_value("createdByUri", self.created_by_uri)
        writer.write_str_value("description", self.description)
        writer.write_object_value("document", self.document)
        writer.write_str_value("documentHash", self.document_hash)
        writer.write_enum_value("kind", self.kind)
        writer.write_str_value("name", self.name)
        writer.write_datetime_value("publishedAtUtc", self.published_at_utc)
        writer.write_enum_value("status", self.status)
        writer.write_str_value("updatedByUri", self.updated_by_uri)
    

