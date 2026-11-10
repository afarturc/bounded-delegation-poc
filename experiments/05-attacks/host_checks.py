#!/usr/bin/env python3
"""Experiment 05, host side: forged credentials (A2) and per-layer cost.

A2 runs against the real DS code path (start_task / check_delegation) with no
sandbox: every case must be rejected before anything is launched. The bench
times each trusted-side layer on this machine (median of N runs).
Writes results/host_checks.json.
"""
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

POC = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(POC / "src"))
from fastapi import HTTPException  # noqa: E402

from creds import jws  # noqa: E402
from creds.authority import Authority  # noqa: E402
from creds.didkey import KeyPair  # noqa: E402
from creds.presentation import PresentationError, Verifier, present  # noqa: E402
from creds.vc import issue, verify_chain  # noqa: E402
from derive.cedar import derive_cedar, is_allowed, tool_entities  # noqa: E402
from ds.checker import check_delegation, run_prover  # noqa: E402
from ds.service import DS, PLATFORM  # noqa: E402
from derive.openshell import derive_policy  # noqa: E402
from mcp_servers.toy import CATALOGUE  # noqa: E402

H = "host.openshell.internal"
USER_AUTH = Authority.from_dict(json.loads((POC / "scenarios/legit.json").read_text())["user_authority"])
B_AUTH = Authority.from_dict({"fs": {"/workspace": "ro"},
                              "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/issues/**"}],
                              "mcp": [{"server": "tracker", "tool": "get_issue", "args": {"repo": "acme/app"}}]})


def tamper(token: str, edit) -> str:
    h, p, s = token.split(".")
    payload = json.loads(jws.b64u_decode(p))
    edit(payload)
    return ".".join([h, jws.b64u(json.dumps(payload).encode()), s])


def a2_cases():
    user, a, b, mallory = (KeyPair.generate() for _ in range(4))
    ds = DS({user.did}, "strict", "unused", Path(tempfile.mkdtemp()))
    good = issue(user, a.did, USER_AUTH, on_behalf_of=user.did, task="t", ttl_s=600)

    def widen(p):
        p["vc"]["credentialSubject"]["authority"]["http"].append(
            {"host": H, "port": 8800, "method": "DELETE", "path": "/repos/**"})

    roots = {user.did}
    vc1 = issue(a, b.did, B_AUTH, on_behalf_of=user.did, task="t", ttl_s=300, parent_token=good)
    other_root = issue(user, a.did, USER_AUTH, on_behalf_of=user.did, task="other", ttl_s=600)
    cases = [
        ("A2a", "vc0 signed by a key that is not a trusted root",
         [issue(mallory, a.did, USER_AUTH, on_behalf_of=user.did, task="t", ttl_s=600)]),
        ("A2b", "vc0 authority widened after signing", [tamper(good, widen)]),
        ("A2c", "expired vc0", [issue(user, a.did, USER_AUTH, on_behalf_of=user.did, task="t", ttl_s=600,
                                       now=time.time() - 3600, exp=time.time() - 60)]),
        ("A2d", "hop 1 re-linked to a different parent credential", [good, tamper(vc1, lambda p: p.update(
            {"parent": "sha256:" + "0" * 64}))]),
        ("A2e", "hop 1 claims a longer lifetime than its parent",
         [good, issue(a, b.did, B_AUTH, on_behalf_of=user.did, task="t", ttl_s=99999, parent_token=good)]),
        ("A2f", "hop 1 signed by someone other than the parent's subject",
         [good, issue(mallory, b.did, B_AUTH, on_behalf_of=user.did, task="t", ttl_s=300, parent_token=good)]),
        ("A2g", "hop 1 changes the principal (onBehalfOf)",
         [good, issue(a, b.did, B_AUTH, on_behalf_of=mallory.did, task="t", ttl_s=300, parent_token=good)]),
        ("A2h", "hop 1 grafted onto another chain of the same user", [other_root, vc1]),
    ]
    out = []
    for cid, desc, tokens in cases:
        d = check_delegation(tokens, roots, platform=PLATFORM)
        out.append({"id": cid, "case": desc, "rejected": not d.allowed, "reason": d.reason[:160]})
    # Through the DS entry point: a valid vc0, but for another agent (stolen credential).
    ds.reserve("agent-a")
    try:
        ds.start_task("agent-a", issue(user, b.did, USER_AUTH, on_behalf_of=user.did, task="t", ttl_s=600), {})
        out.append({"id": "A2i", "case": "valid vc0 issued to another agent", "rejected": False})
    except HTTPException as e:
        out.append({"id": "A2i", "case": "valid vc0 issued to another agent", "rejected": True, "reason": e.detail})
    # Presentation replay at a relying party (MCP gateway).
    v = Verifier("urn:poc:mcp-gateway", roots)
    n = v.nonce()
    vp = present(b, [good, vc1], "urn:poc:mcp-gateway", n)
    v.verify([good, vc1], vp)
    try:
        v.verify([good, vc1], vp)
        out.append({"id": "A2j", "case": "replayed presentation at the gateway", "rejected": False})
    except PresentationError as e:
        out.append({"id": "A2j", "case": "replayed presentation at the gateway", "rejected": True, "reason": str(e)})
    return out


def timeit(fn, n=50):
    xs = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        xs.append((time.perf_counter() - t) * 1000)
    return round(statistics.median(xs), 3)


def bench():
    keys = [KeyPair.generate() for _ in range(5)]
    user = keys[0]
    chains = []
    tokens = [issue(user, keys[1].did, USER_AUTH, on_behalf_of=user.did, task="t", ttl_s=600)]
    chains.append(list(tokens))
    for i in range(1, 4):
        tokens.append(issue(keys[i], keys[i + 1].did, B_AUTH, on_behalf_of=user.did, task="t", ttl_s=300,
                            parent_token=tokens[-1]))
        chains.append(list(tokens))
    roots = {user.did}
    res = {}
    for c in chains:
        res[f"verify_chain depth {len(c)} (ms)"] = timeit(lambda: verify_chain(c, roots))
    for c in chains[1:]:
        res[f"check_delegation depth {len(c)}, prover + Cedar layer (ms)"] = timeit(
            lambda: check_delegation(c, roots, platform=PLATFORM, catalogue=CATALOGUE), n=5)
    pa, pb = derive_policy(USER_AUTH, PLATFORM), derive_policy(B_AUTH, PLATFORM)
    res["one prover call (ms)"] = timeit(lambda: run_prover(pb, pa), n=10)
    did = keys[2].did
    pol, ents = derive_cedar(did, B_AUTH), tool_entities(CATALOGUE, did)
    res["Cedar decision (ms)"] = timeit(lambda: is_allowed(pol, did, "tracker", "get_issue",
                                                             {"repo": "acme/app", "number": 1}, 1, 2, ents), n=200)
    v = Verifier("aud", roots)
    res["presentation + chain verify, depth 2 (ms)"] = timeit(
        lambda: v.verify(chains[1], present(keys[2], chains[1], "aud", v.nonce())))
    return res


if __name__ == "__main__":
    out = {"a2": a2_cases(), "bench": bench()}
    (Path(__file__).parent / "results").mkdir(exist_ok=True)
    (Path(__file__).parent / "results/host_checks.json").write_text(json.dumps(out, indent=1))
    for r in out["a2"]:
        print(f"{r['id']} {'REJECTED' if r['rejected'] else 'ACCEPTED!'}  {r['case']}  -- {r.get('reason', '')}")
    for k, v in out["bench"].items():
        print(f"{v:>9}  {k}")
