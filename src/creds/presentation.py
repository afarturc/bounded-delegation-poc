"""Holder binding: the leaf subject proves possession of its key.

A chain of VCs is a bearer artefact on its own. To use it, the holder signs a
short-lived presentation over (audience, nonce, chain hash). The verifier
issues the nonce and accepts each nonce once, which stops replay of a captured
presentation.
"""
from __future__ import annotations

import hashlib
import secrets
import time

from . import jws
from .didkey import KeyPair
from .vc import VerifiedChain, verify_chain

VP_TYP = "vp+jwt"
MAX_AGE_S = 60


class PresentationError(Exception):
    def __init__(self, code: str, msg: str):
        super().__init__(f"{code}: {msg}")
        self.code = code


def chain_hash(tokens: list[str]) -> str:
    return "sha256:" + hashlib.sha256("\n".join(tokens).encode()).hexdigest()


def present(holder: KeyPair, tokens: list[str], audience: str, nonce: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    return jws.sign({"iss": holder.did, "aud": audience, "nonce": nonce, "iat": int(now),
                     "chain": chain_hash(tokens)}, holder, VP_TYP)


class Verifier:
    """A relying party (delegation service, MCP gateway, resource)."""

    def __init__(self, audience: str, trusted_roots: set[str], revoked: set[str] | None = None):
        self.audience = audience
        self.trusted_roots = trusted_roots
        self.revoked = revoked if revoked is not None else set()
        self._issued: dict[str, float] = {}

    def nonce(self) -> str:
        n = secrets.token_urlsafe(16)
        self._issued[n] = time.time()
        return n

    def verify(self, tokens: list[str], presentation: str, now: float | None = None) -> VerifiedChain:
        now = time.time() if now is None else now
        chain = verify_chain(tokens, self.trusted_roots, now=now, revoked=self.revoked)
        try:
            p = jws.verify(presentation, chain.holder, VP_TYP)
        except jws.JWSError as e:
            raise PresentationError("not_holder", str(e)) from e
        if p.get("aud") != self.audience:
            raise PresentationError("wrong_audience", str(p.get("aud")))
        if p.get("chain") != chain_hash(tokens):
            raise PresentationError("wrong_chain", "presentation is for a different chain")
        if not (0 <= now - p.get("iat", 0) <= MAX_AGE_S):
            raise PresentationError("stale", "presentation too old or from the future")
        if self._issued.pop(p.get("nonce"), None) is None:
            raise PresentationError("replay", "unknown or already used nonce")
        return chain
