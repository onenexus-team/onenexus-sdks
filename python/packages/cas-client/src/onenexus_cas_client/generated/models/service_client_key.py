# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs
# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).
from __future__ import annotations
from collections.abc import Callable
from dataclasses import MISSING, dataclass, field, fields
from kiota_abstractions.serialization import Parsable, ParseNode, SerializationWriter
from typing import Any, Optional, TYPE_CHECKING, Union

@dataclass(kw_only=True)
class ServiceClientKey(Parsable):
    """
    A public key registered on a service client.
    """
    # JWA algorithm hint, when present (for example `ES256`).
    alg: Optional[str] = None
    # Curve name for EC keys.
    crv: Optional[str] = None
    # JWK key id used by `private_key_jwt` assertions.
    kid: str
    # JWK key type (`EC` or `RSA`).
    kty: str
    # The public JWK JSON persisted on the OpenIddict application.
    public_jwk: str
    
    @staticmethod
    def create_from_discriminator_value(parse_node: ParseNode) -> ServiceClientKey:
        """
        Creates a new instance of the appropriate class based on discriminator value
        param parse_node: The parse node to use to read the discriminator value and create the object
        Returns: ServiceClientKey
        """
        if parse_node is None:
            raise TypeError("parse_node cannot be null.")
        instance = ServiceClientKey.__new__(ServiceClientKey)
        for _f in fields(ServiceClientKey):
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
            "alg": lambda n : setattr(self, 'alg', n.get_str_value()),
            "crv": lambda n : setattr(self, 'crv', n.get_str_value()),
            "kid": lambda n : setattr(self, 'kid', n.get_str_value()),
            "kty": lambda n : setattr(self, 'kty', n.get_str_value()),
            "publicJwk": lambda n : setattr(self, 'public_jwk', n.get_str_value()),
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
        writer.write_str_value("alg", self.alg)
        writer.write_str_value("crv", self.crv)
        writer.write_str_value("kid", self.kid)
        writer.write_str_value("kty", self.kty)
        writer.write_str_value("publicJwk", self.public_jwk)
    

