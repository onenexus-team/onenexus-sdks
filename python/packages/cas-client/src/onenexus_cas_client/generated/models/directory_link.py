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
    from .user_kind import UserKind
    from .user_lifecycle_state import UserLifecycleState

@dataclass(kw_only=True)
class DirectoryLink(Parsable):
    """
    A user's directory identity in the tenant.
    """
    # The address the directory gave; `null` when it gave none.
    directory_address: Optional[str] = None
    # The displayName property
    display_name: str
    # The user's OneNexus address.
    email: str
    # The identity, to name in an approval, a rejection or a clearing; `null` until the user first passes the door.
    identity: Optional[str] = None
    # Distinguishes a tenant's owners from its ordinary members. Only thetenant's owner page changes it.
    kind: UserKind
    # When an owner or a matching address approved it; `null` while it waits for an owner, or with no identity.
    pinned_at: Optional[datetime.datetime] = None
    # Explicit lifecycle state of a OneNexusUser, replacing thead hoc "no marker at all means pending" inference that the old`Invitation*` columns required.
    status: UserLifecycleState
    # The userId property
    user_id: UUID
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> DirectoryLink:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: DirectoryLink
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = DirectoryLink.__new__(DirectoryLink)
        for _f in fields(DirectoryLink):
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
        from .user_kind import UserKind
        from .user_lifecycle_state import UserLifecycleState

        from .user_kind import UserKind
        from .user_lifecycle_state import UserLifecycleState

        fields: dict[str, Callable[[Any], None]] = {
            "directoryAddress": lambda n : setattr(self, 'directory_address', n.get_str_value()),
            "displayName": lambda n : setattr(self, 'display_name', n.get_str_value()),
            "email": lambda n : setattr(self, 'email', n.get_str_value()),
            "identity": lambda n : setattr(self, 'identity', n.get_str_value()),
            "kind": lambda n : setattr(self, 'kind', n.get_enum_value(UserKind)),
            "pinnedAt": lambda n : setattr(self, 'pinned_at', n.get_datetime_value()),
            "status": lambda n : setattr(self, 'status', n.get_enum_value(UserLifecycleState)),
            "userId": lambda n : setattr(self, 'user_id', n.get_uuid_value()),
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
        writer.write_str_value("directoryAddress", self.directory_address)
        writer.write_str_value("displayName", self.display_name)
        writer.write_str_value("email", self.email)
        writer.write_str_value("identity", self.identity)
        writer.write_enum_value("kind", self.kind)
        writer.write_datetime_value("pinnedAt", self.pinned_at)
        writer.write_enum_value("status", self.status)
        writer.write_uuid_value("userId", self.user_id)
    

