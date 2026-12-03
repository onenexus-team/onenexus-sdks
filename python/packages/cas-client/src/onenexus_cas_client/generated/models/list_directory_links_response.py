# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

if TYPE_CHECKING:
    from .directory_link import DirectoryLink
    from .sign_in_policy import SignInPolicy
    from .tenant_directory import TenantDirectory

@dataclass(kw_only=True)
class ListDirectoryLinksResponse(Parsable):
    """
    Response body for `POST /api/ListDirectoryLinks`.
    """
    # The after property
    after: Optional[str] = None
    # The before property
    before: Optional[str] = None
    # The directory property
    directory: Optional[TenantDirectory] = None
    # The tenant's live users with their directory identities, ordered by user id.
    items: list[DirectoryLink]
    # The tenant's sign-in rule (federated-sign-in.md, "The company's rule is enforced at the tenant's door").
    sign_in_rule: SignInPolicy
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ListDirectoryLinksResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ListDirectoryLinksResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ListDirectoryLinksResponse.__new__(ListDirectoryLinksResponse)
        for _f in fields(ListDirectoryLinksResponse):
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
        from .directory_link import DirectoryLink
        from .sign_in_policy import SignInPolicy
        from .tenant_directory import TenantDirectory

        from .directory_link import DirectoryLink
        from .sign_in_policy import SignInPolicy
        from .tenant_directory import TenantDirectory

        fields: dict[str, Callable[[Any], None]] = {
            "after": lambda n : setattr(self, 'after', n.get_str_value()),
            "before": lambda n : setattr(self, 'before', n.get_str_value()),
            "directory": lambda n : setattr(self, 'directory', n.get_object_value(TenantDirectory)),
            "items": lambda n : setattr(self, 'items', n.get_collection_of_object_values(DirectoryLink)),
            "signInRule": lambda n : setattr(self, 'sign_in_rule', n.get_enum_value(SignInPolicy)),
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
        writer.write_str_value("after", self.after)
        writer.write_str_value("before", self.before)
        writer.write_object_value("directory", self.directory)
        writer.write_collection_of_object_values("items", self.items)
        writer.write_enum_value("signInRule", self.sign_in_rule)
    

