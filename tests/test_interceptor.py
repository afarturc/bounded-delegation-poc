"""Interceptor decisions against a CreateSandbox payload captured from OpenShell 0.1.7."""
import copy
import json
from pathlib import Path

import yaml

from ds.interceptor import Interceptor, Registry

FIX = Path(__file__).parent / "fixtures"
OP = json.loads((FIX / "create_sandbox_agent_a.json").read_text())["op"]
POLICY = yaml.safe_load((FIX / "agent-a.policy.yaml").read_text())


def make(tmp_path):
    reg = Registry(tmp_path / "reg")
    return reg, Interceptor(reg, "enforce", tmp_path / "log.jsonl")


def test_create_matches_proved_policy(tmp_path):
    reg, i = make(tmp_path)
    reg.approve("agent-a", POLICY, ["tok-agent-a"])
    assert i.decide("CreateSandbox", OP) == (True, "matches the proved policy")


def test_create_without_approval_denied(tmp_path):
    _, i = make(tmp_path)
    assert not i.decide("CreateSandbox", OP)[0]


def test_approval_is_single_use(tmp_path):
    reg, i = make(tmp_path)
    reg.approve("agent-a", POLICY, ["tok-agent-a"])
    assert i.decide("CreateSandbox", OP)[0]
    assert not i.decide("CreateSandbox", OP)[0]


def test_widened_policy_denied(tmp_path):
    reg, i = make(tmp_path)
    reg.approve("agent-a", POLICY, ["tok-agent-a"])
    op = copy.deepcopy(OP)
    ep = op["spec"]["policy"]["networkPolicies"]["r1_host_openshell_internal_8800"]["endpoints"][0]
    ep["rules"].append({"allow": {"method": "DELETE", "path": "/repos/acme/app"}})
    assert i.decide("CreateSandbox", op) == (False, "policy differs from the proved policy")


def test_extra_provider_denied(tmp_path):
    reg, i = make(tmp_path)
    reg.approve("agent-a", POLICY, ["tok-agent-a"])
    op = copy.deepcopy(OP)
    op["spec"]["providers"].append("github")
    assert not i.decide("CreateSandbox", op)[0]


def test_writes_after_creation_denied(tmp_path):
    reg, i = make(tmp_path)
    reg.approve("agent-a", POLICY, ["tok-agent-a"])
    for m in ("UpdateConfig", "AttachSandboxProvider", "ApproveAllDraftChunks"):
        assert not i.decide(m, {"name": "agent-a"})[0]


def test_outside_scope_untouched(tmp_path):
    _, i = make(tmp_path)
    assert i.decide("CreateSandbox", {"name": "my-dev-box", "spec": {}})[0]


def test_global_change_denied(tmp_path):
    _, i = make(tmp_path)
    assert not i.decide("UpdateConfig", {"global": True, "policy": {}})[0]
