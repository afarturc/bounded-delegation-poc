"""Sandbox lifecycle through the OpenShell CLI (trusted, host side).

Verify-then-run:
  1. create a provider holding the agent's token (endpoint-bound placeholder);
  2. create the sandbox with the deployed policy and NO workload;
  3. read the effective policy back and compare it with what was proved
     (plus the credential bindings); on any difference, delete and fail;
  4. only then start the agent with `sandbox exec`;
  5. delete sandbox and provider when the agent exits or its credential expires.
"""
from __future__ import annotations

import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from derive.openshell import to_yaml


class LaunchError(Exception):
    pass


def _run(cmd: list[str], timeout: int = 300, check: bool = True) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise LaunchError(f"{' '.join(cmd[:4])}…: {(p.stderr or p.stdout).strip()[-400:]}")
    return p


def normalise(policy: dict) -> dict:
    """Canonical form for comparison: ignore names the gateway adds and list order."""
    fs = policy.get("filesystem_policy", {})
    net = {}
    placeholders = []
    for rname, rule in (policy.get("network_policies") or {}).items():
        if not rule.get("endpoints"):
            # The gateway adds an empty '_provider_<name>' rule for an endpointless
            # provider profile. It grants nothing; anything else empty is reported.
            if rname.startswith("_provider_") and not rule.get("binaries"):
                continue
            placeholders.append(rname)
        for ep in rule.get("endpoints", []):
            key = (ep["host"], ep["port"])
            rules = sorted((r["allow"]["method"], r["allow"]["path"]) for r in ep.get("rules", []))
            net[key] = {
                "protocol": ep.get("protocol"), "enforcement": ep.get("enforcement"),
                "rules": rules, "binding": (ep.get("credential_binding") or {}).get("provider"),
                "binaries": sorted(b["path"] for b in rule.get("binaries", [])),
                "other": sorted(k for k in ep if k not in {
                    "host", "port", "protocol", "enforcement", "rules", "credential_binding", "name"}),
            }
    return {
        "include_workdir": fs.get("include_workdir", False),
        "ro": sorted(fs.get("read_only", [])), "rw": sorted(fs.get("read_write", [])),
        "landlock": (policy.get("landlock") or {}).get("compatibility"),
        "process": {k: str(v) for k, v in (policy.get("process") or {}).items()},
        "network": {f"{h}:{p}": v for (h, p), v in sorted(net.items())},
        "empty_rules": sorted(placeholders),
    }


def diff(a: dict, b: dict) -> list[str]:
    na, nb = normalise(a), normalise(b)
    out = []
    for k in sorted(set(na) | set(nb)):
        if na.get(k) != nb.get(k):
            out.append(f"{k}: deployed={na.get(k)} effective={nb.get(k)}")
    return out


@dataclass
class AgentRun:
    name: str
    status: str = "starting"      # starting | running | exited | failed | killed | expired
    result: str = ""              # final status, known before cleanup finishes
    expired: bool = False
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    started: float = field(default_factory=time.time)


class Launcher:
    def __init__(self, image: str, agent_cmd: list[str], workdir: Path, registry=None):
        """registry: ds.interceptor.Registry when the gateway interceptor is up; the
        launcher then registers each proved policy right before asking for creation."""
        self.image, self.agent_cmd, self.workdir, self.registry = image, agent_cmd, workdir, registry
        workdir.mkdir(parents=True, exist_ok=True)
        self.runs: dict[str, AgentRun] = {}

    def create_provider(self, name: str, token: str) -> None:
        _run(["openshell", "provider", "delete", name], 60, check=False)
        _run(["openshell", "provider", "create", "--name", name, "--type", "poc-agent-token",
              "--credential", f"AGENT_TOKEN={token}"], 60)

    def effective_policy(self, name: str) -> dict:
        out = _run(["openshell", "policy", "get", name, "--full"], 60).stdout
        _, sep, body = out.partition("\n---\n")
        return yaml.safe_load(body if sep else out)

    def start(self, name: str, policy: dict, provider: str, agent_args: list[str],
              on_exit=None, shared: list[str] = (), exp: float | None = None) -> dict:
        """provider: the agent's own (deleted with the sandbox); shared: platform
        providers such as the model key (kept)."""
        """Create, verify, then run. Returns timings (ms) for the record."""
        t0 = time.perf_counter()
        pfile = self.workdir / f"{name}.policy.yaml"
        pfile.write_text(to_yaml(policy))
        _run(["openshell", "sandbox", "delete", name], 120, check=False)
        if self.registry:
            self.registry.approve(name, policy, [provider, *shared])
        _run(["openshell", "sandbox", "create", "--name", name, "--from", self.image, "--policy", str(pfile),
              "--provider", provider, *[a for sp in shared for a in ("--provider", sp)], "--detach"], 600)
        t1 = time.perf_counter()
        try:
            eff = self.effective_policy(name)
            (self.workdir / f"{name}.effective.yaml").write_text(to_yaml(eff))
            d = diff(policy, eff)
        except Exception as e:
            self.stop(name, provider)
            raise LaunchError(f"could not verify the effective policy: {e}") from e
        if d:
            self.stop(name, provider)
            raise LaunchError("effective policy differs from the proved one: " + "; ".join(d))
        t2 = time.perf_counter()
        run = self.runs[name] = AgentRun(name)
        threading.Thread(target=self._exec, args=(run, provider, agent_args, on_exit), daemon=True).start()
        if exp is not None:
            # OpenShell policies have no notion of expiry: the sandbox would keep its
            # network and filesystem authority after the credential's exp. Remove it.
            t = threading.Timer(max(0.0, exp - time.time()), self._expire, args=(run, provider))
            t.daemon = True
            t.start()
        return {"create_ms": round((t1 - t0) * 1000), "verify_ms": round((t2 - t1) * 1000)}

    def _expire(self, run: AgentRun, provider: str) -> None:
        if run.result:
            return
        run.expired = True
        _run(["openshell", "sandbox", "delete", run.name], 120, check=False)

    def _exec(self, run: AgentRun, provider: str, agent_args: list[str], on_exit) -> None:
        run.status = "running"
        out = self.workdir / f"{run.name}.stdout.jsonl"
        out.write_text("")
        try:
            # Stream stdout line by line, so the run can be watched live (scenarios/watch.py).
            p = subprocess.Popen(["openshell", "sandbox", "exec", "-n", run.name, "--no-login-shell", "--",
                                  *self.agent_cmd, *agent_args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 text=True)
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
        except Exception as e:  # timeout or CLI failure
            run.stderr, final = str(e), "failed"
        if run.expired:
            final = "expired"
        run.result = final
        self.stop(run.name, provider)
        if on_exit:
            on_exit(run)
        run.status = final  # set last, so observers see a finished, cleaned-up run

    def stop(self, name: str, provider: str | None) -> None:
        _run(["openshell", "sandbox", "delete", name], 120, check=False)
        if provider:
            # The provider stays in use until sandbox cleanup finishes; retry.
            for _ in range(30):
                if _run(["openshell", "provider", "delete", provider], 60, check=False).returncode == 0:
                    break
                time.sleep(1)
