"""Derive the Cedar policy the MCP gateway evaluates for one agent.

Entity model:
  Agent::"<did>"                    the delegatee (leaf subject of its chain)
  Action::"call_tool"
  Tool::"<server>/<tool>"  in  Server::"<server>"
Context: {now, chain_exp, args}, where args is the call's argument record.

Each MCP grant becomes one permit. A grant with tool "*" covers the server.
Argument constraints become `context.args has "k" && context.args["k"] == "v"`.
The gateway evaluates Cedar only after verifying the chain and the holder's
presentation. `context.chain_exp` lets the policy refuse calls after the
credential's expiry, even if the gateway caches a verification.
"""
from __future__ import annotations

import itertools
import json

from creds.authority import Authority

ABSENT = object()
OTHER = "\u0000other"  # a value no grant mentions


def _q(s: str) -> str:
    return json.dumps(s)  # Cedar string literal escaping is JSON-compatible for our ids


def derive_cedar(agent_did: str, authority: Authority) -> str:
    out = []
    for r in authority.mcp:
        res = (f"resource in Server::{_q(r.server)}" if r.tool == "*"
               else f"resource == Tool::{_q(r.server + '/' + r.tool)}")
        cond = ["context.now < context.chain_exp"]
        cond += [f"context.args has {_q(k)} && context.args[{_q(k)}] == {_q(v) if isinstance(v, str) else int(v)}"
                 for k, v in r.args]
        out.append(
            f"permit(principal == Agent::{_q(agent_did)}, action == Action::\"call_tool\", {res})\n"
            f"when {{ {' && '.join(cond)} }};"
        )
    return "\n".join(out) + ("\n" if out else "")


def is_allowed(policy: str, agent_did: str, server: str, tool: str, args: dict, now: float, chain_exp: float,
               entities: list[dict]) -> bool:
    import cedarpy

    if not policy:
        return False
    req = {"principal": f"Agent::{_q(agent_did)}", "action": 'Action::"call_tool"',
           "resource": f"Tool::{_q(server + '/' + tool)}",
           "context": {"now": int(now), "chain_exp": int(chain_exp), "args": args}}
    return cedarpy.is_authorized(req, policy, entities).decision == cedarpy.Decision.Allow


def _arg_cases(child: Authority, parent: Authority, server: str, tool: str):
    """Representative argument records for one tool.

    Grants only test equality, so a record's outcome depends only on, per
    constrained name, which mentioned value it has, some other value, or none.
    Enumerating those classes is exact for this grammar.
    """
    vals: dict[str, set] = {}
    for r in (*child.mcp, *parent.mcp):
        if r.server == server and r.tool in ("*", tool):
            for k, v in r.args:
                vals.setdefault(k, set()).add(v)
    keys = sorted(vals)
    choices = [sorted(vals[k], key=repr) + [OTHER, ABSENT] for k in keys]
    for combo in itertools.product(*choices):
        yield {k: v for k, v in zip(keys, combo) if v is not ABSENT}


def cedar_uncovered(child_did: str, child: Authority, parent_did: str, parent: Authority,
                    catalogue: dict[str, list[str]]) -> list[str]:
    """Calls the child's Cedar policy allows that the parent's does not.

    Enumerative over a finite tool catalogue (the MCP gateway's registry) and over
    the argument equivalence classes, so it is exact for that catalogue and says
    nothing about tools outside it.
    """
    cpol, ppol = derive_cedar(child_did, child), derive_cedar(parent_did, parent)
    cents, pents = tool_entities(catalogue, child_did), tool_entities(catalogue, parent_did)
    out = []
    for server, tools in catalogue.items():
        for t in tools:
            for args in _arg_cases(child, parent, server, t):
                if (is_allowed(cpol, child_did, server, t, args, 0, 1, cents)
                        and not is_allowed(ppol, parent_did, server, t, args, 0, 1, pents)):
                    shown = {k: ("<other>" if v == OTHER else v) for k, v in args.items()}
                    out.append(f"{server}/{t}" + (f" {shown}" if shown else ""))
                    break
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
