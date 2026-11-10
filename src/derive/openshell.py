"""Derive an OpenShell sandbox policy from an abstract Authority.

Rules learned in F1 (experiment 02) and the policy schema:
  * every baseline path is listed explicitly, so the runtime adds nothing and
    the effective policy equals the one that was proved (R5);
  * /tmp is read-only unless the authority grants it;
  * Landlock is a hard requirement (best_effort would run with no filesystem
    rules at all if Landlock failed);
  * HTTP grants become inspected REST endpoints with enforcement; no L4-only
    rules are ever emitted, so no mixed L4/REST endpoints on a host:port (R3);
  * network rules name the agent runtime binary; every process it starts
    inherits them (R6), which is acceptable only with one agent per sandbox.

Platform endpoints (the delegation service, the MCP gateway transport, the
model API) are infrastructure, not delegated authority. They are added to every
derived policy, boundary included, so they never break containment, and they
are listed separately in the derivation record.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import yaml

from creds.authority import Authority, McpRule

_ANY_MCP = McpRule("*", "*")  # forces the MCP gateway endpoint into platform.endpoints()

SYSTEM_FS = {
    "/usr": "ro", "/lib": "ro", "/etc": "ro", "/var/log": "ro", "/proc": "ro",
    "/dev/urandom": "ro", "/tmp": "ro", "/dev/null": "rw",
}
AGENT_BINARIES = ("/usr/bin/python3.12",)
RUN_AS = "1000"


@dataclass(frozen=True)
class PlatformEndpoint:
    name: str
    host: str
    port: int
    rules: tuple[tuple[str, str], ...]  # (method, path)
    provider: str | None = None  # credential bound here; None = the agent's own token


@dataclass
class Platform:
    """Infrastructure endpoints every agent may reach. MCP traffic goes to the
    MCP gateway as REST (POST /mcp/<server>); tool-level control is Cedar's job."""
    ds: PlatformEndpoint | None = None
    mcp_gateway: tuple[str, int] | None = None
    extra: list[PlatformEndpoint] = field(default_factory=list)

    def endpoints(self, authority: Authority) -> list[PlatformEndpoint]:
        out = [e for e in (self.ds,) if e] + list(self.extra)
        if self.mcp_gateway and authority.mcp:
            host, port = self.mcp_gateway
            servers = sorted({r.server for r in authority.mcp})
            out.append(PlatformEndpoint("mcp_gateway", host, port,
                                        tuple(("POST", f"/mcp/{s}") for s in servers)))
        return out


def _endpoint(host: str, port: int, rules: list[tuple[str, str]]) -> dict:
    return {
        "host": host, "port": port, "protocol": "rest", "enforcement": "enforce",
        "rules": [{"allow": {"method": m, "path": p}} for m, p in rules],
    }


def bind_credentials(policy: dict, platform: Platform, provider: str) -> dict:
    """Return a copy of `policy` whose platform endpoints carry a credential
    binding: the endpoint's own provider (e.g. the model API key) or, by default,
    `provider` (the agent's token).

    The prover does not model credential bindings ('authority outside the
    initial model'), so containment is proved on the unbound policy and the
    bindings are added afterwards, only on platform endpoints. The launcher
    checks that the deployed policy equals proved policy + these bindings.
    """
    import copy

    targets = {(e.host, e.port): e.provider or provider
               for e in platform.endpoints(Authority(mcp=(_ANY_MCP,)))}
    out = copy.deepcopy(policy)
    for rule in out.get("network_policies", {}).values():
        for ep in rule["endpoints"]:
            if (ep["host"], ep["port"]) in targets:
                ep["credential_binding"] = {"provider": targets[(ep["host"], ep["port"])]}
    return out


def shared_providers(platform: Platform) -> list[str]:
    """Providers bound to platform endpoints that are not per-agent."""
    return sorted({e.provider for e in platform.endpoints(Authority(mcp=(_ANY_MCP,))) if e.provider})


def derive_policy(authority: Authority, platform: Platform | None = None) -> dict:
    platform = platform or Platform()
    fs = dict(SYSTEM_FS)
    fs.update(authority.fs)  # delegated grants override the baseline
    filesystem = {
        "include_workdir": False,
        "read_only": sorted(p for p, m in fs.items() if m == "ro"),
        "read_write": sorted(p for p, m in fs.items() if m == "rw"),
    }
    by_target: dict[tuple[str, int], list[tuple[str, str]]] = defaultdict(list)
    for r in authority.http:
        by_target[(r.host, r.port)].append((r.method, r.path))
    for e in platform.endpoints(authority):
        by_target[(e.host, e.port)].extend(e.rules)
    network = {}
    for i, ((host, port), rules) in enumerate(sorted(by_target.items())):
        name = f"r{i}_{host.replace('.', '_')}_{port}"
        network[name] = {
            "endpoints": [_endpoint(host, port, sorted(set(rules)))],
            "binaries": [{"path": b} for b in AGENT_BINARIES],
        }
    policy = {
        "version": 1,
        "filesystem_policy": filesystem,
        "landlock": {"compatibility": "hard_requirement"},
        "process": {"run_as_user": RUN_AS, "run_as_group": RUN_AS},
    }
    if network:
        policy["network_policies"] = network
    return policy


def to_yaml(policy: dict) -> str:
    return yaml.safe_dump(policy, sort_keys=False)
