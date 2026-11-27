"""v2: translation of a proved OpenShell policy into sbx controls (derive/sbx.py)."""
from creds.authority import Authority
from derive.openshell import derive_policy
from derive.sbx import Mount, NetRule, effective_rules, global_allows, sbx_path, translate
from ds.service_v2 import PLATFORM_V2

H = "host.docker.internal"


def spec_for(auth: dict):
    return translate(derive_policy(Authority.from_dict(auth), PLATFORM_V2))


def test_one_or_more_glob():
    assert sbx_path("/repos/acme/app/**") == "/repos/acme/app/*/**"
    assert sbx_path("/repos/acme/app/issues/*") == "/repos/acme/app/issues/*"
    assert sbx_path("/whoami") == "/whoami"


def test_rules_from_proved_policy_with_host_alias_and_platform():
    s = spec_for({"http": [{"host": H, "port": 8800, "method": "GET", "path": "/repos/acme/app/**"}]})
    assert NetRule("localhost:8800", "GET", "/repos/acme/app/*/**") in s.rules
    assert NetRule("localhost:8700", "POST", "/delegations") in s.rules  # DS platform endpoint
    assert not any(r.host.endswith(":8900") for r in s.rules)  # MCP goes through the Docker MCP Gateway
    assert s.unmapped == []


def test_workspace_mounts_parent_first_and_guest_paths_ignored():
    s = spec_for({"fs": {"/workspace/subtask": "rw", "/workspace": "ro"}})
    assert s.mounts == [Mount("", "/workspace", "ro"), Mount("subtask", "/workspace/subtask", "rw")]
    assert s.unmapped == []  # /usr, /tmp, ... are guest-internal


def test_host_paths_outside_workspace_are_refused():
    s = spec_for({"fs": {"/home/user/.ssh": "ro"}})
    assert s.unmapped == ["filesystem /home/user/.ssh (ro)"]


def test_effective_rules_and_global_allows():
    pol = {"rules": [
        {"scope": "sandbox:a", "resource_type": "http", "decision": "allow", "status": "active",
         "methods": ["GET"], "http_targets": [{"host": "localhost:8800", "path": "/x/*/**"}]},
        {"scope": "sandbox:b", "resource_type": "http", "decision": "allow", "status": "active",
         "methods": ["POST"], "http_targets": [{"host": "localhost:8800", "path": "/y"}]},
        {"scope": "global", "resource_type": "network", "decision": "deny", "status": "active", "resources": ["**"]},
    ]}
    assert effective_rules(pol, "a") == [NetRule("localhost:8800", "GET", "/x/*/**")]
    assert global_allows(pol) == []
    pol["rules"].append({"scope": "global", "resource_type": "network", "decision": "allow", "status": "active",
                         "name": "g", "resources": ["github.com"]})
    assert global_allows(pol) == ["g: ['github.com']"]
