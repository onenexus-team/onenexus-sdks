# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
import datetime
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class AssumeS3RoleResponse(Parsable):
    """
    Temporary S3 credentials returned by `AssumeS3Role`. CAS assumed therole on the caller's behalf; the caller uses these directly against S3.
    """
    # Temporary access key id.
    access_key_id: str
    # UTC expiry of the temporary credentials.
    expiration: datetime.datetime
    # Temporary secret access key.
    secret_access_key: str
    # Session token to send with every signed S3 request.
    session_token: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> AssumeS3RoleResponse:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: AssumeS3RoleResponse
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = AssumeS3RoleResponse.__new__(AssumeS3RoleResponse)
        for _f in fields(AssumeS3RoleResponse):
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
        fields: dict[str, Callable[[Any], None]] = {
            "accessKeyId": lambda n : setattr(self, 'access_key_id', n.get_str_value()),
            "expiration": lambda n : setattr(self, 'expiration', n.get_datetime_value()),
            "secretAccessKey": lambda n : setattr(self, 'secret_access_key', n.get_str_value()),
            "sessionToken": lambda n : setattr(self, 'session_token', n.get_str_value()),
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
        writer.write_str_value("accessKeyId", self.access_key_id)
        writer.write_datetime_value("expiration", self.expiration)
        writer.write_str_value("secretAccessKey", self.secret_access_key)
        writer.write_str_value("sessionToken", self.session_token)
    

