#!/usr/bin/env python3
"""Architecture B: Docker Sandbox per agent, OpenShell enforcement in series.

Same operator role, DS API, Prover, Cedar gateway and report as scenarios/run.py (A). Each
agent runs in a Docker Sandbox microVM whose only egress is its relay, an OpenShell sandbox
with the agent's proved policy. MCP goes through the Docker MCP Gateway to the Cedar gateway.

Prerequisites: OpenShell gateway up (any driver), sbx signed in with a deny-all global policy,
and poc-agent:v4 built and loaded as an sbx template (docs/architecture-b.md).

Usage: scenarios/run_b.py <scenario.json> [--mode strict|hybrid] [--agents replay|claude] [--interceptor]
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
from ds.service import CLAUDE_CMD, DS_PORT, MODEL_API, REPLAY_CMD, make_app  # noqa: E402
from ds.service_b import DSB, MCP_PORT, PLATFORM_B  # noqa: E402
from mcp_gateway import gateway as mgw  # noqa: E402
from mcp_servers import toy  # noqa: E402

_spec = importlib.util.spec_from_file_location("run_v1", POC / "scenarios" / "run.py")
v1 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(v1)  # reuse serve(), report() and model_key_provider()

IMAGE = os.environ.get("POC_B_IMAGE", "poc-agent:v4")
UPSTREAM_PORT = 8901


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenario", type=Path)
    ap.add_argument("--mode", default="strict")
    ap.add_argument("--agents", choices=("replay", "claude"), default="replay")
    ap.add_argument("--interceptor", action="store_true", help="needs deploy/interceptor-session.sh up enforce")
    args = ap.parse_args()
    SbxLauncher.preflight()

    sc = json.loads(args.scenario.read_text())
    out = POC / "run" / ("B-" + args.scenario.stem + ("-" + args.agents if args.agents != "replay" else "")
                         + ("-" + args.mode if args.mode != "strict" else ""))
    out.mkdir(parents=True, exist_ok=True)
    for f in [*out.glob("*.jsonl"), *out.glob("sandboxes/*.jsonl")]:
        f.unlink()
    (out / "started").write_text(str(time.time()))

    user = KeyPair.generate()
    op_token, svc_token = secrets.token_urlsafe(16), secrets.token_urlsafe(16)
    registry = None
    if args.interceptor:
        from ds.interceptor import STATE, Registry
        registry = Registry(STATE / "registry")
    if sc.get("inject"):
        toy.inject()
    platform, cmd = PLATFORM_B, REPLAY_CMD
    if args.agents == "claude" or sc.get("model_key"):
        platform = Platform(ds=PLATFORM_B.ds, mcp_gateway=None, extra=[MODEL_API])
        v1.model_key_provider()
    if args.agents == "claude":
        cmd = CLAUDE_CMD
    ds = DSB({user.did}, args.mode, IMAGE, out, catalogue=toy.CATALOGUE, registry=registry, platform=platform,
             agent_cmd=cmd)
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
        for act in sc.get("host_actions", []):  # e.g. A4': someone on the host widens the agent's microVM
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
