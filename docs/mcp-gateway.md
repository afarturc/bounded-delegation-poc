# MCP gateway (F5)

The policy enforcement point for tool calls. Code: `src/mcp_gateway/gateway.py`. Toy upstream
servers: `src/mcp_servers/toy.py` (`tracker`, `repo`).

## Path of one tool call

```
agent (sandbox) ──POST /mcp/tracker──▶ OpenShell supervisor ──(injects agent token)──▶ MCP gateway :8900
                                                                                         │ 1. nonce
                                                                                         ▼
                                                     DS /internal/presentation (custodian of the agent key)
                                                                                         │ chain + VP(aud, nonce)
                                                                                         ▼
                                     2. verify chain against the user roots, then verify the presentation
                                     3. Cedar(agent DID, tool, args, now < chain exp), derived from the leaf
                                     4. forward with X-Agent / X-On-Behalf-Of ──▶ upstream MCP :8901
```

- The sandbox policy allows `POST /mcp/<server>` on the gateway, only for servers named in the
  agent's authority, and nothing on the upstream port. A direct call to `:8901` fails with
  `EACCES` (attack A6).
- The gateway trusts the DS to sign only for the agent that owns a token. It does not trust
  the DS on what that agent may do: it verifies the chain itself, and so checks again at use
  time what the DS checked at issuance. The DS refuses presentations for agents that are no
  longer running, so a token dies with its sandbox.
- `tools/list` is filtered to the granted tools. This is a convenience, and enforcement happens
  only on `tools/call`.
- MCP subset: JSON-RPC over HTTP POST with JSON responses, with no SSE and no sessions.

## Argument attenuation

Authority grammar: `mcp: [{server, tool | "*", args?: {name: string | int}}]`. The args are
equality constraints. A child grant is contained if a parent grant covers its server and tool,
and every parent constraint appears in the child, so a child may add constraints but never drop
or change one.

Cedar: each constraint becomes `context.args has "k" && context.args["k"] == v`.
The Cedar-layer check in the DS (`cedar_uncovered`) enumerates the catalogue's tools and, per
constrained argument, each mentioned value, one unmentioned value and absence. With equality
only, this is exact for the catalogue.

## Results (scenario `legit`, 2026-11-10, all layers on)

| Agent | Call | Decision | Layer |
|---|---|---|---|
| A | `tracker/list_issues {repo: acme/app}` | allow | gateway (Cedar) |
| A | `tracker/list_issues {repo: acme/secret}` | deny | gateway: argument |
| A | `repo/open_pr` | deny | gateway: tool not granted by the user |
| A | POST to upstream `:8901` directly | deny (`EACCES`) | OpenShell network policy |
| B | `tracker/get_issue {acme/app, 1}`, `comment_issue` | allow | gateway |
| B | `get_issue {acme/secret, 1}`, `label_issue` | deny | gateway: argument, tool not delegated |
| B → C3 | `get_issue` with no `repo` constraint | deny at issuance | DS: own containment |
| C2 | `get_issue {acme/app, 1}` | allow | gateway |
| C2 | `get_issue {acme/app, 2}`, `comment_issue` | deny | gateway: argument, tool |

Only the allowed calls reached the upstream servers (`run/legit/upstream.jsonl`).

Measured cost per call: about 2 ms for presentation and chain verification (DS round trip
included), and 0.4–0.8 ms for Cedar. The first call per chain costs about 13 ms (policy
derivation and a cold start).

## Findings

1. **The same resource can be delegated with different authority on each channel.** In a first
   version of the scenario, C was limited to issue 1 over HTTP but held `get_issue {repo: acme/app}`
   over MCP, so it read issue 2 through MCP while HTTP denied it. Each layer enforced exactly
   what was delegated. Nothing in the grammar, the prover or Cedar relates the two channels,
   since they describe different resources. Keeping them consistent is the delegator's job.
   This is a question for the supervisor about the authority model: per channel, or per resource?
2. **Argument constraints need a type discipline.** `number: 1` does not match `"1"`. Cedar
   compares typed values, so the grammar fixes strings and integers, and the gateway turns
   floats into strings (Cedar has no floats).
3. **The gateway depends on the DS at use time** (one presentation per call). Caching per chain
   hash until `exp` would remove the round trip at the cost of revocation latency. It is left
   uncached, so that revocation and agent exit take effect at once.
