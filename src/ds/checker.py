"""Delegation check: chain verification + derived policies + prover per hop.

For a chain U -> A -> ... -> X the checker:
  1. verifies the chain (signatures, linkage, principal, validity, our own
     authority containment): creds.vc.verify_chain;
  2. derives an OpenShell policy for every hop's authority;
  3. runs openshell-prover for each hop against its parent AND against the
     root, so an escalated intermediate hop cannot launder authority
     (experiment 01, E5);
  4. decides, and appends a signed, hash-chained record to the decision log.

Modes for prover results other than within_boundary:
  strict  any other result rejects (the prover docs' rule);
  hybrid  'unsupported' caused only by filesystem path resolution is accepted
          when our lexical containment holds; the record says so.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from creds import jws
from creds.authority import Authority, uncovered
from creds.didkey import KeyPair
from creds.vc import ChainError, VerifiedChain, verify_chain
from derive.cedar import cedar_uncovered
from derive.openshell import Platform, derive_policy, to_yaml

POC = Path(__file__).resolve().parents[2]
PROVER = POC / "tools" / "openshell-prover-0.1.7" / "openshell-prover"
FS_RESOLUTION = "depends on sandbox path resolution"


def run_prover(candidate: dict, boundary: dict, timeout: str = "10s") -> dict:
    with tempfile.TemporaryDirectory() as d:
        c, b = Path(d, "candidate.yaml"), Path(d, "boundary.yaml")
        c.write_text(to_yaml(candidate))
        b.write_text(to_yaml(boundary))
        t0 = time.perf_counter()
        p = subprocess.run([str(PROVER), "check", str(c), "--boundary", str(b), "--output", "json",
                            "--timeout", timeout], capture_output=True, text=True, timeout=120)
        ms = round((time.perf_counter() - t0) * 1000, 1)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"result": "error", "detail": (p.stdout + p.stderr).strip()[:300], "ms": ms}
    det = out.get("counterexample") or out.get("reason") or ""
    return {"result": out.get("result"), "reason_code": out.get("reason_code"),
            "detail": det if isinstance(det, str) else json.dumps(det, sort_keys=True), "ms": ms}


@dataclass
class Decision:
    allowed: bool
    reason: str
    chain: VerifiedChain | None = None
    policy: dict | None = None
    prover: list[dict] = field(default_factory=list)


class DecisionLog:
    """Append-only JSON lines; each record carries the hash of the previous one
    and is signed by the delegation service, so edits and deletions are evident."""

    def __init__(self, path: Path, key: KeyPair):
        self.path, self.key = path, key
        self.prev = "sha256:" + "0" * 64
        if path.exists():
            for line in path.read_text().splitlines():
                self.prev = "sha256:" + hashlib.sha256(line.encode()).hexdigest()

    def append(self, record: dict) -> None:
        body = {**record, "prev": self.prev, "t": int(time.time())}
        line = json.dumps({"record": body, "sig": jws.sign(body, self.key, "decision+jwt")}, sort_keys=True)
        with self.path.open("a") as f:
            f.write(line + "\n")
        self.prev = "sha256:" + hashlib.sha256(line.encode()).hexdigest()


def _acceptable(res: dict, own_ok: bool, mode: str) -> tuple[bool, str]:
    if res["result"] == "within_boundary":
        return True, "within_boundary"
    if mode == "hybrid" and res["result"] == "unsupported" and FS_RESOLUTION in res.get("detail", "") and own_ok:
        return True, "unsupported(fs path resolution) accepted by lexical containment"
    return False, res["result"]


def check_delegation(tokens: list[str], trusted_roots: set[str], *, platform: Platform | None = None,
                     mode: str = "strict", log: DecisionLog | None = None,
                     revoked: set[str] = frozenset(),
                     catalogue: dict[str, list[str]] | None = None) -> Decision:
    record = {"kind": "delegation_check", "mode": mode, "chain": [jws.decode_unverified(t)[1].get("jti") for t in tokens]}
    try:
        chain = verify_chain(tokens, trusted_roots, revoked=revoked)
    except ChainError as e:
        d = Decision(False, f"chain: {e.code} at hop {e.hop}: {e}")
        if log:
            log.append({**record, "allowed": False, "reason": d.reason})
        return d
    auths = [Authority.from_dict(p["vc"]["credentialSubject"]["authority"]) for p in chain.payloads]
    policies = [derive_policy(a, platform) for a in auths]
    results = []
    allowed, reason = True, "ok"
    for i in range(1, len(policies)):
        pairs = [("parent", i - 1)] + ([("root", 0)] if i - 1 != 0 else [])
        for label, j in pairs:
            res = run_prover(policies[i], policies[j])
            own_ok = not uncovered(auths[i], auths[j])
            ok, why = _acceptable(res, own_ok, mode)
            results.append({"hop": i, "against": label, **res, "own_containment": own_ok, "accepted": ok, "why": why})
            if not ok and allowed:
                allowed, reason = False, f"prover: hop {i} vs {label}: {res['result']} {res.get('detail', '')}"
    # Second policy language: the Cedar policies the MCP gateway will evaluate.
    if catalogue is not None:
        subs = [p["sub"] for p in chain.payloads]
        for i in range(1, len(auths)):
            for label, j in [("parent", i - 1)] + ([("root", 0)] if i - 1 != 0 else []):
                extra = cedar_uncovered(subs[i], auths[i], subs[j], auths[j], catalogue)
                results.append({"hop": i, "against": label, "layer": "cedar", "result": "exceeds" if extra else "within",
                                "detail": ", ".join(extra), "accepted": not extra})
                if extra and allowed:
                    allowed, reason = False, f"cedar: hop {i} vs {label} allows {', '.join(extra)}"
    d = Decision(allowed, reason, chain, policies[-1], results)
    if log:
        log.append({**record, "allowed": allowed, "reason": reason, "holder": chain.holder,
                    "root": chain.root, "prover": results,
                    "policy_sha256": hashlib.sha256(to_yaml(policies[-1]).encode()).hexdigest()})
    return d
