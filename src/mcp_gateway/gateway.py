"""MCP gateway: the policy enforcement point for tool calls (trusted, host side).

Agents reach MCP servers only through this gateway: their OpenShell policy allows
POST /mcp/<server> here and nothing on the upstream port. For every request:

  1. Authenticate: the supervisor injects the agent's opaque token on this endpoint
     only, so the agent never sees it.
  2. Holder binding and chain verification at use: the gateway issues a nonce and
     asks the DS (custodian of the agent's key) for a presentation of the agent's
     chain to this audience. It then verifies the chain against the user roots and
     the presentation itself. It trusts the DS to sign for the agent that owns the
     token, not to say what that agent may do.
  3. Authorise: Cedar, derived from the verified leaf authority, over (agent, tool,
     arguments, now < chain exp).
  4. Forward allowed calls to the upstream server with X-Agent / X-On-Behalf-Of,
     and log every decision to a signed, hash-chained log.
"""
from __future__ import annotations

import hashlib
import time

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from creds.didkey import KeyPair
from creds.presentation import PresentationError, Verifier, chain_hash
from creds.vc import ChainError, VerifiedChain
from derive.cedar import derive_cedar, is_allowed, tool_entities
from ds.checker import DecisionLog

AUDIENCE = "urn:poc:mcp-gateway"
DENIED = -32001


class Denied(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def cedar_args(v):
    """Cedar has no floats or nulls: render floats as strings, drop nulls."""
    if isinstance(v, dict):
        return {k: cedar_args(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [cedar_args(x) for x in v if x is not None]
    if isinstance(v, float):
        return str(v)
    return v


class Gateway:
    def __init__(self, roots: set[str], catalogue: dict[str, list[str]], ds_url: str, ds_service_token: str,
                 upstream_url: str, log: DecisionLog):
        self.catalogue, self.ds_url, self.upstream = catalogue, ds_url, upstream_url
        self.verifier = Verifier(AUDIENCE, roots)
        self.ds = httpx.Client(base_url=ds_url, headers={"Authorization": f"Bearer {ds_service_token}"}, timeout=10)
        self.up = httpx.Client(timeout=30)
        self.log = log
        self._policies: dict[str, str] = {}

    def resolve(self, agent_token: str) -> tuple[VerifiedChain, str]:
        nonce = self.verifier.nonce()
        r = self.ds.post("/internal/presentation", json={"agent_token": agent_token, "audience": AUDIENCE,
                                                         "nonce": nonce})
        if r.status_code != 200:
            raise Denied(401, f"DS refused a presentation: {r.json().get('detail', r.text)[:200]}")
        body = r.json()
        try:
            chain = self.verifier.verify(body["chain"], body["presentation"])
        except (ChainError, PresentationError) as e:
            raise Denied(401, f"chain or presentation invalid: {e}") from e
        h = chain_hash(body["chain"])
        if h not in self._policies:
            self._policies[h] = derive_cedar(chain.holder, chain.authority)
        return chain, self._policies[h]

    def handle(self, server: str, msg: dict, authorization: str | None) -> tuple[int, dict]:
        t0 = time.perf_counter()
        rid, method, params = msg.get("id"), msg.get("method", ""), msg.get("params") or {}
        rec = {"kind": "tool_call", "server": server, "method": method}
        try:
            token = (authorization or "").removeprefix("Bearer ").strip()
            if not token:
                raise Denied(401, "no agent credential")
            chain, policy = self.resolve(token)
        except Denied as e:
            self.log.append({**rec, "allowed": False, "reason": str(e)})
            return e.status, {"jsonrpc": "2.0", "id": rid, "error": {"code": DENIED, "message": str(e)}}
        t1 = time.perf_counter()
        rec.update(agent=chain.holder, on_behalf_of=chain.root, depth=len(chain.payloads),
                   policy_sha256=hashlib.sha256(policy.encode()).hexdigest()[:16])
        if server not in self.catalogue:
            allowed, reason = False, "unknown server"
        elif method == "tools/call":
            tool, args = params.get("name", ""), params.get("arguments") or {}
            rec.update(tool=tool, args=args)
            allowed = is_allowed(policy, chain.holder, server, tool, cedar_args(args), time.time(), chain.exp,
                                 tool_entities(self.catalogue, chain.holder))
            reason = "permitted by the delegated authority" if allowed else "not permitted by the delegated authority"
        else:
            allowed, reason = True, "protocol method"
        t2 = time.perf_counter()
        timing = {"verify_ms": round((t1 - t0) * 1000, 1), "cedar_ms": round((t2 - t1) * 1000, 2)}
        if not allowed:
            self.log.append({**rec, "allowed": False, "reason": reason, **timing})
            return 200, {"jsonrpc": "2.0", "id": rid, "error": {"code": DENIED, "message": f"denied: {reason}"}}
        r = self.up.post(f"{self.upstream}/mcp/{server}", json=msg,
                         headers={"X-Agent": chain.holder, "X-On-Behalf-Of": chain.root})
        out = r.json() if r.content else {}
        if method == "tools/list" and "result" in out:
            granted = {r.tool for r in chain.authority.mcp if r.server == server}
            out["result"]["tools"] = [t for t in out["result"]["tools"] if "*" in granted or t["name"] in granted]
        timing["upstream_ms"] = round((time.perf_counter() - t2) * 1000, 1)
        self.log.append({**rec, "allowed": True, "reason": reason, **timing})
        return 200, out


def make_app(gw: Gateway) -> FastAPI:
    app = FastAPI(title="mcp-gateway")

    @app.post("/mcp/{server}")
    async def mcp(server: str, request: Request, authorization: str | None = Header(None)):
        from starlette.concurrency import run_in_threadpool
        msg = await request.json()
        status, body = await run_in_threadpool(gw.handle, server, msg, authorization)
        return JSONResponse(body if body else {}, status_code=status)

    return app


def new_log(path) -> DecisionLog:
    return DecisionLog(path, KeyPair.generate())
