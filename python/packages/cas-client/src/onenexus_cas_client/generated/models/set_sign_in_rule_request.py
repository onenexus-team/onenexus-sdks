# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .sign_in_policy import SignInPolicy

@dataclass(kw_only=True)
class SetSignInRuleRequest(Parsable):
    """
    Request body for `POST /api/SetSignInRule`.
    """
    # Only `Any`: a directory is required through`ConnectTenantDirectory`, whose sign-in proves the owner can pass it.
    rule: SignInPolicy
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> SetSignInRuleRequest:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: SetSignInRuleRequest
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = SetSignInRuleRequest.__new__(SetSignInRuleRequest)
        for _f in fields(SetSignInRuleRequest):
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
        from .sign_in_policy import SignInPolicy

        from .sign_in_policy import SignInPolicy

        fields: dict[str, Callable[[Any], None]] = {
            "rule": lambda n : setattr(self, 'rule', n.get_enum_value(SignInPolicy)),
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
        writer.write_enum_value("rule", self.rule)
    

