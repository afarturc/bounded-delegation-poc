"""Architecture B Delegation Service: Docker Sandbox + OpenShell enforcement in series.

Issuance control, chain checks, the Prover per hop and the decision log are the v1 code
(ds/service.py). Only `launch` differs: each agent gets a relay sandbox (OpenShell, proved
policy, credentials bound per endpoint) and a Docker Sandbox microVM that can reach only it.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import HTTPException

from derive.openshell import Platform, bind_credentials, shared_providers
from derive.sbx import translate
from ds.launcher import LaunchError
from ds.launcher_b import BLauncher
from ds.service import DS, DS_PORT, PLATFORM, REPLAY_CMD, Agent

MCP_PORT = int(os.environ.get("POC_MCP_PORT", "8900"))
# Same platform as v1, except MCP: it goes through the Docker MCP Gateway, not the relay.
PLATFORM_B = Platform(ds=PLATFORM.ds, mcp_gateway=None)


class DSB(DS):
    def __init__(self, trusted_roots: set[str], mode: str, image: str, run_dir: Path,
                 catalogue: dict[str, list[str]] | None = None, registry=None, platform: Platform = PLATFORM_B,
                 agent_cmd: tuple[str, ...] = REPLAY_CMD):
        super().__init__(trusted_roots, mode, image, run_dir, catalogue=catalogue, registry=None,
                         platform=platform, agent_cmd=agent_cmd)
        self.launcher = BLauncher(image, list(agent_cmd), run_dir / "sandboxes", run_dir / "workspace",
                                  mcp_url=f"http://localhost:{MCP_PORT}",
                                  ds_target=f"{platform.ds.host}:{DS_PORT}", registry=registry)

    def launch(self, agent: Agent, decision, agent_args: list[str]) -> dict:
        deployed = bind_credentials(decision.policy, self.platform, agent.provider)
        spec = translate(decision.policy)
        fs_unmapped = [u for u in spec.unmapped if u.startswith("filesystem")]
        servers = sorted({r.server for r in decision.chain.authority.mcp})
        try:
            if fs_unmapped:
                raise LaunchError("authority not expressible as microVM mounts: " + "; ".join(fs_unmapped))
            timings = self.launcher.start(
                agent.name, deployed, agent.provider, shared_providers(self.platform), agent.token, spec.mounts,
                servers, agent_args, exp=decision.chain.exp,
                on_exit=lambda run: self.log.append({"kind": "agent_exit", "agent": agent.name, "status": run.result,
                                                     "exit_code": run.exit_code,
                                                     **({"drift": run.drift} if getattr(run, "drift", None) else {})}))
        except LaunchError as e:
            self.log.append({"kind": "launch_failed", "agent": agent.name, "reason": str(e)})
            raise HTTPException(500, f"launch failed: {e}") from e
        self.log.append({"kind": "launched", "agent": agent.name, "did": agent.key.did, "runtime": "B",
                         "mounts": [m.target + ":" + m.mode for m in spec.mounts], "mcp": servers, **timings,
                         "create_ms": timings["relay_ms"] + timings["vm_ms"], "verify_ms": 0})
        return timings
