# Experiment 01: per-hop containment with the OpenShell Policy Prover

**Date:** 2026-11-09 · **Prover:** `openshell-prover 0.1.7` (standalone static binary from the
v0.1.7 release, SHA-256 checked; no gateway, no sandbox, nothing applied).

## Question

The supervisor's suggested pipeline (emails of 2026-10-06 and 2026-10-30) checks
`Authority(B) ⊆ Authority(A)` with the OpenShell Policy Prover. For a delegation
User → Agent A → Subagent B, what does the prover establish, and where does it stop?

This is a feasibility experiment for the meeting, not a PoC. There are no credentials,
no identities and no running agents: only policy files and the prover.

## Setup

Scenario: the user authorizes a task on repository `acme/app`, namely reading it through the GitHub
REST API and opening issues, with write access to `/workspace` and `/tmp`.

| File | Role |
|---|---|
| `policies/user-boundary.yaml` | P_U, what the user authorized (boundary for A) |
| `policies/agent-a.yaml` | P_A, Agent A's effective policy (equal to P_U) |
| `policies/agent-a-escalated.yaml` | A', Agent A after an expansion the user never authorized (adds `POST /pulls`) |
| `policies/b*.yaml` | candidate policies for Subagent B, one per case |

Run: `python3 run.py` writes `results.md` and `results.json`.

## Results

The full table is in [`results.md`](results.md). In short:

| Case | What happens | Result |
|---|---|---|
| E0, E1 | A within U; B drops a path and a method | `within_boundary` |
| E2 | B adds a REST method and path A does not hold | `exceeds_boundary`, counterexample `POST /repos/acme/app/pulls` |
| E3 | B reaches `github.com:443` at L4 through `git-remote-https` | `exceeds_boundary`, L4 counterexample |
| E3b | B reaches A's REST host with no request rules | `exceeds_boundary`, L4 counterexample |
| E4 | B narrows write from `/workspace` to `/workspace/subtask` | **`unsupported`** |
| E4b | B narrows a REST path to `/repos/acme/app/issues/**` | `within_boundary` |
| E5a | B checked only against an escalated A' | `within_boundary` |
| E5b, E5c | A' or B checked against U | `exceeds_boundary` |
| E6 | B gets an MCP tool rule | `unsupported`, only L4 and REST are modelled |

The "Expected" column in `results.md` records what bounded delegation needs. For E4 the
prover documentation already predicts `unsupported`. The case is kept to show the
mismatch.

## Findings

1. **Per-hop containment works for network and REST.** Widening (E2) and an L4 route
   around L7 rules (E3, E3b; the `git-remote-https` case in Watson 2026) are caught with a
   concrete counterexample. Narrowing a REST path is proved (E4b).
2. **The most common form of attenuation on the filesystem cannot be proved.** A
   subdirectory of the parent's path returns `unsupported` (E4), because a symlink in the
   image could point outside it. The docs require "matching paths in candidate and
   boundary". So the prover can verify *removing* a path but not *narrowing* one, and
   attenuation by narrowing a path is exactly what delegation to a subagent usually does.
3. **Containment is relative to whatever boundary is supplied.** E5a passes because B
   is checked only against an escalated parent. The escalation shows up only when each hop
   is also checked against the hop above it (E5b) or against the root (E5c). The prover
   checks one pair at a time and keeps no record of the chain. Something outside it must
   choose the boundary, run every hop and record that it did.
4. **The MCP layer is outside the prover's model** (E6). The Cedar policies at the
   Docker MCP Gateway and the OpenShell policy would be two separate descriptions of B's
   authority, and nothing checks that they agree.
5. **The policy has no principal.** The schema names binaries, hosts, paths and
   process identity, but not the user on whose behalf the policy is held, so the result
   says nothing about on-behalf-of (G16).
6. **Who runs the check matters.** The prover docs describe the boundary check as
   "primarily intended for agents", e.g. "a parent agent can check that a policy it writes
   for a subagent stays within the parent's own maximum allowed policy". If the parent
   agent runs it, the check sits on the untrusted side. That conflicts with the
   supervisor's requirement that validation stay outside the agent's control.

## Limits of this experiment

- Policies only. Nothing is enforced and no sandbox runs. A passing check "does not attest
  that a running sandbox installed its restrictions" (prover CLI README).
- One scenario with hand-written policies. The fidelity of the prover's model to runtime
  enforcement is not tested (G6).
- Docker Sandboxes is not tested: `sbx` does not support Debian, and Cedar MCP policies
  need an organisation AI Governance plan (see `../../docs/architecture.html`).
