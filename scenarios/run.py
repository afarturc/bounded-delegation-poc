#!/usr/bin/env python3
"""Run a delegation scenario end to end.

Plays the operator: holds the user's key (never given to the DS), starts the
mock resource server and the Delegation Service, reserves the root agent,
signs vc0 for it, starts the task, waits for every agent to finish, and writes
a report to run/<scenario>/.

Usage: scenarios/run.py scenarios/legit.json [--mode strict|hybrid]
"""
import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

POC = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(POC / "src"))

import httpx  # noqa: E402  (installed with fastapi's test deps? fallback below)
import uvicorn  # noqa: E402

from creds.authority import Authority  # noqa: E402
from creds.didkey import KeyPair  # noqa: E402
from creds.vc import issue  # noqa: E402
from ds.service import DS, DS_PORT, make_app  # noqa: E402

IMAGE = os.environ.get("POC_AGENT_IMAGE", "poc-agent:f4")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--mode", default="strict")
    ap.add_argument("--interceptor", action="store_true",
                    help="register approvals with the gateway interceptor (deploy/interceptor-session.sh up)")
    args = ap.parse_args()
    sc = json.loads(args.scenario.read_text())
    out = POC / "run" / args.scenario.stem
    out.mkdir(parents=True, exist_ok=True)
    for f in out.glob("*.jsonl"):
        f.unlink()

    user = KeyPair.generate()  # the principal; stays with the operator
    op_token = secrets.token_urlsafe(16)
    registry = None
    if args.interceptor:
        from ds.interceptor import STATE, Registry
        registry = Registry(STATE / "registry")
    ds = DS({user.did}, args.mode, IMAGE, out, catalogue=sc.get("catalogue"), registry=registry)
    server = uvicorn.Server(uvicorn.Config(make_app(ds, op_token), host="127.0.0.1", port=DS_PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    res = subprocess.Popen([str(POC / ".venv/bin/python"), "-m", "resource.server", "--log", str(out / "resource.jsonl"),
                            "--host", "127.0.0.1", "--port", "8800"], env=dict(os.environ, PYTHONPATH=str(POC / "src")))
    time.sleep(1.5)
    api = httpx.Client(base_url=f"http://127.0.0.1:{DS_PORT}", headers={"Authorization": f"Bearer {op_token}"}, timeout=900)
    try:
        root = sc["root"]
        a = api.post("/agents", json={"name": root["name"]}).json()
        vc0 = issue(user, a["did"], Authority.from_dict(sc["user_authority"]), on_behalf_of=user.did,
                    task=sc["task"], ttl_s=sc.get("ttl_s", 900))
        r = api.post("/tasks", json={"name": root["name"], "vc0": vc0, "scenario": root["scenario"]})
        print("start task:", r.status_code, r.text[:300], flush=True)
        r.raise_for_status()
        deadline = time.time() + sc.get("timeout_s", 900)
        while time.time() < deadline:
            runs = api.get("/operator/runs").json()
            if runs and all(v["status"] in ("exited", "failed", "killed") for v in runs.values()):
                break
            time.sleep(3)
        runs = api.get("/operator/runs").json()
        (out / "runs.json").write_text(json.dumps(runs, indent=2))
        report(out, runs, user.did)
    finally:
        res.terminate()
        server.should_exit = True


def report(out: Path, runs: dict, user_did: str) -> None:
    lines = [f"# Run: {out.name}", "", f"User (principal): `{user_did}`", ""]
    for name, r in runs.items():
        lines += [f"## Agent `{name}`: {r['status']} (exit {r['exit_code']})", "",
                  "| # | Step | HTTP / rc | Result |", "|---|---|---|---|"]
        for l in r["stdout"].splitlines():
            try:
                s = json.loads(l)
            except json.JSONDecodeError:
                continue
            body = s["body"].replace("|", "/").replace("\n", " ")[:220]
            lines.append(f"| {s['step']} | {s['label']} | {s['status']} | {body} |")
        if r.get("stderr", "").strip():
            lines += ["", "stderr: `" + r["stderr"].strip().replace("`", "'")[-300:] + "`"]
        lines.append("")
    dec = [json.loads(l)["record"] for l in (out / "decisions.jsonl").read_text().splitlines()]
    lines += ["## Decision log", "", "| Kind | Agent / chain | Allowed | Reason / timings |", "|---|---|---|---|"]
    for d in dec:
        who = d.get("agent") or d.get("holder", "")[:24] or ",".join(x[-8:] for x in d.get("chain", []))
        extra = d.get("reason") or {k: d[k] for k in ("create_ms", "verify_ms", "status", "exit_code") if k in d}
        lines.append(f"| {d['kind']} | {who} | {d.get('allowed', '')} | {str(extra).replace('|', '/')[:200]} |")
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print((out / "report.md").read_text())


if __name__ == "__main__":
    main()
