"""OpenShell gateway interceptor run by the Delegation Service (trusted side).

The gateway calls Evaluate (phase `validate`, fail-closed) on every
interceptable write we bind. Invariant enforced:

  every PoC sandbox exists only with the exact policy and providers the DS
  proved for a verified delegation, and its authority cannot change after
  creation.

Rules (for sandboxes whose name the DS manages, or any sandbox in strict scope):
  CreateSandbox          allow only if the DS registered this name with this
                         policy fingerprint and provider list
  UpdateConfig           deny for managed sandboxes (no policy change after
                         creation; more authority needs a new delegation)
  AttachSandboxProvider  deny for managed sandboxes
  *DraftChunk approvals  deny for managed sandboxes (policy advisor)

Modes: observe (allow everything, log payloads) | enforce.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from concurrent import futures
from pathlib import Path

import grpc
from google.protobuf import json_format

sys.path.insert(0, str(Path(__file__).parent / "gen"))
import gateway_interceptor_pb2 as gi  # noqa: E402
import gateway_interceptor_pb2_grpc as gi_grpc  # noqa: E402
from openshell._proto import extension_pb2  # noqa: E402

NAME = "poc-delegation"
CREATE, UPDATE, ATTACH = "CreateSandbox", "UpdateConfig", "AttachSandboxProvider"
DRAFTS = ("ApproveDraftChunk", "ApproveAllDraftChunks", "EditDraftChunk")
BOUND = (CREATE, UPDATE, ATTACH, *DRAFTS)


def policy_fingerprint_from_proto(pol: dict) -> dict:
    """Map protobuf-JSON SandboxPolicy to the fields we compare (see fingerprint_yaml)."""
    fs = pol.get("filesystem", {}) or {}
    net = {}
    for rule in (pol.get("networkPolicies") or {}).values():
        bins = sorted(b.get("path", "") for b in rule.get("binaries", []))
        for ep in rule.get("endpoints", []) or []:
            rules = sorted((r.get("allow", {}).get("method", ""), r.get("allow", {}).get("path", ""))
                           for r in ep.get("rules", []) or [])
            # Observed in 0.1.7 payloads: numbers as floats (8700.0), enforcement as the
            # enum name (NETWORK_ENFORCEMENT_MODE_ENFORCE).
            key = f"{ep.get('host')}:{int(ep.get('port', 0))}"
            enf = ep.get("enforcement", "").removeprefix("NETWORK_ENFORCEMENT_MODE_").lower()
            net[key] = {"protocol": ep.get("protocol", ""), "enforcement": enf,
                        "rules": [list(r) for r in rules], "binaries": bins,
                        "binding": (ep.get("credentialBinding") or {}).get("provider", "")}
    proc = pol.get("process") or {}
    return {"ro": sorted(fs.get("readOnly", []) or []), "rw": sorted(fs.get("readWrite", []) or []),
            "landlock": (pol.get("landlock") or {}).get("compatibility", ""), "network": net,
            "process": {"user": str(proc.get("runAsUser", "")), "group": str(proc.get("runAsGroup", ""))}}


def fingerprint_yaml(policy: dict) -> dict:
    fs = policy.get("filesystem_policy", {})
    net = {}
    for rule in (policy.get("network_policies") or {}).values():
        bins = sorted(b["path"] for b in rule.get("binaries", []))
        for ep in rule.get("endpoints", []):
            rules = sorted((r["allow"]["method"], r["allow"]["path"]) for r in ep.get("rules", []))
            net[f"{ep['host']}:{ep['port']}"] = {
                "protocol": ep.get("protocol", ""), "enforcement": ep.get("enforcement", ""),
                "rules": [list(r) for r in rules], "binaries": bins,
                "binding": (ep.get("credential_binding") or {}).get("provider", "")}
    proc = policy.get("process") or {}
    return {"ro": sorted(fs.get("read_only", [])), "rw": sorted(fs.get("read_write", [])),
            "landlock": (policy.get("landlock") or {}).get("compatibility", ""), "network": net,
            "process": {"user": str(proc.get("run_as_user", "")), "group": str(proc.get("run_as_group", ""))}}


class Registry:
    """Approved launches, shared with the DS through a local directory.

    The DS writes approvals/<name>.json before it asks the gateway to create a
    sandbox; the interceptor consumes it on CreateSandbox (one approval, one
    creation) and leaves managed/<name> so later writes to that sandbox are
    governed. Only this user can write the directory; sandboxes cannot see it.
    """

    def __init__(self, root: Path):
        self.root = root
        (root / "approvals").mkdir(parents=True, exist_ok=True)
        (root / "managed").mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)

    def approve(self, name: str, policy: dict, providers: list[str]) -> None:
        tmp = self.root / "approvals" / f".{name}.tmp"
        tmp.write_text(json.dumps({"fp": fingerprint_yaml(policy), "providers": sorted(providers)}))
        tmp.replace(self.root / "approvals" / f"{name}.json")
        (self.root / "managed" / name).touch()

    def consume(self, name: str) -> dict | None:
        f = self.root / "approvals" / f"{name}.json"
        try:
            data = json.loads(f.read_text())
        except FileNotFoundError:
            return None
        f.unlink(missing_ok=True)
        return data

    @property
    def managed(self) -> set[str]:
        return {p.name for p in (self.root / "managed").iterdir()}


class Interceptor(gi_grpc.GatewayInterceptorServicer):
    def __init__(self, registry: Registry, mode: str, log: Path, scope_prefix: str = "agent-"):
        self.registry, self.mode, self.logf, self.prefix = registry, mode, log, scope_prefix

    def _log(self, rec: dict) -> None:
        with self.logf.open("a") as f:
            f.write(json.dumps({"t": time.time(), **rec}) + "\n")

    def Describe(self, request, context):
        return gi.InterceptorManifest(
            name=NAME, failure_policy="fail_closed",
            bindings=[gi.InterceptorBinding(
                id=m, selector=gi.InterceptorSelector(rpc=f"openshell.v1.OpenShell/{m}"),
                phases=[gi.GATEWAY_INTERCEPTOR_PHASE_VALIDATE], failure_policy="fail_closed") for m in BOUND],
            extension=extension_pb2.PeerMetadata(
                protocol_version=extension_pb2.ProtocolVersion(major=1, minor=0),
                implementation_name="msc-poc/delegation-interceptor", implementation_version="0.1.0",
                supported_capabilities=["openshell.gateway-interceptor.contract"]))

    def SnapshotProviderProfiles(self, request, context):
        return gi.ProviderProfileSnapshot(revision="0")

    def Evaluate(self, request, context):
        method = request.method
        op = json_format.MessageToDict(request.validate.proposed_operation) if request.HasField("validate") else {}
        allowed, reason = self.decide(method, op)
        self._log({"method": method, "allowed": allowed, "reason": reason, "mode": self.mode,
                   "principal": dict(request.principal), "op": op})
        if self.mode == "observe":
            allowed, reason = True, f"observe: would {'allow' if allowed else 'deny'}: {reason}"
        return gi.InterceptorResult(allowed=allowed, reason=reason,
                                    status_code="" if allowed else "PERMISSION_DENIED",
                                    log_annotations={"poc.decision": "allow" if allowed else "deny"})

    def decide(self, method: str, op: dict) -> tuple[bool, str]:
        name = next((op[k] for k in ("name", "sandbox", "sandboxName", "sandboxId") if op.get(k)), "")
        in_scope = bool(name) and (name.startswith(self.prefix) or name in self.registry.managed)
        if method == CREATE:
            if not in_scope:
                return True, "outside PoC scope"
            exp = self.registry.consume(name)
            if not exp:
                return False, f"no verified delegation for sandbox {name}"
            spec = op.get("spec", {})
            got = policy_fingerprint_from_proto(spec.get("policy", {}))
            providers = sorted(spec.get("providers", []))
            if got != exp["fp"]:
                return False, "policy differs from the proved policy"
            if providers != exp["providers"]:
                return False, f"providers {providers} differ from approved {exp['providers']}"
            return True, "matches the proved policy"
        if not name:
            # Gateway-global policy or settings: it would apply to managed sandboxes too.
            return False, f"{method} without a sandbox (gateway-global) denied while delegations are enforced"
        if in_scope:
            return False, f"{method} denied: authority of {name} is fixed by its delegation"
        return True, "outside PoC scope"


def serve(registry: Registry, mode: str, socket_path: Path, log: Path) -> grpc.Server:
    if socket_path.exists():
        socket_path.unlink()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
    gi_grpc.add_GatewayInterceptorServicer_to_server(Interceptor(registry, mode, log), server)
    server.add_insecure_port(f"unix://{socket_path}")
    server.start()
    os.chmod(socket_path, 0o600)  # only this user (the gateway runs as the same user)
    return server


STATE = Path(os.environ.get("POC_STATE", Path.home() / ".local/state/poc"))


if __name__ == "__main__":
    mode = os.environ.get("POC_INTERCEPTOR_MODE", "enforce")
    srv = serve(Registry(STATE / "registry"), mode, STATE / "interceptor.sock", STATE / "interceptor.jsonl")
    srv.wait_for_termination()
