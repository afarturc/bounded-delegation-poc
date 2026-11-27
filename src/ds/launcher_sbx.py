"""v2 sandbox lifecycle through the Docker Sandboxes CLI (`sbx`), trusted host side.

Verify-then-run, as in v1 (ds/launcher.py), with sbx primitives:
  1. per-sandbox custom secrets: the agent token (bound to host services) and,
     for Claude agents, the model key (bound to api.anthropic.com); the agent
     sees placeholders only, the sbx proxy substitutes them;
  2. one MCP registration per (agent, server) pointing at the Cedar gateway,
     with the agent's token as a header secret; the sandbox loads only its own
     registrations, in static mode (no mcp-find / mcp-add for the agent);
  3. create the microVM with NO workload and the derived mounts;
  4. add the per-sandbox network rules, read them back and compare with the
     translation of the proved policy; on any difference, remove and fail;
  5. only then start the agent with `sbx exec`;
  6. remove sandbox, secrets and registrations on exit or at the credential's exp.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from derive.sbx import SbxSpec, effective_rules, global_allows
from ds.launcher import AgentRun, LaunchError

SBX = os.environ.get("POC_SBX", str(Path.home() / ".docker/sbx/bin/sbx"))
PH_RE = re.compile(r"Saved custom secret (\S+)")


def sbx(*args: str, stdin: str | None = None, timeout: int = 300, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run([SBX, *args], input=stdin, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise LaunchError(f"sbx {' '.join(args[:3])}…: {(p.stderr or p.stdout).strip()[-400:]}")
    return p


@dataclass
class SbxAgent:
    """What the launcher created for one agent, so stop() can remove all of it."""
    placeholders: list[str] = field(default_factory=list)
    registrations: list[str] = field(default_factory=list)


class SbxLauncher:
    def __init__(self, template: str, agent_cmd: list[str], workdir: Path, workspace: Path, mcp_url: str,
                 agent_env: dict[str, str]):
        self.template, self.agent_cmd, self.workdir = template, agent_cmd, workdir
        self.workspace, self.mcp_url, self.agent_env = workspace, mcp_url, agent_env
        workdir.mkdir(parents=True, exist_ok=True)
        workspace.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, AgentRun] = {}
        self.created: dict[str, SbxAgent] = {}

    # --- checks --------------------------------------------------------------
    @staticmethod
    def preflight() -> None:
        pol = json.loads(sbx("policy", "ls", "--json", timeout=60).stdout)
        extra = global_allows(pol)
        if extra:
            raise LaunchError("the sbx global network policy must be deny-all (run `sbx policy reset --force` "
                              f"and `sbx policy init deny-all`); global allow rules: {extra[:5]}")

    def _custom_secret(self, a: SbxAgent, name: str, host: str, env: str, value: str, ph: str) -> str:
        out = sbx("secret", "set-custom", "--sandbox", name, "--host", host, "--env", env, "--placeholder", ph,
                  "--value-stdin", stdin=value, timeout=60).stdout
        m = PH_RE.search(out)
        if not m:
            raise LaunchError(f"could not read the placeholder for {env}: {out.strip()[:200]}")
        a.placeholders.append(m.group(1))
        return m.group(1)

    # --- lifecycle -------------------------------------------------------------
    def start(self, name: str, spec: SbxSpec, token: str, mcp_servers: list[str], agent_args: list[str],
              model_key: str | None = None, on_exit=None, exp: float | None = None) -> dict:
        if spec.unmapped:
            raise LaunchError("authority not expressible in sbx: " + "; ".join(spec.unmapped))
        t0 = time.perf_counter()
        sbx("rm", "--force", name, check=False, timeout=120)
        run = self.runs[name] = AgentRun(name)  # status "starting": the DS will present for it
        a = self.created[name] = SbxAgent()
        try:
            self._custom_secret(a, name, "localhost", "AGENT_TOKEN", token, "agtok-{rand}")
            if model_key:
                self._custom_secret(a, name, "api.anthropic.com", "ANTHROPIC_API_KEY", model_key,
                                    "sk-ant-placeholder-{rand}")
            for server in mcp_servers:
                reg = f"{name}-{server}"
                sbx("mcp", "rm", "-f", reg, check=False, timeout=60)
                sbx("secret", "set", f"mcp:{reg}:token", stdin=token, timeout=60)
                sbx("mcp", "add", reg, "--url", f"{self.mcp_url}/mcp/{server}", "--skip-ssrf-check", "--skip-auth",
                    "--header", "Authorization: Bearer ${token}", timeout=120)
                a.registrations.append(reg)
            scratch = self.workdir / name / "scratch"
            scratch.mkdir(parents=True, exist_ok=True)
            mounts = []
            for m in spec.mounts:
                host = self.workspace / m.rel
                host.mkdir(parents=True, exist_ok=True)
                mounts.append(f"{host}:{m.target}" + (":ro" if m.mode == "ro" else ""))
            sbx("create", "--name", name, "--pull", "never", "-t", self.template, "--no-progress",
                "--static-mcp", ",".join(a.registrations) or "none", "shell", str(scratch), *mounts, timeout=600)
            t1 = time.perf_counter()
            for r in spec.rules:
                sbx("policy", "allow", "network", "--sandbox", name, r.host, "--method", r.method, "--path", r.path,
                    timeout=60)
            eff = effective_rules(json.loads(sbx("policy", "ls", name, "--json", timeout=60).stdout), name)
            (self.workdir / f"{name}.sbx-rules.json").write_text(json.dumps(
                {"expected": [r.__dict__ for r in spec.rules], "effective": [r.__dict__ for r in eff],
                 "mounts": mounts, "mcp": a.registrations}, indent=1))
            if eff != sorted(spec.rules):
                missing = sorted(set(spec.rules) - set(eff))
                extra = sorted(set(eff) - set(spec.rules))
                raise LaunchError(f"effective sbx rules differ from the proved policy: missing={missing} extra={extra}")
            self.preflight()  # still no global allow rule
        except Exception as e:
            self.stop(name)
            self.runs.pop(name, None)
            raise e if isinstance(e, LaunchError) else LaunchError(str(e)) from e
        t2 = time.perf_counter()
        threading.Thread(target=self._exec, args=(run, agent_args, on_exit), daemon=True).start()
        threading.Thread(target=self._watch, args=(run, sorted(spec.rules)), daemon=True).start()
        if exp is not None:
            t = threading.Timer(max(0.0, exp - time.time()), self._expire, args=(run,))
            t.daemon = True
            t.start()
        return {"create_ms": round((t1 - t0) * 1000), "verify_ms": round((t2 - t1) * 1000)}

    def _watch(self, run: AgentRun, proved: list) -> None:
        """sbx has no admission hook (v1's gateway interceptor): anyone on the host can
        widen a running sandbox with `sbx policy allow` or by answering an approval
        prompt. Detect drift from the proved rules, or any global allow rule, and
        remove the sandbox. Detection, not prevention: a request can pass in the gap."""
        while not run.result:
            time.sleep(self.WATCH_S)
            try:
                pol = json.loads(sbx("policy", "ls", run.name, "--json", timeout=30).stdout)
            except Exception:
                continue
            if run.result or run.expired:  # removed at exp: its rules go away with it
                return
            eff, glob = effective_rules(pol, run.name), global_allows(pol)
            if eff != proved or glob:
                run.drift = {"extra": [r.__dict__ for r in sorted(set(eff) - set(proved))],
                             "missing": [r.__dict__ for r in sorted(set(proved) - set(eff))], "global": glob}
                run.killed = True
                sbx("rm", "--force", run.name, check=False, timeout=120)
                return

    WATCH_S = float(os.environ.get("POC_SBX_WATCH_S", "1"))

    def _expire(self, run: AgentRun) -> None:
        if run.result:
            return
        run.expired = True
        sbx("rm", "--force", run.name, check=False, timeout=120)

    def _exec(self, run: AgentRun, agent_args: list[str], on_exit) -> None:
        run.status = "running"
        out = self.workdir / f"{run.name}.stdout.jsonl"
        out.write_text("")
        env = [x for k, v in self.agent_env.items() for x in ("-e", f"{k}={v}")]
        try:
            p = subprocess.Popen([SBX, "exec", *env, run.name, *self.agent_cmd, *agent_args],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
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

    def stop(self, name: str) -> None:
        sbx("rm", "--force", name, check=False, timeout=180)
        a = self.created.pop(name, None)
        if not a:
            return
        for ph in a.placeholders:
            sbx("secret", "rm", "-f", "--placeholder", ph, check=False, timeout=60)
        for reg in a.registrations:
            sbx("mcp", "rm", "-f", reg, check=False, timeout=60)
            for s in (f"mcp:{reg}:token", f"mcp:{reg}:token:endpoint"):
                sbx("secret", "rm", "-f", s, check=False, timeout=60)
