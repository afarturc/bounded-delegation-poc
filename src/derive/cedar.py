"""Derive the Cedar policy the MCP gateway evaluates for one agent.

Entity model:
  Agent::"<did>"                    the delegatee (leaf subject of its chain)
  Action::"call_tool"
  Tool::"<server>/<tool>"  in  Server::"<server>"

Each MCP grant becomes one permit. A grant with tool "*" covers the server.
The gateway only evaluates Cedar after verifying the chain and the holder's
presentation; `context.chain_exp` lets the policy refuse calls after the
credential's expiry even if the gateway caches a verification.
"""
from __future__ import annotations

import json

from creds.authority import Authority


def _q(s: str) -> str:
    return json.dumps(s)  # Cedar string literal escaping is JSON-compatible for our ids


def derive_cedar(agent_did: str, authority: Authority) -> str:
    out = []
    for r in authority.mcp:
        res = (f"resource in Server::{_q(r.server)}" if r.tool == "*"
               else f"resource == Tool::{_q(r.server + '/' + r.tool)}")
        out.append(
            f"permit(principal == Agent::{_q(agent_did)}, action == Action::\"call_tool\", {res})\n"
            f"when {{ context.now < context.chain_exp }};"
        )
    return "\n".join(out) + ("\n" if out else "")


def cedar_uncovered(child_did: str, child: Authority, parent_did: str, parent: Authority,
                    catalogue: dict[str, list[str]]) -> list[str]:
    """Tools the child's Cedar policy allows that the parent's does not.

    Enumerative over a finite tool catalogue (the MCP gateway's registry), so it
    is exact for that catalogue and says nothing about tools outside it.
    """
    import cedarpy

    cpol, ppol = derive_cedar(child_did, child), derive_cedar(parent_did, parent)
    out = []
    for server, tools in catalogue.items():
        for t in tools:
            def ok(did: str, pol: str) -> bool:
                if not pol:
                    return False
                req = {"principal": f"Agent::{_q(did)}", "action": 'Action::"call_tool"',
                       "resource": f"Tool::{_q(server + '/' + t)}", "context": {"now": 0, "chain_exp": 1}}
                return cedarpy.is_authorized(req, pol, tool_entities(catalogue, did)).decision == cedarpy.Decision.Allow
            if ok(child_did, cpol) and not ok(parent_did, ppol):
                out.append(f"{server}/{t}")
    return out


def tool_entities(catalogue: dict[str, list[str]], agent_did: str) -> list[dict]:
    """Entities for a tool catalogue {server: [tool, ...]} plus the agent."""
    ents = [{"uid": {"type": "Agent", "id": agent_did}, "attrs": {}, "parents": []}]
    for server, tools in catalogue.items():
        ents.append({"uid": {"type": "Server", "id": server}, "attrs": {}, "parents": []})
        for t in tools:
            ents.append({"uid": {"type": "Tool", "id": f"{server}/{t}"}, "attrs": {},
                         "parents": [{"type": "Server", "id": server}]})
    return ents
