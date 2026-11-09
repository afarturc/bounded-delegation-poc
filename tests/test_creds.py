"""F2 tests: delegation credentials, chain verification, holder binding."""
import copy
import json
import time

import pytest

from creds import jws
from creds.authority import Authority, AuthorityError, contained, uncovered
from creds.didkey import KeyPair, public_key_from_did, did_from_public_key
from creds.presentation import PresentationError, Verifier, present
from creds.vc import ChainError, issue, verify_chain

H = "host.openshell.internal"
USER_AUTH = Authority.from_dict({
    "fs": {"/workspace": "rw", "/usr": "ro"},
    "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/**"},
             {"host": H, "port": 8800, "method": "POST", "path": "/repos/acme/app/issues"}],
    "mcp": [{"server": "tracker", "tool": "*"}],
})
B_AUTH = Authority.from_dict({
    "fs": {"/workspace/subtask": "rw", "/usr": "ro"},
    "http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/issues/**"}],
    "mcp": [{"server": "tracker", "tool": "search_issues"}],
})


@pytest.fixture
def world():
    user, a, b = KeyPair.generate(), KeyPair.generate(), KeyPair.generate()
    vc0 = issue(user, a.did, USER_AUTH, on_behalf_of=user.did, task="triage acme/app", ttl_s=600)
    vc1 = issue(a, b.did, B_AUTH, on_behalf_of=user.did, task="summarise module X", ttl_s=300, parent_token=vc0)
    return dict(user=user, a=a, b=b, vc0=vc0, vc1=vc1, roots={user.did})


def tamper(token: str, fn) -> str:
    """Edit a token's payload without re-signing."""
    h, p, s = token.split(".")
    payload = json.loads(jws.b64u_decode(p))
    fn(payload)
    return ".".join([h, jws.b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()), s])


# --- did:key -----------------------------------------------------------------

def test_didkey_roundtrip():
    k = KeyPair.generate()
    assert k.did.startswith("did:key:z6Mk")  # Ed25519 did:keys start with z6Mk
    assert did_from_public_key(public_key_from_did(k.did)) == k.did


# --- valid chains --------------------------------------------------------------

def test_valid_two_hop_chain(world):
    c = verify_chain([world["vc0"], world["vc1"]], world["roots"])
    assert c.root == world["user"].did and c.holder == world["b"].did
    assert c.authority == B_AUTH


def test_root_only_chain(world):
    assert verify_chain([world["vc0"]], world["roots"]).holder == world["a"].did


# --- attacks on the chain ----------------------------------------------------------

def test_tampered_authority_breaks_signature(world):
    widened = tamper(world["vc1"], lambda p: p["vc"]["credentialSubject"]["authority"]["fs"].update({"/etc": "rw"}))
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], widened], world["roots"])
    assert e.value.code == "bad_signature" and e.value.hop == 1


def test_amplification_rejected(world):
    wider = Authority.from_dict({**B_AUTH.to_dict(), "http": [
        {"host": H, "port": 8800, "method": "POST", "path": "/repos/acme/app/pulls"}]})
    vc1 = issue(world["a"], world["b"].did, wider, on_behalf_of=world["user"].did, task="x",
                ttl_s=300, parent_token=world["vc0"])
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], vc1], world["roots"])
    assert e.value.code == "amplification" and "POST" in str(e.value)


def test_issuer_not_previous_subject(world):
    mallory = KeyPair.generate()
    vc1 = issue(mallory, world["b"].did, B_AUTH, on_behalf_of=world["user"].did, task="x",
                ttl_s=300, parent_token=world["vc0"])
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], vc1], world["roots"])
    assert e.value.code == "issuer_mismatch"


def test_splice_onto_other_chain(world):
    # A holds two root credentials; B's credential was issued under the first.
    other_root = issue(world["user"], world["a"].did, USER_AUTH, on_behalf_of=world["user"].did,
                       task="another task", ttl_s=600)
    with pytest.raises(ChainError) as e:
        verify_chain([other_root, world["vc1"]], world["roots"])
    assert e.value.code == "bad_parent"


def test_untrusted_root(world):
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], world["vc1"]], {KeyPair.generate().did})
    assert e.value.code == "untrusted_root"


def test_principal_changed(world):
    vc1 = issue(world["a"], world["b"].did, B_AUTH, on_behalf_of=KeyPair.generate().did, task="x",
                ttl_s=300, parent_token=world["vc0"])
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], vc1], world["roots"])
    assert e.value.code == "principal_mismatch"


def test_expired(world):
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], world["vc1"]], world["roots"], now=time.time() + 400)
    assert e.value.code == "expired" and e.value.hop == 1


def test_child_outlives_parent(world):
    vc1 = issue(world["a"], world["b"].did, B_AUTH, on_behalf_of=world["user"].did, task="x",
                ttl_s=3600, parent_token=world["vc0"])
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], vc1], world["roots"])
    assert e.value.code == "exp_extends_parent"


