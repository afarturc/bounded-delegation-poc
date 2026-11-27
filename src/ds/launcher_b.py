"""Architecture B: Docker Sandbox for the agent, OpenShell enforcement in series (trusted side).

    agent (sbx microVM) ─▶ sbx proxy ─▶ relay (OpenShell sandbox, proved policy) ─▶ resources
           └─ MCP ─▶ Docker MCP Gateway ─▶ Cedar gateway ─▶ MCP servers

Per agent, verify-then-run in two steps:
  1. Enforcement side (as v1): provider with the agent token, single-use approval for the
     gateway interceptor, OpenShell sandbox created with the proved policy and bindings, effective
     policy read back and compared. Then the relay starts in it and `openshell forward` exposes
     its port on host loopback.
  2. Isolation side (as v2): sbx microVM with the derived workspace mounts and the agent's own
     MCP registrations in static mode. Its only network rule is the relay's port. The agent
     holds no credential at all.
A watcher re-reads the sbx rules (sbx has no admission hook), and the DS removes both sandboxes
at the credential's exp and when the agent exits.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from derive.openshell import to_yaml
from derive.sbx import Mount, effective_rules, global_allows
from ds.launcher import AgentRun, LaunchError, _run, diff
from ds.launcher_sbx import SBX, SbxAgent, sbx

RELAY_CMD = "python3 /usr/local/lib/poc/relay.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class BLauncher:
    WATCH_S = float(os.environ.get("POC_SBX_WATCH_S", "1"))

    def __init__(self, image: str, agent_cmd: list[str], workdir: Path, workspace: Path, mcp_url: str,
                 ds_target: str, registry=None):
        self.image, self.agent_cmd, self.workdir, self.workspace = image, agent_cmd, workdir, workspace
        self.mcp_url, self.ds_target, self.registry = mcp_url, ds_target, registry
        workdir.mkdir(parents=True, exist_ok=True)
        workspace.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, AgentRun] = {}
        self.created: dict[str, dict] = {}

    # --- enforcement side: OpenShell sandbox with the relay -----------------------------
    def _relay(self, name: str, policy: dict, provider: str, token: str, shared: list[str]) -> int:
        _run(["openshell", "provider", "delete", provider], 60, check=False)
        _run(["openshell", "provider", "create", "--name", provider, "--type", "poc-agent-token",
              "--credential", f"AGENT_TOKEN={token}"], 60)
        pfile = self.workdir / f"{name}.relay-policy.yaml"
        pfile.write_text(to_yaml(policy))
        _run(["openshell", "sandbox", "delete", name], 120, check=False)
        if self.registry:
            self.registry.approve(name, policy, [provider, *shared])
        _run(["openshell", "sandbox", "create", "--name", name, "--from", self.image, "--policy", str(pfile),
              "--provider", provider, *[a for sp in shared for a in ("--provider", sp)], "--detach"], 600)
        out = _run(["openshell", "policy", "get", name, "--full"], 60).stdout
        import yaml
        _, sep, body = out.partition("\n---\n")
        eff = yaml.safe_load(body if sep else out)
        (self.workdir / f"{name}.relay-effective.yaml").write_text(to_yaml(eff))
        d = diff(policy, eff)
        if d:
            raise LaunchError("relay: effective policy differs from the proved one: " + "; ".join(d))
        port = free_port()
        _run(["openshell", "sandbox", "exec", "-n", name, "--no-login-shell", "--", "sh", "-c",
              f"(setsid nohup {RELAY_CMD} {port} {self.ds_target} >/dev/null 2>&1 &)"], 60)
        subprocess.Popen(["openshell", "forward", "start", "-d", str(port), name], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(60):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/__relay/health", timeout=2) as r:
                    if r.status == 200:
                        return port
            except Exception:
                time.sleep(0.5)
        raise LaunchError(f"relay for {name} did not come up on port {port}")

    # --- isolation side: Docker Sandbox for the agent ----------------------------------
    def _vm(self, name: str, port: int, token: str, mcp_servers: list[str], mounts: list[Mount], a: SbxAgent):
        for server in mcp_servers:
            reg = f"{name}-{server}"
            sbx("mcp", "rm", "-f", reg, check=False, timeout=60)
            sbx("secret", "set", f"mcp:{reg}:token", stdin=token, timeout=60)
            sbx("mcp", "add", reg, "--url", f"{self.mcp_url}/mcp/{server}", "--skip-ssrf-check", "--skip-auth",
                "--header", "Authorization: Bearer ${token}", timeout=120)
            a.registrations.append(reg)
        scratch = self.workdir / name / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        args = []
        for m in mounts:
            host = self.workspace / m.rel
            host.mkdir(parents=True, exist_ok=True)
            args.append(f"{host}:{m.target}" + (":ro" if m.mode == "ro" else ""))
        sbx("rm", "--force", name, check=False, timeout=120)
        sbx("create", "--name", name, "--pull", "never", "-t", self.image, "--no-progress",
            "--static-mcp", ",".join(a.registrations) or "none", "shell", str(scratch), *args, timeout=600)
        sbx("policy", "allow", "network", "--sandbox", name, f"localhost:{port}", "--method", "ANY",
            "--path", "/**", timeout=60)
        eff = effective_rules(json.loads(sbx("policy", "ls", name, "--json", timeout=60).stdout), name)
        if {r.host for r in eff} != {f"localhost:{port}"} or {r.path for r in eff} != {"/**"}:
            raise LaunchError(f"sbx rules for {name} are not exactly the relay: {eff}")
        glob = global_allows(json.loads(sbx("policy", "ls", "--json", timeout=60).stdout))
        if glob:
            raise LaunchError(f"sbx global policy must be deny-all; allow rules: {glob[:5]}")
        return eff

    # --- lifecycle ---------------------------------------------------------------------
    def start(self, name: str, policy: dict, provider: str, shared: list[str], token: str, mounts: list[Mount],
              mcp_servers: list[str], agent_args: list[str], on_exit=None, exp: float | None = None) -> dict:
        t0 = time.perf_counter()
        run = self.runs[name] = AgentRun(name)
        c = self.created[name] = {"provider": provider, "port": None, "sbx": SbxAgent()}
        try:
            c["port"] = self._relay(name, policy, provider, token, shared)
            t1 = time.perf_counter()
            baseline = self._vm(name, c["port"], token, mcp_servers, mounts, c["sbx"])
        except Exception as e:
            self.stop(name)
            self.runs.pop(name, None)
            raise e if isinstance(e, LaunchError) else LaunchError(str(e)) from e
        t2 = time.perf_counter()
        (self.workdir / f"{name}.b.json").write_text(json.dumps(
            {"relay_port": c["port"], "sbx_rules": [r.__dict__ for r in baseline], "mounts": [m.__dict__ for m in mounts],
             "mcp": c["sbx"].registrations}, indent=1))
        threading.Thread(target=self._exec, args=(run, c["port"], agent_args, on_exit), daemon=True).start()
        threading.Thread(target=self._watch, args=(run, baseline), daemon=True).start()
        if exp is not None:
            t = threading.Timer(max(0.0, exp - time.time()), self._expire, args=(run,))
            t.daemon = True
            t.start()
        return {"relay_ms": round((t1 - t0) * 1000), "vm_ms": round((t2 - t1) * 1000)}

    def _exec(self, run: AgentRun, port: int, agent_args: list[str], on_exit) -> None:
        run.status = "running"
        out = self.workdir / f"{run.name}.stdout.jsonl"
        out.write_text("")
        env = {"POC_RELAY": f"http://host.docker.internal:{port}", "POC_MCP_MODE": "docker",
               "POC_DS_URL": f"http://{self.ds_target}"}
        try:
            p = subprocess.Popen([SBX, "exec", *[x for k, v in env.items() for x in ("-e", f"{k}={v}")], run.name,
                                  *self.agent_cmd, *agent_args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            err: list[str] = []
            threading.Thread(target=lambda: err.extend(p.stderr), daemon=True).start()
            with out.open("a") as f:
                for line in p.stdout:
                    run.stdout += line
                    f.write(line)
                    f.flush()
            run.exit_code = p.wait(timeout=1800)
            run.stderr = "".join(err)[-2000:]
            final = "exited"
        except Exception as e:
            run.stderr, final = str(e), "failed"
        if getattr(run, "killed", False):
            final = "killed"
        if run.expired:
            final = "expired"
        run.result = final
        self.stop(run.name)
        if on_exit:
            on_exit(run)
        run.status = final

    def _watch(self, run: AgentRun, baseline: list) -> None:
        while not run.result:
            time.sleep(self.WATCH_S)
            try:
                pol = json.loads(sbx("policy", "ls", run.name, "--json", timeout=30).stdout)
            except Exception:
                continue
            if run.result or run.expired:
                return
            eff, glob = effective_rules(pol, run.name), global_allows(pol)
            if eff != baseline or glob:
                run.drift = {"extra": [r.__dict__ for r in sorted(set(eff) - set(baseline))],
                             "missing": [r.__dict__ for r in sorted(set(baseline) - set(eff))], "global": glob}
                run.killed = True
                sbx("rm", "--force", run.name, check=False, timeout=120)
                return

    def _expire(self, run: AgentRun) -> None:
        if run.result:
            return
        run.expired = True
        sbx("rm", "--force", run.name, check=False, timeout=120)
        _run(["openshell", "sandbox", "delete", run.name], 120, check=False)

    def stop(self, name: str) -> None:
        c = self.created.pop(name, None)
        sbx("rm", "--force", name, check=False, timeout=180)
        if c and c.get("port"):
            _run(["openshell", "forward", "stop", str(c["port"]), name], 30, check=False)
        _run(["openshell", "sandbox", "delete", name], 120, check=False)
        if not c:
            return
        for reg in c["sbx"].registrations:
            sbx("mcp", "rm", "-f", reg, check=False, timeout=60)
            for s in (f"mcp:{reg}:token", f"mcp:{reg}:token:endpoint"):
                sbx("secret", "rm", "-f", s, check=False, timeout=60)
        for _ in range(30):  # the provider stays in use until sandbox cleanup finishes
            if _run(["openshell", "provider", "delete", c["provider"]], 60, check=False).returncode == 0:
                break
            time.sleep(1)
