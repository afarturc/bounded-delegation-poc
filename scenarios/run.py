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
from derive.openshell import Platform  # noqa: E402
from ds.service import CLAUDE_CMD, DS, DS_PORT, MODEL_API, PLATFORM, REPLAY_CMD, make_app  # noqa: E402
from mcp_gateway import gateway as mgw  # noqa: E402
from mcp_servers import toy  # noqa: E402

MCP_PORT, UPSTREAM_PORT = 8900, 8901


def serve(app, port: int) -> uvicorn.Server:
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    return srv

IMAGE = os.environ.get("POC_AGENT_IMAGE", "poc-agent:f6")
KEY_FILE = Path.home() / ".config/poc/anthropic.env"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--mode", default="strict")
    ap.add_argument("--agents", choices=("replay", "claude"), default="replay")
    ap.add_argument("--interceptor", action="store_true",
                    help="register approvals with the gateway interceptor (deploy/interceptor-session.sh up)")
    args = ap.parse_args()
    sc = json.loads(args.scenario.read_text())
    out = POC / "run" / (args.scenario.stem + ("-" + args.agents if args.agents != "replay" else "")
                         + ("-" + args.mode if args.mode != "strict" else ""))
    out.mkdir(parents=True, exist_ok=True)
    for f in [*out.glob("*.jsonl"), *out.glob("sandboxes/*.jsonl")]:
        f.unlink()
    (out / "started").write_text(str(time.time()))  # for scenarios/watch.py

    user = KeyPair.generate()  # the principal; stays with the operator
    op_token = secrets.token_urlsafe(16)
    registry = None
    if args.interceptor:
        from ds.interceptor import STATE, Registry
        registry = Registry(STATE / "registry")
    platform, cmd = PLATFORM, REPLAY_CMD
    if sc.get("inject"):
        toy.inject()  # attack A3: prompt injection in issue 3
    if sc.get("model_key") and args.agents == "replay":  # placeholder present for exfiltration tests
        platform = Platform(ds=PLATFORM.ds, mcp_gateway=PLATFORM.mcp_gateway, extra=[MODEL_API])
        model_key_provider()
    if args.agents == "claude":
        platform = Platform(ds=PLATFORM.ds, mcp_gateway=PLATFORM.mcp_gateway, extra=[MODEL_API])
        cmd = CLAUDE_CMD
        model_key_provider()
    svc_token = secrets.token_urlsafe(16)  # MCP gateway -> DS
    ds = DS({user.did}, args.mode, IMAGE, out, catalogue=toy.CATALOGUE, registry=registry, platform=platform,
            agent_cmd=cmd)
    servers = [serve(make_app(ds, op_token, svc_token), DS_PORT),
               serve(toy.make_app(out / "upstream.jsonl"), UPSTREAM_PORT),
               serve(mgw.make_app(mgw.Gateway({user.did}, toy.CATALOGUE, f"http://127.0.0.1:{DS_PORT}", svc_token,
                                              f"http://127.0.0.1:{UPSTREAM_PORT}", mgw.new_log(out / "gateway.jsonl"))),
                     MCP_PORT)]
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
            if runs and all(v["status"] in ("exited", "failed", "killed", "expired") for v in runs.values()):
                break
            time.sleep(3)
        runs = api.get("/operator/runs").json()
        (out / "runs.json").write_text(json.dumps(runs, indent=2))
        report(out, runs, user.did)
    finally:
        res.terminate()
        for srv in servers:
            srv.should_exit = True


def model_key_provider() -> None:
    """(Re)create the shared provider holding the model API key. The key is read from
    KEY_FILE into this process's environment only, and the CLI reads it from there
    (`--credential NAME`), so it never appears on a command line."""
    env = dict(os.environ)
    for line in KEY_FILE.read_text().splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "ANTHROPIC_API_KEY":
            env["ANTHROPIC_API_KEY"] = v.strip()
    subprocess.run(["openshell", "provider", "delete", MODEL_API.provider], capture_output=True)
    subprocess.run(["openshell", "provider", "create", "--name", MODEL_API.provider, "--type", "poc-model-key",
                    "--credential", "ANTHROPIC_API_KEY"], env=env, check=True, capture_output=True)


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
    gw = out / "gateway.jsonl"
    if gw.exists():
        lines += ["", "## MCP gateway decisions", "", "| Agent | Tool | Args | Allowed | Reason | verify / cedar ms |",
                  "|---|---|---|---|---|---|"]
        names = {r["did"]: n for n, r in runs.items() if r.get("did")}
        for l in gw.read_text().splitlines():
            d = json.loads(l)["record"]
            if d.get("method") != "tools/call" and d.get("allowed"):
                continue
            who = names.get(d.get("agent"), (d.get("agent") or "?")[-8:])
            lines.append(f"| {who} | {d['server']}/{d.get('tool', d['method'])} | {json.dumps(d.get('args', {}))} | "
                         f"{d['allowed']} | {d['reason'][:120]} | {d.get('verify_ms', '')} / {d.get('cedar_ms', '')} |")
    up = out / "upstream.jsonl"
    if up.exists():
        lines += ["", "## Reached the upstream MCP servers (ground truth)", ""]
        for l in up.read_text().splitlines():
            u = json.loads(l)
            if u["method"] == "tools/call":
                lines.append(f"- {u['server']}/{u['params'].get('name')} {json.dumps(u['params'].get('arguments'))}"
                             f" (agent …{(u['agent'] or '')[-8:]})")
    (out / "report.md").write_text("\n".join(lines) + "\n")
    print((out / "report.md").read_text())


if __name__ == "__main__":
    main()