def test_revoked(world):
    jti = jws.decode_unverified(world["vc0"])[1]["jti"]
    with pytest.raises(ChainError) as e:
        verify_chain([world["vc0"], world["vc1"]], world["roots"], revoked={jti})
    assert e.value.code == "revoked" and e.value.hop == 0


def test_depth_limit(world):
    keys = [world["b"]] + [KeyPair.generate() for _ in range(4)]
    chain = [world["vc0"], world["vc1"]]
    for parent, child in zip(keys, keys[1:]):
        chain.append(issue(parent, child.did, B_AUTH, on_behalf_of=world["user"].did, task="x",
                           ttl_s=200, parent_token=chain[-1]))
    with pytest.raises(ChainError) as e:
        verify_chain(chain, world["roots"], max_depth=4)
    assert e.value.code == "too_deep"


def test_alg_none_rejected(world):
    h, p, _ = world["vc0"].split(".")
    header = json.loads(jws.b64u_decode(h)); header["alg"] = "none"
    forged = f"{jws.b64u(json.dumps(header).encode())}.{p}."
    with pytest.raises(ChainError) as e:
        verify_chain([forged], world["roots"])
    assert e.value.code == "bad_signature"


# --- holder binding / replay ---------------------------------------------------------

def test_presentation_ok_and_replay(world):
    v = Verifier("did:web:ds.local", world["roots"])
    chain = [world["vc0"], world["vc1"]]
    n = v.nonce()
    vp = present(world["b"], chain, "did:web:ds.local", n)
    assert v.verify(chain, vp).holder == world["b"].did
    with pytest.raises(PresentationError) as e:
        v.verify(chain, vp)
    assert e.value.code == "replay"


def test_presentation_by_non_holder(world):
    # A (the delegator) holds the chain but is not its subject.
    v = Verifier("did:web:ds.local", world["roots"])
    chain = [world["vc0"], world["vc1"]]
    vp = present(world["a"], chain, "did:web:ds.local", v.nonce())
    with pytest.raises(PresentationError) as e:
        v.verify(chain, vp)
    assert e.value.code == "not_holder"


def test_presentation_wrong_audience(world):
    v = Verifier("did:web:ds.local", world["roots"])
    chain = [world["vc0"], world["vc1"]]
    vp = present(world["b"], chain, "did:web:mcp.local", v.nonce())
    with pytest.raises(PresentationError) as e:
        v.verify(chain, vp)
    assert e.value.code == "wrong_audience"


# --- authority containment -------------------------------------------------------------

@pytest.mark.parametrize("child,parent,ok", [
    ("/repos/acme/app/issues/**", "/repos/acme/app/**", True),
    ("/repos/acme/app/issues/1", "/repos/acme/app/**", True),
    ("/repos/acme/app", "/repos/acme/app/**", False),       # '/**' needs one more segment
    ("/repos/*/app/**", "/repos/acme/app/**", False),      # child wildcard is wider
    ("/repos/acme/app/**", "/repos/*/app/**", True),
    ("/repos/acme/app/issues", "/repos/acme/app/issues", True),
    ("/repos/acme/app/issues/**", "/repos/acme/app/issues", False),
])
def test_rest_glob_containment(child, parent, ok):
    c = Authority.from_dict({"http": [{"host": H, "port": 1, "method": "GET", "path": child}]})
    p = Authority.from_dict({"http": [{"host": H, "port": 1, "method": "GET", "path": parent}]})
    assert contained(c, p) is ok


def test_fs_containment():
    parent = Authority.from_dict({"fs": {"/workspace": "rw", "/usr": "ro"}})
    assert contained(Authority.from_dict({"fs": {"/workspace/subtask": "rw"}}), parent)
    assert contained(Authority.from_dict({"fs": {"/workspace": "ro"}}), parent)
    assert not contained(Authority.from_dict({"fs": {"/workspace2": "ro"}}), parent)
    assert not contained(Authority.from_dict({"fs": {"/usr/lib": "rw"}}), parent)


@pytest.mark.parametrize("path", ["/workspace/../etc", "workspace", "/workspace/", "/a//b"])
def test_fs_paths_must_be_normalised(path):
    with pytest.raises(AuthorityError):
        Authority.from_dict({"fs": {path: "ro"}})


def test_method_and_mcp_containment():
    p = Authority.from_dict({"http": [{"host": H, "port": 1, "method": "GET", "path": "/x/**"}],
                             "mcp": [{"server": "tracker", "tool": "search_issues"}]})
    c = Authority.from_dict({"http": [{"host": H, "port": 1, "method": "POST", "path": "/x/y"}],
                             "mcp": [{"server": "tracker", "tool": "*"}]})
    assert uncovered(c, p) == [f"http POST {H}:1/x/y", "mcp tracker/*"]
