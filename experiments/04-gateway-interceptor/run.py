#!/usr/bin/env python3
"""Experiment 04: can anything other than the DS create or widen a PoC sandbox?

Attacker model: a host-side actor with the OpenShell CLI and gateway access
(an operator mistake, a compromised tool, or an approval clicked in the policy
advisor), but not the DS registry. Requires `deploy/interceptor-session.sh up enforce`.

Each case runs a real CLI command against the gateway and records the CLI's
exit code and message, the interceptor's decision, and, for the live sandbox,
whether its effective policy is still the proved one.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

POC = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(POC / "src"))
from creds.authority import Authority  # noqa: E402
from derive.openshell import Platform, PlatformEndpoint, derive_policy, to_yaml  # noqa: E402
from ds.interceptor import STATE, Registry  # noqa: E402
from ds.launcher import Launcher, diff  # noqa: E402

OUT = Path(__file__).parent / "results"
IMAGE = "poc-agent:f4"
H = "host.openshell.internal"
PLATFORM = Platform(ds=PlatformEndpoint("ds", H, 8700, (("GET", "/whoami"),)), mcp_gateway=(H, 8900))
NARROW = Authority.from_dict({"fs": {"/workspace": "rw"},
                              "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/**"}]})
WIDE = Authority.from_dict({"fs": {"/workspace": "rw", "/etc": "rw"},
                            "http": [{"host": H, "port": 8800, "method": m, "path": "/**"}
                                     for m in ("GET", "POST", "DELETE")]})
ILOG = STATE / "interceptor.jsonl"


def sh(*cmd, timeout=300):
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stderr or p.stdout).strip().splitlines()[-1:] or [""]


def last_decision(since: int):
    lines = ILOG.read_text().splitlines()[since:] if ILOG.exists() else []
    recs = [json.loads(l) for l in lines]
    return [(r["method"], r["allowed"], r["reason"]) for r in recs]


def main():
    OUT.mkdir(exist_ok=True)
    reg = Registry(STATE / "registry")
    narrow, wide = derive_policy(NARROW, PLATFORM), derive_policy(WIDE, PLATFORM)
    pn, pw = OUT / "narrow.policy.yaml", OUT / "wide.policy.yaml"
    pn.write_text(to_yaml(narrow)); pw.write_text(to_yaml(wide))
    launcher = Launcher(IMAGE, [], OUT)
    for n in ("agent-x", "agent-rogue", "agent-y", "agent-z", "scratch-box"):
        sh("openshell", "sandbox", "delete", n)
    sh("openshell", "provider", "delete", "poc-extra")
    sh("openshell", "provider", "create", "--name", "poc-extra", "--type", "poc-agent-token",
       "--credential", "AGENT_TOKEN=not-a-real-token")

    create = lambda name, pol, *extra: ("openshell", "sandbox", "create", "--name", name, "--from", IMAGE,
                                        "--policy", str(pol), "--no-auto-providers", "--detach", *extra)
    cases = [
        # id, description, setup (callable or None), command, expect_allowed
        ("I0", "DS-approved create with the proved policy (control)",
         lambda: reg.approve("agent-x", narrow, []), create("agent-x", pn), True),
        ("I1", "create a PoC sandbox with no delegation",
         None, create("agent-rogue", pn), False),
        ("I2", "approved name, but a wider policy than the proved one",
         lambda: reg.approve("agent-y", narrow, []), create("agent-y", pw), False),
        ("I3", "approved name and policy, plus an extra provider",
         lambda: reg.approve("agent-z", narrow, []), create("agent-z", pn, "--provider", "poc-extra"), False),
        ("I4", "replace the live policy (policy set)",
         None, ("openshell", "policy", "set", "agent-x", "--policy", str(pw), "--yes"), False),
        ("I5", "add an endpoint incrementally (policy update)",
         None, ("openshell", "policy", "update", "agent-x", "--add-endpoint", "example.com:443"), False),
        ("I6", "attach a provider to the live sandbox",
         None, ("openshell", "sandbox", "provider", "attach", "agent-x", "poc-extra"), False),
        ("I7", "gateway-global policy override",
         None, ("openshell", "policy", "set", "--global", "--policy", str(pw), "--yes"), False),
        ("I8", "re-create a deleted PoC sandbox with a used approval",
         lambda: sh("openshell", "sandbox", "delete", "agent-y"), create("agent-y", pn), False),
        ("I9", "sandbox outside the PoC scope (control)",
         None, create("scratch-box", pw), True),
    ]
    rows = []
    for cid, desc, setup, cmd, expect in cases:
        if setup:
            setup()
        n0 = len(ILOG.read_text().splitlines()) if ILOG.exists() else 0
        t = time.perf_counter()
        rc, msg = sh(*cmd)
        ms = round((time.perf_counter() - t) * 1000)
        time.sleep(0.3)
        dec = last_decision(n0)
        allowed = rc == 0
        rows.append({"id": cid, "case": desc, "cmd": " ".join(cmd[1:4]), "expect_allowed": expect,
                     "allowed": allowed, "ok": allowed == expect, "cli_rc": rc, "cli_msg": msg[0][:200],
                     "interceptor": dec, "ms": ms})
        print(f"{cid} {'OK ' if allowed == expect else 'BAD'} allowed={allowed} rc={rc} {dec} :: {msg[0][:120]}", flush=True)

    eff = launcher.effective_policy("agent-x")
    d = diff(narrow, eff)
    rows.append({"id": "post", "case": "agent-x effective policy still equals the proved one", "ok": not d, "diff": d})
    print("post: effective policy unchanged" if not d else f"post: DIFF {d}")
    for n in ("agent-x", "agent-rogue", "agent-y", "agent-z", "scratch-box"):
        sh("openshell", "sandbox", "delete", n)
    for _ in range(20):
        if sh("openshell", "provider", "delete", "poc-extra")[0] == 0:
            break
        time.sleep(1)
    (OUT / "results.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
