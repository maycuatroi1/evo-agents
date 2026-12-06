"""Sealing of the values the hub keeps for runs: AES-256-GCM under EVO_HUB_SECRETS_KEY (docs/credentials.md)."""

from __future__ import annotations

import base64
import hashlib
import os
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

if TYPE_CHECKING:
    from evo_agents.hub.config.core import HubConfig

KEY_BYTES = 32
NONCE_BYTES = 12
TAG_BYTES = 16
KEY_ID_CHARS = 8
TRANSFER_KEY_BYTES = 32
TRANSFER_INFO = b"evo-agents secret transfer v1"
CURRENT: ContextVar[Sealer | None] = ContextVar("hub_sealer", default=None)


class Unsealable(Exception):
    pass


@dataclass(frozen=True)
class Sealed:
    ciphertext: bytes
    nonce: bytes
    key_id: str


def key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:KEY_ID_CHARS]


def new_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(KEY_BYTES)).rstrip(b"=").decode()


def secret_aad(owner_id: int, name: str, kind: str) -> bytes:
    return f"secret:{owner_id}:{name}:{kind}".encode()


def agent_secret_aad(profile_id: int, name: str) -> bytes:
    return f"agent-secret:{profile_id}:{name}".encode()


def agent_provider_aad(profile_id: int, name: str) -> bytes:
    return f"agent-provider:{profile_id}:{name}".encode()


def lease_aad(lease_id: int) -> bytes:
    return f"lease:{lease_id}".encode()


def plugin_config_aad(plugin_id: int, layer: str, project_id: int | None, profile_id: int | None, name: str) -> bytes:
    return f"plugin-config:{plugin_id}:{layer}:{project_id or '-'}:{profile_id or '-'}:{name}".encode()


def browser_identity_aad(identity_id: int, version: int) -> bytes:
    return f"browser-identity:{identity_id}:{version}".encode()


def market_source_aad(source_id: int) -> bytes:
    return f"market-source:{source_id}".encode()


def market_purchase_aad(seller_url: str, number: str) -> bytes:
    return f"market-purchase:{seller_url}:{number}".encode()


def scrub_aad(scrub_id: int) -> bytes:
    return f"secret-scrub:{scrub_id}".encode()


def auth_app_aad(name: str) -> bytes:
    return f"auth-app:{name}".encode()


def transfer_aad(token: str) -> bytes:
    return f"secret-transfer:{token}".encode()


def transfer_value_aad(token: str, name: str) -> bytes:
    return f"secret-transfer-value:{token}:{name}".encode()


def _raw(key: X25519PublicKey) -> bytes:
    return key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def transfer_keypair() -> tuple[bytes, bytes]:
    private = X25519PrivateKey.generate()
    raw = private.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return raw, _raw(private.public_key())


def _transfer_key(shared: bytes, token: str, ephemeral: bytes, recipient: bytes) -> bytes:
    info = b"|".join((TRANSFER_INFO, token.encode(), ephemeral, recipient))
    return HKDF(algorithm=hashes.SHA256(), length=KEY_BYTES, salt=None, info=info).derive(shared)


def seal_to(public_key: bytes, data: bytes, token: str, aad: bytes) -> dict:
    if len(public_key) != TRANSFER_KEY_BYTES:
        raise ValueError(f"a transfer's public key is {TRANSFER_KEY_BYTES} bytes, not {len(public_key)}")
    ephemeral = X25519PrivateKey.generate()
    epk = _raw(ephemeral.public_key())
    key = _transfer_key(ephemeral.exchange(X25519PublicKey.from_public_bytes(public_key)), token, epk, public_key)
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, data, aad)
    return {
        name: base64.b64encode(part).decode()
        for name, part in (("epk", epk), ("nonce", nonce), ("ciphertext", ciphertext))
    }


def open_from(private_key: bytes, sealed: dict, token: str, aad: bytes) -> bytes:
    try:
        epk, nonce, ciphertext = (
            base64.b64decode(sealed[name], validate=True) for name in ("epk", "nonce", "ciphertext")
        )
        private = X25519PrivateKey.from_private_bytes(private_key)
        recipient = _raw(private.public_key())
        key = _transfer_key(private.exchange(X25519PublicKey.from_public_bytes(epk)), token, epk, recipient)
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except (KeyError, TypeError, ValueError, InvalidTag):
        raise Unsealable(
            "the sealed value of this transfer does not open: it was sealed to another key or altered"
        ) from None


class Sealer:
    def __init__(self, key: bytes):
        if len(key) != KEY_BYTES:
            raise ValueError(f"a sealing key is {KEY_BYTES} bytes, not {len(key)}")
        self._aead = AESGCM(key)
        self.key_id = key_id(key)

    @classmethod
    def from_config(cls, config: HubConfig) -> Sealer | None:
        return cls(config.secrets_key) if config.secrets_key else None

    def __repr__(self) -> str:
        return f"Sealer(key_id={self.key_id!r})"

    def seal(self, value: str, aad: bytes) -> Sealed:
        return self.seal_bytes(value.encode(), aad)

    def seal_bytes(self, data: bytes, aad: bytes) -> Sealed:
        nonce = os.urandom(NONCE_BYTES)
        return Sealed(self._aead.encrypt(nonce, data, aad), nonce, self.key_id)

    def open(self, sealed: Sealed, aad: bytes) -> str:
        try:
            return self.open_bytes(sealed, aad).decode()
        except UnicodeDecodeError:
            raise _altered(sealed) from None

    def seal_stored(self, value: str, aad: bytes) -> dict:
        sealed = self.seal(value, aad)
        return {
            "ciphertext": base64.b64encode(sealed.ciphertext).decode(),
            "nonce": base64.b64encode(sealed.nonce).decode(),
            "key_id": sealed.key_id,
        }

    def open_stored(self, stored: dict, aad: bytes) -> str:
        try:
            sealed = Sealed(base64.b64decode(stored["ciphertext"]), base64.b64decode(stored["nonce"]), stored["key_id"])
        except (KeyError, TypeError, ValueError):
            raise Unsealable("a sealed value that is not {ciphertext, nonce, key_id}") from None
        return self.open(sealed, aad)

    def open_bytes(self, sealed: Sealed, aad: bytes) -> bytes:
        if sealed.key_id != self.key_id:
            raise Unsealable(f"sealed under key {sealed.key_id}, and the hub's key is {self.key_id}")
        try:
            return self._aead.decrypt(bytes(sealed.nonce), bytes(sealed.ciphertext), aad)
        except (InvalidTag, ValueError):
            raise _altered(sealed) from None


def _altered(sealed: Sealed) -> Unsealable:
    return Unsealable(
        f"a value sealed under key {sealed.key_id} does not open here: it was sealed for another place or altered"
    )
