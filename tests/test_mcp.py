"""F5: MCP argument constraints, Cedar derivation with args, and the MCP gateway."""
import json

import pytest

from creds.authority import Authority, uncovered
from creds.didkey import KeyPair
from creds.presentation import present
from creds.vc import issue
from derive.cedar import cedar_uncovered, derive_cedar, is_allowed, tool_entities
from mcp_gateway.gateway import Gateway, new_log

CAT = {"tracker": ["list_issues", "get_issue", "label_issue"], "repo": ["read_file"]}
APP = {"repo": "acme/app"}
PARENT = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "*", "args": APP}]})


def test_child_must_keep_parent_arg_constraints():
    keeps = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue", "args": APP}]})
    adds = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue", "args": {**APP, "x": "1"}}]})
    drops = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue"}]})
    changes = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue", "args": {"repo": "acme/secret"}}]})
    assert uncovered(keeps, PARENT) == [] and uncovered(adds, PARENT) == []
    assert uncovered(drops, PARENT) == ["mcp tracker/get_issue"]
    assert uncovered(changes, PARENT) == ["mcp tracker/get_issue {'repo': 'acme/secret'}"]


def test_args_roundtrip():
    a = Authority.from_dict({"mcp": [{"server": "t", "tool": "x", "args": {"b": "2", "a": "1"}}]})
    assert Authority.from_dict(a.to_dict()) == a
    with pytest.raises(ValueError):
        Authority.from_dict({"mcp": [{"server": "t", "tool": "x", "args": {"n": 1.5}}]})


def test_cedar_enforces_args_and_expiry():
    did = "did:key:zA"
    pol, ents = derive_cedar(did, PARENT), tool_entities(CAT, did)
    assert is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/app", "number": 1}, 5, 10, ents)
    assert not is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/secret"}, 5, 10, ents)
    assert not is_allowed(pol, did, "tracker", "get_issue", {}, 5, 10, ents)
    assert not is_allowed(pol, did, "repo", "read_file", {"repo": "acme/app"}, 5, 10, ents)
    assert not is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/app"}, 11, 10, ents)


def test_cedar_layer_finds_argument_amplification():
    drops = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue"}]})
    keeps = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue", "args": APP}]})
    assert cedar_uncovered("did:c", drops, "did:p", PARENT, CAT) == ["tracker/get_issue {'repo': '<other>'}"]
    assert cedar_uncovered("did:c", keeps, "did:p", PARENT, CAT) == []


class FakeDS:
    """Stands in for POST /internal/presentation."""

    def __init__(self, agents):
        self.agents = agents  # token -> (KeyPair, chain)

    def post(self, path, json):
        class R:
            pass
        r = R()
        if json["agent_token"] not in self.agents:
            r.status_code, r.json, r.text = 401, (lambda: {"detail": "unknown agent token"}), ""
            return r
        key, chain = self.agents[json["agent_token"]]
        body = {"chain": chain, "presentation": present(key, chain, json["audience"], json["nonce"])}
        r.status_code, r.json = 200, (lambda: body)
        return r


@pytest.fixture
def gw(tmp_path):
    user, a = KeyPair.generate(), KeyPair.generate()
    vc0 = issue(user, a.did, PARENT, on_behalf_of=user.did, task="t", ttl_s=600)
    g = Gateway({user.did}, CAT, "http://ds", "svc", "http://up", new_log(tmp_path / "gw.jsonl"))
    g.ds = FakeDS({"tok-a": (a, [vc0])})
    calls = []

    class Up:
        def post(self, url, json, headers):
            calls.append((url, json, headers))

            class R:
                content = b"x"
                def json(self_inner):
                    return {"jsonrpc": "2.0", "id": json["id"], "result": {"ok": True}}
            return R()
    g.up = Up()
    return g, calls, user, a, tmp_path


def call(tool, **args):
    return {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": tool, "arguments": args}}


def test_gateway_allows_and_forwards_with_context(gw):
    g, calls, user, a, _ = gw
    status, body = g.handle("tracker", call("get_issue", repo="acme/app", number=1), "Bearer tok-a")
    assert status == 200 and body["result"] == {"ok": True}
    assert calls[0][2] == {"X-Agent": a.did, "X-On-Behalf-Of": user.did}


def test_gateway_denies_without_forwarding(gw):
    g, calls, *_ , tmp = gw
    _, body = g.handle("tracker", call("get_issue", repo="acme/secret", number=1), "Bearer tok-a")
    assert body["error"]["code"] == -32001
    _, body = g.handle("repo", call("read_file", repo="acme/app", path="README.md"), "Bearer tok-a")
    assert "error" in body
    status, body = g.handle("tracker", call("get_issue", repo="acme/app"), "Bearer stolen")
    assert status == 401
    assert calls == []
    recs = [json.loads(l)["record"] for l in (tmp / "gw.jsonl").read_text().splitlines()]
    assert [r["allowed"] for r in recs] == [False, False, False]


def test_integer_arg_constraint():
    did = "did:key:zC"
    one = Authority.from_dict({"mcp": [{"server": "tracker", "tool": "get_issue", "args": {**APP, "number": 1}}]})
    pol, ents = derive_cedar(did, one), tool_entities(CAT, did)
    assert is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/app", "number": 1}, 5, 10, ents)
    assert not is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/app", "number": 2}, 5, 10, ents)
    assert not is_allowed(pol, did, "tracker", "get_issue", {"repo": "acme/app", "number": "1"}, 5, 10, ents)
    assert uncovered(one, PARENT) == [] and cedar_uncovered(did, one, "did:p", PARENT, CAT) == []
