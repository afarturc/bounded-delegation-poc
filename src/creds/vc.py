"""Delegation credentials (VC-JWT) and chain verification.

A chain is a list of compact VC-JWTs, root first:
    User --vc0--> Agent A --vc1--> Subagent B
vc0 is issued by the user (a trusted root); each later vc is issued by the
subject of the previous one and references it by SHA-256 hash.

verify_chain checks, for every hop:
  signature by `iss` (did:key)           | iss == previous sub
  parent hash matches previous token     | onBehalfOf == root issuer
  nbf <= now < exp, exp <= parent exp    | authority contained in parent's
  not revoked, depth <= max_depth, jti unique in the chain
The leaf's subject must then prove possession (see presentation.py).
"""
from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass

from . import jws
from .authority import Authority, AuthorityError, uncovered
from .didkey import KeyPair

VC_TYP = "vc+jwt"
DEFAULT_MAX_DEPTH = 4


class ChainError(Exception):
    def __init__(self, code: str, hop: int, msg: str):
        super().__init__(f"hop {hop}: {code}: {msg}")
        self.code, self.hop = code, hop


def token_hash(token: str) -> str:
    return "sha256:" + hashlib.sha256(token.encode()).hexdigest()


def issue(issuer: KeyPair, subject_did: str, authority: Authority, *, on_behalf_of: str,
          task: str, ttl_s: int, parent_token: str | None = None, now: float | None = None,
          exp: float | None = None) -> str:
    """Sign a delegation credential. No checks here: issuance control is the
    delegation service's job (it verifies the chain before signing)."""
    now = time.time() if now is None else now
    payload = {
        "iss": issuer.did,
        "sub": subject_did,
        "nbf": int(now),
        "iat": int(now),
        "exp": int(exp if exp is not None else now + ttl_s),
        "jti": f"urn:uuid:{uuid.uuid4()}",
        "vc": {
            "@context": ["https://www.w3.org/ns/credentials/v2"],
            "type": ["VerifiableCredential", "DelegationCredential"],
            "credentialSubject": {
                "id": subject_did,
                "onBehalfOf": on_behalf_of,
                "authority": authority.to_dict(),
                "task": task,
                **({"parent": token_hash(parent_token)} if parent_token else {}),
            },
        },
    }
    return jws.sign(payload, issuer, VC_TYP)


@dataclass(frozen=True)
class VerifiedChain:
    root: str            # the user (principal) DID
    holder: str          # the leaf subject DID
    authority: Authority  # effective authority = leaf authority
    exp: int
    payloads: tuple[dict, ...]


def verify_chain(tokens: list[str], trusted_roots: set[str], *, now: float | None = None,
                 revoked: set[str] = frozenset(), max_depth: int = DEFAULT_MAX_DEPTH) -> VerifiedChain:
    if not tokens:
        raise ChainError("empty", 0, "no credentials")
    if len(tokens) > max_depth:
        raise ChainError("too_deep", len(tokens) - 1, f"depth {len(tokens)} > {max_depth}")
    now = time.time() if now is None else now
    payloads: list[dict] = []
    authorities: list[Authority] = []
    seen_jti: set[str] = set()
    for i, tok in enumerate(tokens):
        try:
            _, unverified = jws.decode_unverified(tok)
        except jws.JWSError as e:
            raise ChainError("malformed", i, str(e)) from e
        iss = unverified.get("iss", "")
        if i == 0 and iss not in trusted_roots:
            raise ChainError("untrusted_root", i, f"{iss} is not a trusted root")
        if i > 0 and iss != payloads[i - 1]["sub"]:
            raise ChainError("issuer_mismatch", i, "issuer is not the previous subject")
        try:
            p = jws.verify(tok, iss, VC_TYP)
        except jws.JWSError as e:
            raise ChainError("bad_signature", i, str(e)) from e
        cs = p.get("vc", {}).get("credentialSubject", {})
        if cs.get("id") != p.get("sub"):
            raise ChainError("subject_mismatch", i, "credentialSubject.id != sub")
        root = payloads[0]["iss"] if payloads else p["iss"]
        if cs.get("onBehalfOf") != root:
            raise ChainError("principal_mismatch", i, "onBehalfOf differs from the root issuer")
        if i == 0 and "parent" in cs:
            raise ChainError("bad_parent", i, "root credential must not have a parent")
        if i > 0 and cs.get("parent") != token_hash(tokens[i - 1]):
            raise ChainError("bad_parent", i, "parent hash does not match the previous credential")
        if not (p.get("nbf", 0) <= now < p.get("exp", 0)):
            raise ChainError("expired", i, "outside validity window")
        if i > 0 and p["exp"] > payloads[i - 1]["exp"]:
            raise ChainError("exp_extends_parent", i, "expires after its parent")
        if p.get("jti") in revoked:
            raise ChainError("revoked", i, p["jti"])
        if p.get("jti") in seen_jti:
            raise ChainError("duplicate_jti", i, p["jti"])
        seen_jti.add(p.get("jti"))
        try:
            auth = Authority.from_dict(cs.get("authority", {}))
        except (AuthorityError, KeyError, TypeError) as e:
            raise ChainError("bad_authority", i, str(e)) from e
        if i > 0:
            extra = uncovered(auth, authorities[i - 1])
            if extra:
                raise ChainError("amplification", i, "not held by delegator: " + "; ".join(extra))
        payloads.append(p)
        authorities.append(auth)
    leaf = payloads[-1]
    return VerifiedChain(payloads[0]["iss"], leaf["sub"], authorities[-1], leaf["exp"], tuple(payloads))
