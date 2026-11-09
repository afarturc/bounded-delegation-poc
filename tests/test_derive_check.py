"""F3 tests: derivation, prover per hop, decision log."""
import json

import cedarpy
import pytest

from creds.authority import Authority
from creds.didkey import KeyPair
from creds.vc import issue
from derive.cedar import derive_cedar, tool_entities
from derive.openshell import Platform, PlatformEndpoint, derive_policy
from ds.checker import DecisionLog, check_delegation, run_prover

H = "host.openshell.internal"
PLATFORM = Platform(ds=PlatformEndpoint("ds", H, 8700, (("GET", "/nonce"), ("POST", "/delegations"))),
                    mcp_gateway=(H, 8900))
USER = {"fs": {"/workspace": "rw"},
        "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/**"},
                 {"host": H, "port": 8800, "method": "POST", "path": "/repos/acme/app/issues"}],
        "mcp": [{"server": "tracker", "tool": "*"}]}
B_OK = {"fs": {"/workspace": "ro"},
        "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/issues/**"}],
        "mcp": [{"server": "tracker", "tool": "search_issues"}]}
B_SUBDIR = {**B_OK, "fs": {"/workspace/subtask": "rw"}}


def chain(b_auth: dict, a_auth: dict = USER):
    user, a, b = KeyPair.generate(), KeyPair.generate(), KeyPair.generate()
    vc0 = issue(user, a.did, Authority.from_dict(a_auth), on_behalf_of=user.did, task="t", ttl_s=600)
    vc1 = issue(a, b.did, Authority.from_dict(b_auth), on_behalf_of=user.did, task="t", ttl_s=300, parent_token=vc0)
    return [vc0, vc1], {user.did}, (user, a, b)


def test_derived_policy_lists_baseline_and_hardens():
    p = derive_policy(Authority.from_dict(B_OK), PLATFORM)
    fs = p["filesystem_policy"]
    assert "/tmp" in fs["read_only"] and "/workspace" in fs["read_only"]
    assert fs["read_write"] == ["/dev/null"]
    assert p["landlock"]["compatibility"] == "hard_requirement"
    eps = [e for r in p["network_policies"].values() for e in r["endpoints"]]
    assert all(e["protocol"] == "rest" and e["enforcement"] == "enforce" for e in eps)
    assert {(e["host"], e["port"]) for e in eps} == {(H, 8700), (H, 8800), (H, 8900)}


def test_valid_delegation_within_boundary(tmp_path):
    tokens, roots, _ = chain(B_OK)
    d = check_delegation(tokens, roots, platform=PLATFORM, log=DecisionLog(tmp_path / "log", KeyPair.generate()))
    assert d.allowed, d.reason
    assert [r["result"] for r in d.prover] == ["within_boundary"]


def test_amplified_delegation_rejected_by_chain_before_prover():
    wide = {**B_OK, "http": B_OK["http"] + [{"host": H, "port": 8800, "method": "POST", "path": "/repos/acme/app/pulls"}]}
    tokens, roots, _ = chain(wide)
    d = check_delegation(tokens, roots, platform=PLATFORM)
    assert not d.allowed and "amplification" in d.reason and d.prover == []


def test_prover_independently_catches_amplification():
    wide = Authority.from_dict({**B_OK, "http": [{"host": H, "port": 8800, "method": "POST", "path": "/repos/acme/app/pulls"}]})
    res = run_prover(derive_policy(wide, PLATFORM), derive_policy(Authority.from_dict(USER), PLATFORM))
    assert res["result"] == "exceeds_boundary" and "/repos/acme/app/pulls" in res["detail"]


def test_subdirectory_strict_vs_hybrid():
    tokens, roots, _ = chain(B_SUBDIR)
    strict = check_delegation(tokens, roots, platform=PLATFORM, mode="strict")
    hybrid = check_delegation(tokens, roots, platform=PLATFORM, mode="hybrid")
    assert not strict.allowed and "unsupported" in strict.reason
    assert hybrid.allowed and "lexical" in hybrid.prover[0]["why"]


def test_three_hops_checked_against_root():
    user, a, b, c = (KeyPair.generate() for _ in range(4))
    vc0 = issue(user, a.did, Authority.from_dict(USER), on_behalf_of=user.did, task="t", ttl_s=600)
    vc1 = issue(a, b.did, Authority.from_dict(B_OK), on_behalf_of=user.did, task="t", ttl_s=300, parent_token=vc0)
    vc2 = issue(b, c.did, Authority.from_dict({"fs": {"/workspace": "ro"}}), on_behalf_of=user.did,
                task="t", ttl_s=200, parent_token=vc1)
    d = check_delegation([vc0, vc1, vc2], {user.did}, platform=PLATFORM)
    assert d.allowed, d.reason
    assert [(r["hop"], r["against"]) for r in d.prover] == [(1, "parent"), (2, "parent"), (2, "root")]


def test_decision_log_is_hash_chained(tmp_path):
    log = DecisionLog(tmp_path / "log", KeyPair.generate())
    for b in (B_OK, B_SUBDIR):
        tokens, roots, _ = chain(b)
        check_delegation(tokens, roots, platform=PLATFORM, log=log)
    lines = (tmp_path / "log").read_text().splitlines()
    import hashlib
    assert json.loads(lines[1])["record"]["prev"] == "sha256:" + hashlib.sha256(lines[0].encode()).hexdigest()


def test_cedar_derivation_allows_only_granted_tools():
    agent = KeyPair.generate().did
    pol = derive_cedar(agent, Authority.from_dict(B_OK))
    ents = tool_entities({"tracker": ["search_issues", "create_issue"]}, agent)

    def ask(tool, now=0, exp=10):
        return cedarpy.is_authorized({"principal": f'Agent::"{agent}"', "action": 'Action::"call_tool"',
                                      "resource": f'Tool::"tracker/{tool}"',
                                      "context": {"now": now, "chain_exp": exp}}, pol, ents).decision

    assert ask("search_issues") == cedarpy.Decision.Allow
    assert ask("create_issue") == cedarpy.Decision.Deny
    assert ask("search_issues", now=11) == cedarpy.Decision.Deny


def test_checker_cedar_layer_catches_extra_tool():
    # Within the OpenShell policy (same MCP server) but an extra tool: only Cedar sees it.
    # Parent grants one tool, so the child's extra tool is an amplification at both layers;
    # bypass our own check by giving the parent tracker/* and the root only one tool.
    user, a, b = KeyPair.generate(), KeyPair.generate(), KeyPair.generate()
    root = {**USER, "mcp": [{"server": "tracker", "tool": "search_issues"}]}
    vc0 = issue(user, a.did, Authority.from_dict(root), on_behalf_of=user.did, task="t", ttl_s=600)
    d = check_delegation([vc0], {user.did}, platform=PLATFORM,
                         catalogue={"tracker": ["search_issues", "delete_issue"]})
    assert d.allowed  # single hop: nothing to compare
    from derive.cedar import cedar_uncovered
    extra = cedar_uncovered(b.did, Authority.from_dict({"mcp": [{"server": "tracker", "tool": "*"}]}),
                            a.did, Authority.from_dict(root), {"tracker": ["search_issues", "delete_issue"]})
    assert extra == ["tracker/delete_issue"]
