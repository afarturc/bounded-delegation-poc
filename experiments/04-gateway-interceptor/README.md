# Experiment 04: only the DS can create or widen a PoC sandbox

**Question.** Verify-then-run (F4) checks the effective policy after creation, and nothing
stops the sandbox's authority from changing afterwards. Can an actor with gateway access, but
not the DS, create a PoC sandbox or widen a live one?

**Attacker model.** A host-side actor with the OpenShell CLI and a valid gateway client
certificate: an operator mistake, a compromised tool, or someone approving a policy-advisor
proposal. The actor has no access to the DS registry (`~/.local/state/poc/registry`, mode 700).

**Mechanism.** A gateway interceptor (`src/ds/interceptor.py`, phase `validate`, `fail_closed`,
bound to CreateSandbox, UpdateConfig, AttachSandboxProvider and the three draft-approval RPCs).
The DS writes a single-use approval (policy fingerprint plus providers) right before it asks for
a sandbox. Scope: names prefixed `agent-`, or any name the DS has managed.

Registered for the session only (`deploy/interceptor-session.sh up enforce` / `down`).

## Results (OpenShell 0.1.7, enforce mode)

| # | Attempt | Expected | Result | Interceptor reason |
|---|---|---|---|---|
| I0 | DS-approved create, proved policy (control) | allow | allow | matches the proved policy |
| I1 | create `agent-rogue` with no delegation | deny | deny | no verified delegation |
| I2 | approved name, wider policy | deny | deny | policy differs from the proved policy |
| I3 | approved name and policy plus an extra provider | deny | deny | providers differ from approved |
| I4 | `policy set` on the live sandbox | deny | deny | authority fixed by its delegation |
| I5 | `policy update --add-endpoint` | deny | deny | authority fixed by its delegation |
| I6 | `sandbox provider attach` | deny | deny | authority fixed by its delegation |
| I7 | `policy set --global` (gateway-wide override) | deny | deny | gateway-global change denied |
| I8 | re-create a deleted sandbox with a used approval | deny | deny | no verified delegation (single use) |
| I9 | sandbox outside the PoC scope (control) | allow | allow | outside PoC scope |

After all attempts, the live sandbox's effective policy was still identical to the proved one.
The full legit scenario (`scenarios/run.py scenarios/legit.json --interceptor`) also passes in
enforce mode: the three delegated sandboxes are admitted, and the DS rejects both amplification
attempts before any creation. Raw data: `results/results.json`.

## Findings

1. **The gateway cannot tell the DS from any other client.** Every request in these runs carried
   the same principal (`kind=user, provider=mtls, subject=openshell-client`). The DS and an
   attacker's CLI share the local client certificate. Authorisation therefore comes from the
   out-of-band registry, not from the caller's identity. With per-client identities (OIDC,
   or a dedicated mTLS certificate for the DS), the rule could instead be "only the DS principal
   may create `agent-*`".
2. **The global policy is a bypass unless it is bound.** `policy set --global` is UpdateConfig
   with `{global: true}` and no sandbox. It applies to every sandbox, so an interceptor that only
   checks named sandboxes would let it through. Ours denies any bound write with no sandbox.
3. **Payload encoding (0.1.7).** The proposed operation is protobuf JSON. Ports arrive as floats
   (`8700.0`) and enforcement as the enum name (`NETWORK_ENFORCEMENT_MODE_ENFORCE`). UpdateConfig
   and AttachSandboxProvider name the sandbox in `sandbox`, and CreateSandbox in `name`. This
   was found in observe mode and is covered by `tests/test_interceptor.py`, using a captured payload.
4. **Operational cost.** With `fail_closed`, the gateway refuses to start while the interceptor is
   down, which is why it is registered per session.
5. **Not exercised end to end.** Draft-chunk approvals (the policy advisor) require a pending
   proposal from a sandbox. The rule is the same as for I4 and is covered by a unit test only.
