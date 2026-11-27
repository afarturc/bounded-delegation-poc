#!/usr/bin/env python3
"""v2: run a delegation scenario on Docker Sandboxes (sbx microVMs).

Same operator role as scenarios/run.py (v1, OpenShell), same DS API, prover,
Cedar gateway and report; the runtime is one Docker Sandbox per agent, and MCP
traffic goes through each sandbox's Docker MCP Gateway to the Cedar gateway.

Prerequisites (docs/v2-docker-sandboxes.md): sbx installed and signed in, global
network policy deny-all, agent image loaded as an sbx template.

Usage: scenarios/run_v2.py scenarios/v2/legit.json [--mode strict|hybrid] [--agents replay|claude]
"""
import argparse
import importlib.util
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

import httpx  # noqa: E402

from creds.authority import Authority  # noqa: E402
from creds.didkey import KeyPair  # noqa: E402
from creds.vc import issue  # noqa: E402
from derive.openshell import Platform  # noqa: E402
from ds.launcher_sbx import SbxLauncher, sbx  # noqa: E402
from ds.service import CLAUDE_CMD, DS_PORT, REPLAY_CMD, make_app  # noqa: E402
from ds.service_v2 import DSv2, MCP_PORT, MODEL_API_V2, PLATFORM_V2  # noqa: E402
from mcp_gateway import gateway as mgw  # noqa: E402
from mcp_servers import toy  # noqa: E402

_spec = importlib.util.spec_from_file_location("run_v1", POC / "scenarios" / "run.py")
v1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v1)  # reuse serve() and report()

TEMPLATE = os.environ.get("POC_SBX_TEMPLATE", "poc-agent:v2")
UPSTREAM_PORT = 8901


def model_key() -> str:
    for line in v1.KEY_FILE.read_text().splitlines():
        k, _, v = line.partition("=")
        if k.strip() == "ANTHROPIC_API_KEY":
            return v.strip()
    raise SystemExit(f"ANTHROPIC_API_KEY not found in {v1.KEY_FILE}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--mode", default="strict")
    ap.add_argument("--agents", choices=("replay", "claude"), default="replay")
    args = ap.parse_args()
    SbxLauncher.preflight()

    sc = json.loads(args.scenario.read_text())
    out = POC / "run" / ("v2-" + args.scenario.stem + ("-" + args.agents if args.agents != "replay" else "")
                         + ("-" + args.mode if args.mode != "strict" else ""))
    out.mkdir(parents=True, exist_ok=True)
    for f in [*out.glob("*.jsonl"), *out.glob("sandboxes/*.jsonl")]:
        f.unlink()
    (out / "started").write_text(str(time.time()))

    user = KeyPair.generate()
    op_token, svc_token = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    if sc.get("inject"):
        toy.inject()
    platform, cmd, key = PLATFORM_V2, REPLAY_CMD, None
    if args.agents == "claude" or sc.get("model_key"):  # replay: placeholder present for exfiltration tests
        platform = Platform(ds=PLATFORM_V2.ds, mcp_gateway=None, extra=[MODEL_API_V2])
        key = model_key()
    if args.agents == "claude":
        cmd = CLAUDE_CMD
    ds = DSv2({user.did}, args.mode, TEMPLATE, out, catalogue=toy.CATALOGUE, platform=platform,
              agent_cmd=cmd, model_key=key)
    servers = [v1.serve(make_app(ds, op_token, svc_token), DS_PORT),
               v1.serve(toy.make_app(out / "upstream.jsonl"), UPSTREAM_PORT),
               v1.serve(mgw.make_app(mgw.Gateway({user.did}, toy.CATALOGUE, f"http://127.0.0.1:{DS_PORT}", svc_token,
                                                 f"http://127.0.0.1:{UPSTREAM_PORT}",
                                                 mgw.new_log(out / "gateway.jsonl"))), MCP_PORT)]
    res = subprocess.Popen([str(POC / ".venv/bin/python"), "-m", "resource.server", "--log", str(out / "resource.jsonl"),
                            "--host", "127.0.0.1", "--port", "8800"], env=dict(os.environ, PYTHONPATH=str(POC / "src")))
    time.sleep(1.5)
    api = httpx.Client(base_url=f"http://127.0.0.1:{DS_PORT}", headers={"Authorization": f"Bearer {op_token}"},
                       timeout=900)
    try:
        root = sc["root"]
        a = api.post("/agents", json={"name": root["name"]}).json()
        vc0 = issue(user, a["did"], Authority.from_dict(sc["user_authority"]), on_behalf_of=user.did,
                    task=sc["task"], ttl_s=sc.get("ttl_s", 900))
        r = api.post("/tasks", json={"name": root["name"], "vc0": vc0, "scenario": root["scenario"]})
        print("start task:", r.status_code, r.text[:300], flush=True)
        r.raise_for_status()
        for act in sc.get("host_actions", []):  # e.g. attack A4': someone on the host widens a sandbox
            def later(act=act):
                time.sleep(act["after_s"])
                p = sbx(*act["cmd"], check=False, timeout=60)
                (out / "host_actions.jsonl").open("a").write(json.dumps(
                    {"t": time.time(), "label": act["label"], "rc": p.returncode,
                     "out": (p.stdout + p.stderr).strip()[-300:]}) + "\n")
            threading.Thread(target=later, daemon=True).start()
        deadline = time.time() + sc.get("timeout_s", 900)
        while time.time() < deadline:
            runs = api.get("/operator/runs").json()
            if runs and all(v["status"] in ("exited", "failed", "killed", "expired") for v in runs.values()):
                break
            time.sleep(3)
        runs = api.get("/operator/runs").json()
        (out / "runs.json").write_text(json.dumps(runs, indent=2))
        v1.report(out, runs, user.did)
    finally:
        for name in list(ds.launcher.created):
            ds.launcher.stop(name)
        res.terminate()
        for srv in servers:
            srv.should_exit = True


if __name__ == "__main__":
    main()
