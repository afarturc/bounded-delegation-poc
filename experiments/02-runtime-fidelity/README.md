# Experiment 02: prover verdict vs runtime enforcement (phase F1)

**Date:** 2026-11-09 · OpenShell 0.1.7 (Docker driver), `openshell-prover 0.1.7`, image `poc-agent:f1`.

## Question

When the prover says a policy is (or is not) within a boundary, does a real OpenShell
sandbox enforce what the prover modelled? This tests the last step of the pipeline,
"Runtime Enforcement", and the fidelity assumption behind G6.

## Method

For each case `run.py` does five things:
1. Runs the prover on the policy as written.
2. Creates a sandbox with that policy.
3. Runs probes inside it: HTTP requests from `curl` and `python3`, file writes.
4. Reads the **effective** policy (`openshell policy get --full`) and runs the prover on that too.
5. Takes the mock resource server's request log as ground truth for what got through.

The "Expected" column records what I expected before running. `≠` marks a surprise.

Full output: [`results.md`](results.md), raw data in `results.json` and `out/`.

## Results

| Case | Prover (written policy) | Runtime | Agree? |
|---|---|---|---|
| R1 Agent A itself | within | allows exactly the policy (REST 403 on `POST /pulls`; python denied; `/usr` not writable) | yes |
| R2 B narrowed to `GET /issues/**` | within | narrowing enforced | yes |
| R3 REST rule for curl + L4 rule for python on the same host:port | **unsupported** | **python `POST /pulls` reaches the resource** | prover does not claim containment; the bypass is real |
| R4 B narrowed to `/workspace/subtask` | **unsupported** | narrowing enforced (`/workspace/x` denied) | runtime stronger than what can be proved |
| R5 neither boundary nor B grants `/tmp` | **within** | **B can write `/tmp`** | **no**: the effective policy is wider than the one proved |
| R6 rule lists only the python interpreter | exceeds | python allowed, and **curl started by python is allowed too** | yes (the prover models `ancestor_binary`) |

The prover on the **effective** policy returns `unsupported` in every case except R6, because
the runtime adds `/var/log` (read-only), which the boundary does not list.

## Findings

1. **The policy that is proved is not the policy that runs (R5).** When a policy has a network rule, OpenShell
   adds baseline paths at startup, including `/tmp` read-write and `/var/log` read-only
   (documented in "Default Policy and Baseline Paths"). A subagent therefore gets write access
   to `/tmp` that neither the delegation nor the parent granted, even though the prover returned
   `within_boundary`. This is a concrete instance of G6: bounds hold "for the model", not for
   the system.
2. **The L4 bypass is real at runtime (R3).** An L4 rule for one binary on the same host and port as a REST rule for
   another lets that binary send any request, here `POST /pulls`. This is the `git-remote-https`
   pattern from Watson (2026). The prover answers `unsupported`, not `within`. It is safe only if
   the pipeline treats `unsupported` as a failure, which the docs require ("Only
   `within_boundary` means that the check passed").
3. **Enforcement can attenuate what the prover cannot prove (R4).** The runtime enforces
   `/workspace/subtask`. The limit is in the prover's model, not in enforcement. The delegation
   service needs either its own containment check for paths or an authority language that avoids
   nested paths.
4. **Binary identity does not separate tools inside one sandbox (R6).** A rule for the
   interpreter covers every process it starts. For an agent runtime written in Python or Node,
   every tool it launches inherits its network access. Separation has to come from one sandbox
   per agent, as in the pipeline design, not from binary rules within a sandbox.
5. **Denials look different depending on the layer.** A REST rule denial returns a 403
   `policy_denied` response from the supervisor. A binary that is not listed gets `EPERM` on
   `connect`. A destination with no rule fails to connect (curl exit 7). An agent sees which
   layer stopped it.

## Consequences for the pipeline (derivation rules for F3)

- List every baseline path explicitly in both the boundary and the derived policies.
  OpenShell "never changes the access of a path you list", so `/tmp` can stay read-only or be left
  out of read-write on purpose, and the effective policy equals the proved one.
- Run the prover on the **effective** policy read back from the gateway after creation, not
  only on the policy as written. If they differ, delete the sandbox.
- Treat `unsupported` and `inconclusive` as rejections.
- Never derive mixed L4 and REST rules for the same host and port.
- One agent per sandbox. Never derive network rules on the agent's interpreter beyond what
  the agent itself may do.

## Limits

- One image, one mock resource server on the host, plain HTTP. TLS interception and real
  third-party APIs are not exercised.
- Filesystem probes are writes only. Reads of paths outside the policy are not probed.
- Probe correlation uses an `X-Agent` header. An earlier run mis-scored R6 because the probe id
  had a non-ASCII character. The current ids are ASCII.
