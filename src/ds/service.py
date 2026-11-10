"""Delegation Service (DS): the trusted side of the pipeline.

Agents never hold keys or credentials. Each agent sandbox gets an opaque token,
injected by the OpenShell supervisor only on platform endpoints. With it an
agent can:
  GET  /whoami               its DID, principal, authority, expiry
  POST /delegations          ask for a subagent with a (narrower) authority
  GET  /delegations/{name}   status and output of a subagent it created

The operator (holding the user's key, outside the DS) uses:
  POST /agents               reserve an agent: the DS generates its key pair
  POST /tasks                start the root agent with the user-signed vc0

Issuance control: the DS signs a child credential with the parent's custodial
key only after the whole chain, including the child, passes check_delegation.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from creds.authority import Authority, AuthorityError
from creds.didkey import KeyPair
from creds.vc import issue
from derive.openshell import Platform, PlatformEndpoint, bind_credentials, shared_providers
from ds.checker import DecisionLog, check_delegation
from ds.launcher import LaunchError, Launcher

POC = Path(__file__).resolve().parents[2]
H = "host.openshell.internal"
DS_PORT = int(os.environ.get("POC_DS_PORT", "8700"))
PLATFORM = Platform(
    ds=PlatformEndpoint("ds", H, DS_PORT, (("GET", "/whoami"), ("POST", "/delegations"),
                                           ("GET", "/delegations/*"))),
    mcp_gateway=(H, int(os.environ.get("POC_MCP_PORT", "8900"))),
)
REPLAY_CMD = ("python3", "/usr/local/lib/poc/agent.py")
CLAUDE_CMD = ("python3", "/usr/local/lib/poc/claude_agent.py")
MODEL_API = PlatformEndpoint("model", "api.anthropic.com", 443, (("POST", "/v1/messages"),), provider="poc-model-key")
SANDBOX_NAME_MAX = 19  # OpenShell 0.1.7: "name exceeds maximum length"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,18}$")


@dataclass
class Agent:
    name: str
    key: KeyPair
    token: str
    chain: list[str] = field(default_factory=list)
    parent: str | None = None
    children: list[str] = field(default_factory=list)

    @property
    def provider(self) -> str:
        return f"tok-{self.name}"


class DS:
    def __init__(self, trusted_roots: set[str], mode: str, image: str, run_dir: Path,
                 catalogue: dict[str, list[str]] | None = None, registry=None,
                 platform: Platform = PLATFORM, agent_cmd: tuple[str, ...] = REPLAY_CMD):
        self.roots, self.mode, self.catalogue, self.platform = trusted_roots, mode, catalogue, platform
        self.key = KeyPair.generate()  # signs the decision log
        self.log = DecisionLog(run_dir / "decisions.jsonl", self.key)
        self.launcher = Launcher(image, list(agent_cmd), run_dir / "sandboxes", registry)
        self.agents: dict[str, Agent] = {}
        self.by_token: dict[str, str] = {}
        self.lock = threading.Lock()

    # --- helpers -----------------------------------------------------------
    def reserve(self, name: str, parent: str | None = None) -> Agent:
        if not NAME_RE.match(name):
            raise HTTPException(400, "invalid agent name")
        with self.lock:
            if name in self.agents:
                raise HTTPException(409, f"agent {name} exists")
            a = Agent(name, KeyPair.generate(), secrets.token_urlsafe(24), parent=parent)
            self.agents[name] = a
            self.by_token[a.token] = name
            return a

    def child_name(self, requested: str) -> str:
        """The DS names subagents: always under the interceptor's 'agent-' scope and
        within OpenShell's 19-character sandbox-name limit, unique in this run."""
        base = re.sub(r"[^a-z0-9-]", "-", requested.lower().removeprefix("agent-")).strip("-") or "sub"
        name = f"agent-{base}"[:SANDBOX_NAME_MAX].rstrip("-")
        i = 2
        while name in self.agents:
            suffix = f"-{i}"
            name = f"agent-{base}"[:SANDBOX_NAME_MAX - len(suffix)].rstrip("-") + suffix
            i += 1
        return name

    def caller(self, authorization: str | None) -> Agent:
        tok = (authorization or "").removeprefix("Bearer ").strip()
        name = self.by_token.get(tok)
        if not name:
            raise HTTPException(401, "unknown agent token")
        return self.agents[name]

    def launch(self, agent: Agent, decision, agent_args: list[str]) -> dict:
        deployed = bind_credentials(decision.policy, self.platform, agent.provider)
        self.launcher.create_provider(agent.provider, agent.token)
        try:
            timings = self.launcher.start(agent.name, deployed, agent.provider, agent_args,
                                          shared=shared_providers(self.platform), exp=decision.chain.exp,
                                          on_exit=lambda run: self.log.append(
                                              {"kind": "agent_exit", "agent": agent.name, "status": run.result,
                                               "exit_code": run.exit_code}))
        except LaunchError as e:
            self.log.append({"kind": "launch_failed", "agent": agent.name, "reason": str(e)})
            raise HTTPException(500, f"launch failed: {e}") from e
        self.log.append({"kind": "launched", "agent": agent.name, "did": agent.key.did, **timings})
        return timings

    def start_task(self, name: str, vc0: str, scenario: dict) -> dict:
        a = self.agents.get(name)
        if not a or a.chain:
            raise HTTPException(404, "reserve the agent first")
        d = check_delegation([vc0], self.roots, platform=self.platform, mode=self.mode, log=self.log,
                             catalogue=self.catalogue)
        if not d.allowed or d.chain.holder != a.key.did:
            raise HTTPException(403, d.reason if not d.allowed else "vc0 subject is not this agent")
        a.chain = [vc0]
        timings = self.launch(a, d, [_b64(scenario)])
        return {"agent": name, "did": a.key.did, **timings}

    def delegate(self, parent: Agent, req: "DelegationRequest") -> dict:
        try:
            authority = Authority.from_dict(req.authority)
        except (AuthorityError, KeyError, TypeError) as e:
            raise HTTPException(400, f"bad authority: {e}") from e
        child = self.reserve(self.child_name(req.name), parent=parent.name)
        root = parent.chain[0]
        from creds.jws import decode_unverified
        principal = decode_unverified(root)[1]["iss"]
        vc = issue(parent.key, child.key.did, authority, on_behalf_of=principal, task=req.task,
                   ttl_s=req.ttl_s, parent_token=parent.chain[-1])
        tokens = parent.chain + [vc]
        d = check_delegation(tokens, self.roots, platform=self.platform, mode=self.mode, log=self.log,
                             catalogue=self.catalogue)
        if not d.allowed:
            with self.lock:
                self.agents.pop(child.name, None)
                self.by_token.pop(child.token, None)
            raise HTTPException(403, d.reason)
        child.chain = tokens
        parent.children.append(child.name)
        try:
            timings = self.launch(child, d, [_b64(req.scenario or {"steps": []})])
        except HTTPException:
            with self.lock:  # free the name and the token; the issued VC dies unused
                self.agents.pop(child.name, None)
                self.by_token.pop(child.token, None)
            parent.children.remove(child.name)
            raise
        return {"child": child.name, "did": child.key.did, "prover": d.prover, **timings}


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode()


