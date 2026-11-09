"""Minimal compact JWS with EdDSA (Ed25519), enough for VC-JWT.

Only alg=EdDSA is accepted; the header's kid must belong to the expected DID.
"""
from __future__ import annotations

import base64
import json

from cryptography.exceptions import InvalidSignature

from .didkey import KeyPair, public_key_from_did


class JWSError(Exception):
    pass


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64u_decode(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _canon(obj: dict) -> bytes:
    return json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()


def sign(payload: dict, key: KeyPair, typ: str) -> str:
    header = {"alg": "EdDSA", "kid": key.kid, "typ": typ}
    signing_input = f"{b64u(_canon(header))}.{b64u(_canon(payload))}"
    sig = key.private.sign(signing_input.encode())
    return f"{signing_input}.{b64u(sig)}"


def decode_unverified(token: str) -> tuple[dict, dict]:
    try:
        h, p, _ = token.split(".")
        return json.loads(b64u_decode(h)), json.loads(b64u_decode(p))
    except Exception as e:  # malformed token
        raise JWSError(f"malformed JWS: {e}") from e


def verify(token: str, expected_did: str, typ: str) -> dict:
    """Verify signature with the key of expected_did; return the payload."""
    header, payload = decode_unverified(token)
    if header.get("alg") != "EdDSA":
        raise JWSError(f"unsupported alg {header.get('alg')!r}")
    if header.get("typ") != typ:
        raise JWSError(f"unexpected typ {header.get('typ')!r}, want {typ!r}")
    kid = header.get("kid", "")
    if kid.split("#", 1)[0] != expected_did:
        raise JWSError("kid does not belong to the expected issuer")
    h, p, s = token.split(".")
    try:
        public_key_from_did(expected_did).verify(b64u_decode(s), f"{h}.{p}".encode())
    except InvalidSignature as e:
        raise JWSError("bad signature") from e
    return payload
