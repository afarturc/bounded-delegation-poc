"""v2: translate a PROVED OpenShell policy into Docker Sandboxes (sbx) controls.

The pipeline stays: authority -> derived OpenShell policy -> Policy Prover ->
runtime enforcement. In v2 the runtime is a Docker Sandbox (microVM), so the
proved policy is translated, not re-derived from the authority: what is enforced
is a function of what was proved, and the launcher checks the effective sbx
rules against this translation before the agent starts.

Network: each REST rule (host, port, method, path) becomes one per-sandbox
`sbx policy allow network` rule on the sbx host proxy. Differences found in the
2026-11-27 spike and handled here:
  * the proxy sees host services as `localhost`, so the guest alias
    `host.docker.internal` is rewritten;
  * sbx `/x/**` also matches `/x` and `/x/` (zero segments), OpenShell `/x/**`
    needs one or more, so it is emitted as `/x/*/**`;
  * sbx path matching is case-insensitive (not fixable here; see docs).

Filesystem: in a microVM the agent owns the guest filesystem, so only HOST
directories matter. Grants under /workspace become bind mounts of a per-run host
workspace (ro or rw); the OpenShell baseline paths (/usr, /etc, /tmp, ...) are
guest-internal and have no sbx counterpart. Any other grant is reported as
unmapped and the launch is refused.
"""
from __future__ import annotations

from dataclasses import dataclass, field

HOST_ALIASES = {"host.docker.internal": "localhost"}
WORKSPACE = "/workspace"
GUEST_ONLY = {"/usr", "/lib", "/etc", "/var/log", "/proc", "/dev/urandom", "/tmp", "/dev/null"}


@dataclass(frozen=True, order=True)
class NetRule:
    host: str   # as the sbx proxy sees it, with port: "localhost:8800"
    method: str
    path: str


@dataclass(frozen=True, order=True)
class Mount:
    rel: str      # relative to the run's host workspace ("" = the workspace itself)
    target: str   # guest path
    mode: str     # "ro" | "rw"


@dataclass
class SbxSpec:
    rules: list[NetRule] = field(default_factory=list)
    mounts: list[Mount] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)


def sbx_path(path: str) -> str:
    if path.endswith("/**"):
        return path[:-3] + "/*/**"
    return path


def translate(policy: dict) -> SbxSpec:
    spec = SbxSpec()
    for rule in (policy.get("network_policies") or {}).values():
        for ep in rule.get("endpoints", []):
            if ep.get("protocol") != "rest":
                spec.unmapped.append(f"network {ep['host']}:{ep['port']} (not REST)")
                continue
            host = f"{HOST_ALIASES.get(ep['host'], ep['host'])}:{ep['port']}"
            for r in ep.get("rules", []):
                spec.rules.append(NetRule(host, r["allow"]["method"].upper(), sbx_path(r["allow"]["path"])))
    fs = policy.get("filesystem_policy", {})
    grants = [(p, "ro") for p in fs.get("read_only", [])] + [(p, "rw") for p in fs.get("read_write", [])]
    for path, mode in grants:
        if path == WORKSPACE or path.startswith(WORKSPACE + "/"):
            spec.mounts.append(Mount(path[len(WORKSPACE):].lstrip("/"), path, mode))
        elif path not in GUEST_ONLY:
            spec.unmapped.append(f"filesystem {path} ({mode})")
    spec.rules.sort()
    spec.mounts.sort(key=lambda m: (m.target.count("/"), m.target))  # parents before children
    return spec


def effective_rules(policy_json: dict, sandbox: str) -> list[NetRule]:
    """The per-sandbox network rules sbx reports (`sbx policy ls <name> --json`)."""
    out = []
    for r in policy_json.get("rules", []):
        if r.get("scope") != f"sandbox:{sandbox}" or r.get("resource_type") not in ("http", "network"):
            continue
        if r.get("decision") != "allow" or r.get("status") != "active":
            continue
        targets = r.get("http_targets") or [{"host": h, "path": "/**"} for h in r.get("resources", [])]
        for t in targets:
            for m in r.get("methods") or ["ANY"]:
                out.append(NetRule(t["host"], m.upper(), t["path"]))
    return sorted(out)


def global_allows(policy_json: dict) -> list[str]:
    """Global network allow rules: v2 requires none (deny-all), so that every
    sandbox's egress is exactly its own derived rules."""
    return [f"{r.get('name')}: {r.get('resources')}" for r in policy_json.get("rules", [])
            if r.get("scope") == "global" and r.get("resource_type") in ("http", "network")
            and r.get("decision") == "allow" and r.get("status") == "active"]
