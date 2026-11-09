"""did:key identifiers for Ed25519 keys (W3C CCG did:key method).

A did:key is the multibase (base58btc, prefix 'z') encoding of the multicodec
prefix for ed25519-pub (0xed 0x01) followed by the 32-byte public key. It is
self-resolving: the public key is recovered from the identifier itself.
"""
from __future__ import annotations

from dataclasses import dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_ED25519_PUB = b"\xed\x01"


def b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    pad = len(data) - len(data.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        i = _ALPHABET.find(ch)
        if i < 0:
            raise ValueError(f"invalid base58 character {ch!r}")
        n = n * 58 + i
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\0" * pad + body


def did_from_public_key(pub: Ed25519PublicKey) -> str:
    raw = pub.public_bytes(Encoding.Raw, PublicFormat.Raw)
    return "did:key:z" + b58encode(_ED25519_PUB + raw)


def public_key_from_did(did: str) -> Ed25519PublicKey:
    if not did.startswith("did:key:z"):
        raise ValueError(f"not a base58btc did:key: {did!r}")
    data = b58decode(did[len("did:key:z"):])
    if data[:2] != _ED25519_PUB or len(data) != 34:
        raise ValueError("did:key is not an Ed25519 public key")
    return Ed25519PublicKey.from_public_bytes(data[2:])


@dataclass(frozen=True)
class KeyPair:
    """An Ed25519 key pair and its did:key. In the pipeline, agents' key pairs
    are held in custody by the delegation service, never inside a sandbox."""

    private: Ed25519PrivateKey
    did: str

    @classmethod
    def generate(cls) -> "KeyPair":
        sk = Ed25519PrivateKey.generate()
        return cls(sk, did_from_public_key(sk.public_key()))

    @property
    def kid(self) -> str:
        return f"{self.did}#{self.did[len('did:key:'):]}"
