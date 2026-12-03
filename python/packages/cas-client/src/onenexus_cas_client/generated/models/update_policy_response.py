# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .authorization_policy_kind import AuthorizationPolicyKind
    from .authorization_policy_publication_disposition import AuthorizationPolicyPublicationDisposition

@dataclass(kw_only=True)
class UpdatePolicyResponse(Parsable):
    """
    Result of validating and atomically updating policy content.
    """
    # New content concurrency token after a successful update.
    content_state_token: Optional[str]
    # Sanitized compilation or Cedar validation findings.
    diagnostics: list[str]
    # Publication pipeline outcome.
    disposition: AuthorizationPolicyPublicationDisposition
    # The catalogue that owns the updated policy.
    kind: Optional[AuthorizationPolicyKind] = None
    # Stable machine-readable reason for the outcome.
    reason_code: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> UpdatePolicyResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: UpdatePolicyResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = UpdatePolicyResponse.__new__(UpdatePolicyResponse)
        for _f in fields(UpdatePolicyResponse):
            if _f.default is not MISSING:
                setattr(instance, _f.name, _f.default)
            elif _f.default_factory is not MISSING:
                setattr(instance, _f.name, _f.default_factory())
        instance.content_state_token = None
        return instance
    
    def get_field_deserializers(self,) -> dict[str, Callable[[ParseNode], None]]:
        """
        The deserialization information for the current model
        Returns: dict[str, Callable[[ParseNode], None]]
        """
        from .authorization_policy_kind import AuthorizationPolicyKind
        from .authorization_policy_publication_disposition import AuthorizationPolicyPublicationDisposition

        from .authorization_policy_kind import AuthorizationPolicyKind
        from .authorization_policy_publication_disposition import AuthorizationPolicyPublicationDisposition

        fields: dict[str, Callable[[Any], None]] = {
            "contentStateToken": lambda n : setattr(self, 'content_state_token', n.get_str_value()),
            "diagnostics": lambda n : setattr(self, 'diagnostics', n.get_collection_of_primitive_values(str)),
            "disposition": lambda n : setattr(self, 'disposition', n.get_enum_value(AuthorizationPolicyPublicationDisposition)),
            "kind": lambda n : setattr(self, 'kind', n.get_enum_value(AuthorizationPolicyKind)),
            "reasonCode": lambda n : setattr(self, 'reason_code', n.get_str_value()),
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
        writer.write_collection_of_primitive_values("diagnostics", self.diagnostics)
        writer.write_enum_value("disposition", self.disposition)
        writer.write_enum_value("kind", self.kind)
        writer.write_str_value("reasonCode", self.reason_code)
    

