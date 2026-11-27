"""v2 Delegation Service: a layered architecture on Docker Sandboxes.

  origin of authority   VC-JWT chain, issued and checked by the DS (unchanged from v1)
  formal containment    OpenShell Policy Prover per hop and against the root (unchanged)
  isolation boundary    one Docker Sandbox (microVM) per agent
  network enforcement   sbx host proxy, per-sandbox rules translated from the proved policy
  per-call tool control Docker MCP Gateway (in each sandbox's path) -> our Cedar gateway
                        (stands in for Docker's Cedar MCP policies, which need a paid
                        AI Governance licence and are not evaluated without one)

Only `launch` differs from v1: the DS API, issuance control and the decision log are
the same code (ds/service.py).
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException

from derive.openshell import Platform, PlatformEndpoint
from derive.sbx import translate
from ds.launcher import LaunchError
from ds.launcher_sbx import SbxLauncher
from ds.service import DS, DS_PORT, REPLAY_CMD, Agent

H2 = "host.docker.internal"  # the guest's name for the host; the proxy sees it as localhost
MCP_PORT = int(os.environ.get("POC_MCP_PORT", "8900"))
PLATFORM_V2 = Platform(
    ds=PlatformEndpoint("ds", H2, DS_PORT, (("GET", "/whoami"), ("POST", "/delegations"),
                                            ("GET", "/delegations/*"))),
    mcp_gateway=None,  # MCP goes through the Docker MCP Gateway, not through the network policy
)
MODEL_API_V2 = PlatformEndpoint("model", "api.anthropic.com", 443, (("POST", "/v1/messages"),))


class DSv2(DS):
    def __init__(self, trusted_roots: set[str], mode: str, template: str, run_dir: Path,
                 catalogue: dict[str, list[str]] | None = None, platform: Platform = PLATFORM_V2,
                 agent_cmd: tuple[str, ...] = REPLAY_CMD, model_key: str | None = None):
        super().__init__(trusted_roots, mode, template, run_dir, catalogue=catalogue, registry=None,
                         platform=platform, agent_cmd=agent_cmd)
        self.model_key = model_key
        self.launcher = SbxLauncher(
            template, list(agent_cmd), run_dir / "sandboxes", run_dir / "workspace",
            mcp_url=f"http://localhost:{MCP_PORT}",
            agent_env={"POC_DS_URL": f"http://{H2}:{DS_PORT}", "POC_MCP_MODE": "docker"})

    def launch(self, agent: Agent, decision, agent_args: list[str]) -> dict:
        spec = translate(decision.policy)
        servers = sorted({r.server for r in decision.chain.authority.mcp})
        try:
            timings = self.launcher.start(
                agent.name, spec, agent.token, servers, agent_args, model_key=self.model_key,
                exp=decision.chain.exp,
                on_exit=lambda run: self.log.append({"kind": "agent_exit", "agent": agent.name,
                                                     "status": run.result, "exit_code": run.exit_code,
                                                     **({"drift": run.drift} if getattr(run, "drift", None)
                                                        else {})}))
        except LaunchError as e:
            self.log.append({"kind": "launch_failed", "agent": agent.name, "reason": str(e)})
            raise HTTPException(500, f"launch failed: {e}") from e
        self.log.append({"kind": "launched", "agent": agent.name, "did": agent.key.did, "runtime": "sbx",
                         "rules": len(spec.rules), "mounts": [m.target + ":" + m.mode for m in spec.mounts],
                         "mcp": servers, **timings})
        return timings
