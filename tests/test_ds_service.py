"""DS HTTP surface: the internal presentation route only serves running agents."""
from fastapi.testclient import TestClient

from creds.authority import Authority
from creds.didkey import KeyPair
from creds.vc import issue
from ds.launcher import AgentRun
from ds.service import DS, make_app


def setup(tmp_path, status):
    user = KeyPair.generate()
    ds = DS({user.did}, "strict", "unused", tmp_path)
    a = ds.reserve("agent-a")
    a.chain = [issue(user, a.key.did, Authority(), on_behalf_of=user.did, task="t", ttl_s=60)]
    ds.launcher.runs["agent-a"] = AgentRun("agent-a", status=status)
    return a, TestClient(make_app(ds, "op", "svc"))


def ask(client, a, auth="Bearer svc"):
    return client.post("/internal/presentation", json={"agent_token": a.token, "audience": "x", "nonce": "n"},
                       headers={"Authorization": auth})


def test_running_agent_gets_presentation(tmp_path):
    a, c = setup(tmp_path, "running")
    r = ask(c, a)
    assert r.status_code == 200 and r.json()["chain"] == a.chain


def test_token_dies_with_the_agent(tmp_path):
    for status in ("exited", "expired", "failed"):
        a, c = setup(tmp_path / status, status)
        assert ask(c, a).status_code == 401


def test_route_needs_service_token(tmp_path):
    a, c = setup(tmp_path, "running")
    assert ask(c, a, "Bearer op").status_code == 401


def test_child_names_fit_openshell(tmp_path):
    user = KeyPair.generate()
    ds = DS({user.did}, "strict", "unused", tmp_path)
    for req in ("issue1-diagnosis-and-more", "Weird Name!", "agent-x"):
        n = ds.child_name(req)
        assert n.startswith("agent-") and len(n) <= 19
        ds.reserve(n)
    assert ds.child_name("issue1-diagnosis-and-more") != "agent-issue1-diagno"
