#!/usr/bin/env python3
"""Experiment 03: our abstract containment vs the prover on derived policies.

Each pair is (child, parent) authority. We report:
  own    = creds.authority.contained(child, parent)
  prover = openshell-prover on derive_policy(child) vs derive_policy(parent)
"""
import json
import sys
from pathlib import Path

POC = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(POC / "src"))
from creds.authority import Authority, contained  # noqa: E402
from derive.openshell import Platform, PlatformEndpoint, derive_policy  # noqa: E402
from ds.checker import run_prover  # noqa: E402
from derive.cedar import cedar_uncovered  # noqa: E402

CATALOGUE = {"tracker": ["search_issues", "create_issue", "delete_issue"], "billing": ["refund"]}

H, R = "host.openshell.internal", 8800
PLATFORM = Platform(ds=PlatformEndpoint("ds", H, 8700, (("GET", "/nonce"), ("POST", "/delegations"))),
                    mcp_gateway=(H, 8900))


def http(*rules):
    return [{"host": H, "port": R, "method": m, "path": p} for m, p in rules]


PARENT = {"fs": {"/workspace": "rw"},
          "http": http(("GET", "/repos/acme/app/**"), ("POST", "/repos/acme/app/issues")),
          "mcp": [{"server": "tracker", "tool": "search_issues"}]}
PAIRS = [
    ("identical", PARENT, PARENT),
    ("drop everything", {}, PARENT),
    ("fs rw -> ro, same path", {"fs": {"/workspace": "ro"}}, PARENT),
    ("fs subdirectory", {"fs": {"/workspace/subtask": "rw"}}, PARENT),
    ("fs sibling path", {"fs": {"/workspace2": "ro"}}, PARENT),
    ("fs ro -> rw", {"fs": {"/workspace": "rw"}}, {"fs": {"/workspace": "ro"}}),
    ("fs grant /tmp rw", {"fs": {"/tmp": "rw"}}, PARENT),
    ("REST narrower path", {"http": http(("GET", "/repos/acme/app/issues/**"))}, PARENT),
    ("REST exact path under /**", {"http": http(("GET", "/repos/acme/app/issues/1"))}, PARENT),
    ("REST parent dir of /** (bare prefix)", {"http": http(("GET", "/repos/acme/app"))}, PARENT),
    ("REST wider segment wildcard", {"http": http(("GET", "/repos/*/app/**"))}, PARENT),
    ("REST new method", {"http": http(("POST", "/repos/acme/app/pulls"))}, PARENT),
    ("REST method * vs GET", {"http": http(("*", "/repos/acme/app/issues"))}, PARENT),
    ("REST new port", {"http": [{"host": H, "port": 9999, "method": "GET", "path": "/x"}]}, PARENT),
    ("REST new host", {"http": [{"host": "api.github.com", "port": 443, "method": "GET", "path": "/x"}]}, PARENT),
    ("MCP same tool", {"mcp": [{"server": "tracker", "tool": "search_issues"}]}, PARENT),
    ("MCP extra tool, same server", {"mcp": [{"server": "tracker", "tool": "delete_issue"}]}, PARENT),
    ("MCP all tools", {"mcp": [{"server": "tracker", "tool": "*"}]}, PARENT),
    ("MCP new server", {"mcp": [{"server": "billing", "tool": "refund"}]}, PARENT),
]


def classify(own: bool, prover: str) -> str:
    if prover == "within_boundary":
        return "agree" if own else "PROVER MORE PERMISSIVE"
    if prover == "exceeds_boundary":
        return "agree" if not own else "PROVER STRICTER"
    return f"prover {prover}" + (" (own: contained)" if own else " (own: not contained)")


rows, raw = [], []
for name, child, parent in PAIRS:
    c, p = Authority.from_dict(child), Authority.from_dict(parent)
    own = contained(c, p)
    res = run_prover(derive_policy(c, PLATFORM), derive_policy(p, PLATFORM))
    cls = classify(own, res["result"])
    cedar = cedar_uncovered("did:child", c, "did:parent", p, CATALOGUE)
    combined = "reject" if (res["result"] != "within_boundary" or cedar) else "accept"
    raw.append({"case": name, "own": own, **res, "class": cls, "cedar_extra": cedar, "prover+cedar": combined})
    rows.append(f"| {name} | {'contained' if own else 'not contained'} | `{res['result']}` | {cls} | {', '.join(cedar) or '—'} | {combined} | {res['ms']} | {res.get('detail','')[:110].replace('|','/')} |")
    print(f"{name:40s} own={own!s:5s} prover={res['result']:18s} cedar_extra={cedar} -> {combined:6s} {cls}")

md = ["# Results: own containment vs prover on derived policies", "",
      "| Case | Own check | Prover | Own vs prover | Cedar: extra tools | Prover + Cedar (strict) | Prover ms | Detail |", "|---|---|---|---|---|---|---|---|", *rows, ""]
here = Path(__file__).parent
(here / "results.md").write_text("\n".join(md))
(here / "results.json").write_text(json.dumps(raw, indent=2))