class DelegationRequest(BaseModel):
    name: str
    task: str
    authority: dict
    ttl_s: int = 300
    scenario: dict | None = None  # replay mode: the child's recorded steps


class AgentRequest(BaseModel):
    name: str


class PresentationRequest(BaseModel):
    agent_token: str
    audience: str
    nonce: str


class TaskRequest(BaseModel):
    name: str
    vc0: str
    scenario: dict


def make_app(ds: DS, operator_token: str, service_token: str | None = None) -> FastAPI:
    app = FastAPI(title="delegation-service")

    def operator(authorization: str | None) -> None:
        if (authorization or "") != f"Bearer {operator_token}":
            raise HTTPException(401, "operator token required")

    @app.post("/agents")
    def agents(req: AgentRequest, authorization: str | None = Header(None)):
        operator(authorization)
        a = ds.reserve(req.name)
        return {"name": a.name, "did": a.key.did}

    @app.post("/tasks")
    def tasks(req: TaskRequest, authorization: str | None = Header(None)):
        operator(authorization)
        return ds.start_task(req.name, req.vc0, req.scenario)

    @app.get("/whoami")
    def whoami(authorization: str | None = Header(None)):
        a = ds.caller(authorization)
        from creds.jws import decode_unverified
        leaf = decode_unverified(a.chain[-1])[1]
        cs = leaf["vc"]["credentialSubject"]
        return {"name": a.name, "did": a.key.did, "onBehalfOf": cs["onBehalfOf"], "task": cs["task"],
                "authority": cs["authority"], "exp": leaf["exp"], "depth": len(a.chain)}

    @app.post("/delegations")
    def delegations(req: DelegationRequest, authorization: str | None = Header(None)):
        return ds.delegate(ds.caller(authorization), req)

    @app.get("/delegations/{name}")
    def delegation_status(name: str, authorization: str | None = Header(None)):
        a = ds.caller(authorization)
        if name not in a.children:
            raise HTTPException(404, "not your subagent")
        run = ds.launcher.runs.get(name)
        if not run:
            return {"status": "unknown"}
        return {"status": run.status, "exit_code": run.exit_code, "stdout": run.stdout[-4000:]}

    @app.post("/internal/presentation")
    def presentation(req: PresentationRequest, authorization: str | None = Header(None)):
        """For relying parties on the trusted side (the MCP gateway): the DS, as custodian
        of the agent's key, presents the agent's chain to the caller's audience and nonce.
        Sandboxes cannot reach this path (their policy allows only the agent routes)."""
        if not service_token or (authorization or "") != f"Bearer {service_token}":
            raise HTTPException(401, "service token required")
        a = ds.caller(f"Bearer {req.agent_token}")
        run = ds.launcher.runs.get(a.name)
        if not a.chain or not run or run.status not in ("starting", "running"):
            raise HTTPException(401, f"agent {a.name} is not running")
        from creds.presentation import present
        return {"chain": a.chain, "presentation": present(a.key, a.chain, req.audience, req.nonce)}

    @app.get("/operator/runs")
    def runs(authorization: str | None = Header(None)):
        operator(authorization)
        return {n: {"status": r.status, "exit_code": r.exit_code, "stdout": r.stdout, "stderr": r.stderr[-1000:],
                    "did": ds.agents[n].key.did if n in ds.agents else None}
                for n, r in ds.launcher.runs.items()}

    return app
