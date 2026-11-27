# Bounded delegation PoC for ephemeral AI agents

Proof of concept for the MSc thesis *Authentication and Bounded Delegation of Authority for Ephemeral AI Agents* (M:SI, FCUP).

**Overview pages:** https://afarturc.github.io/bounded-delegation-poc/ (architectures and test results).

Pipeline: verifiable delegation → derived policy → formal containment check (OpenShell Policy Prover: candidate ⊆ delegation boundary) → runtime enforcement.

A user delegates to Agent A, which delegates narrower authority to subagents (User → A → B → C). Every hop is checked before it is issued, and every action is checked when it is used. The use case, triage of a fictional repository, is simulated locally with mock services that log every request they receive.

## Architectures

| | Isolation | Network enforcement | Tool calls | Runner | Docs |
|---|---|---|---|---|---|
| **A: OpenShell** | One OpenShell sandbox per agent: a microVM with the `vm` driver, or a container with `docker` | OpenShell supervisor applies the proved policy | Cedar gateway | `scenarios/run.py` | `docs/implementation-plan.md`, `experiments/07-openshell-microvm` |
| **B: Docker Sandboxes + OpenShell in series** | One Docker Sandbox (microVM) per agent | sbx proxy allows only the agent's relay, and the relay runs under OpenShell enforcement | Docker MCP Gateway → Cedar gateway | `scenarios/run_b.py` | `experiments/08-architecture-b` |
| *control: B without OpenShell (v2)* | Docker Sandbox | sbx proxy with rules translated from the proved policy | Docker MCP Gateway → Cedar gateway | `scenarios/run_v2.py` | `docs/v2-docker-sandboxes.md` |

All of them share the credentials (`src/creds`: VC-JWT, `did:key`), the delegation service (`src/ds/service.py`), the Prover and Cedar checks at issuance (`src/ds/checker.py`, `src/derive/`), the gateway interceptor (`src/ds/interceptor.py`) and the Cedar MCP gateway (`src/mcp_gateway`).

## Run

Requires Debian or Ubuntu with Docker, OpenShell 0.1.7 (gateway as a user service) and, for B, Docker Sandboxes (`sbx`) with a `deny-all` global policy. Set up a Python 3.11+ virtualenv with `pip install -e .[dev]`. Claude agents read the API key from `~/.config/poc/anthropic.env` (`ANTHROPIC_API_KEY=...`).

```bash
.venv/bin/python scenarios/watch.py                                    # live view, in another terminal

# Architecture A (scripted agents are free; --agents claude uses the API)
.venv/bin/python scenarios/run.py scenarios/legit.json
.venv/bin/python scenarios/run.py scenarios/claude.json --agents claude
deploy/interceptor-session.sh up enforce     # admission control; add --interceptor to run.py
deploy/interceptor-session.sh down
# microVM driver for A: see experiments/07-openshell-microvm/README.md

# Architecture B (build poc-agent:v4 and load it into sbx first)
.venv/bin/python scenarios/run_b.py scenarios/legit.json
.venv/bin/python scenarios/run_b.py experiments/08-architecture-b/attacks-b.json

.venv/bin/python -m pytest
```

## Experiments

- `01-prover-containment/`: per-hop containment with the OpenShell Policy Prover.
- `02-runtime-fidelity/`: Prover verdict vs OpenShell runtime enforcement.
- `03-containment-agreement/`: own containment check vs Prover vs Cedar.
- `04-gateway-interceptor/`: preventing sandbox creation or widening without a delegation.
- `05-attacks/`: attacks A1–A12 and per-layer cost (A, container driver).
- `06-v2-docker-sandboxes/`: the control, B without OpenShell enforcement.
- `07-openshell-microvm/`: A on OpenShell's microVM driver.
- `08-architecture-b/`: B, with the attack battery and runtime widening.

`docs/` holds design notes, the overview pages (`architecture.html` for A, `architecture-b.html`, `test-results.html`) and earlier detailed pages. `tools/` (git-ignored) holds downloaded third-party binaries. `vendor/openshell-proto-0.1.7` holds NVIDIA OpenShell protobuf definitions (Apache-2.0).

This is research code and a working hypothesis, not a hardened implementation. Licensed under Apache-2.0 (see `LICENSE`).
