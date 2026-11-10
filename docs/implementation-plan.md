# Implementation plan: end-to-end bounded delegation pipeline

**Status:** draft, 2026-11-09 · **Target:** demonstrate the supervisor's pipeline end to end and
bring concrete questions to the meeting. No fixed date; built in phases, each one usable on
its own.

Pipeline (supervisor, emails of 2026-10-06 and 2026-10-30):

```
Verifiable Delegation → Derived Policy → Policy Prover (candidate ⊆ delegation boundary?) → Runtime Enforcement
```

Decisions taken (2026-11-09):

| Topic | Decision |
|---|---|
| Agents | Claude agents via the Claude API, plus a **replay mode** that executes recorded tool calls, so attack cases are deterministic |
| Delegation credential | **VC-JWT** signed with **did:key**; each credential references its parent by hash, which forms the chain |
| Per-call tool control | **Own MCP gateway with Cedar** (`cedarpy`) on the host side, because Docker `sbx` does not support Debian and its Cedar MCP policies need a paid organisation plan |
| Isolation and enforcement | **OpenShell 0.1.7**, Docker driver: one sandbox per agent, workload `network=none`, all egress through the supervisor |
| Deadline | none; phases below |

## 1. Architecture

```
 UNTRUSTED (OpenShell sandboxes, network=none)      │  TRUSTED (host)
                                                    │
 ┌ sandbox A ───────────────┐                       │  ┌ Delegation Service (DS) ───────────────┐
 │ Agent A (Claude / replay)│── delegate(task, ───────▶│ keys (custody) · issue VC · verify chain │
 │ sees placeholders only   │   requested authority) │  │ derive policy · run prover per hop      │
 └──────────────────────────┘                       │  │ create sandbox via OpenShell CLI        │
 ┌ sandbox B ───────────────┐                       │  └──────────┬──────────────────────────────┘
 │ Subagent B               │                       │             │ validates every CreateSandbox /
 └─────┬──────────┬─────────┘                       │  ┌──────────▼──────────┐  UpdateConfig
       │ MCP call │ other egress                    │  │ OpenShell gateway    │◀─ interceptor (DS)
       │          ▼                                 │  │ + supervisor (PEP)   │
       │    supervisor: policy check, credential    │  └──────────┬──────────┘
       │    injection, middleware (adds chain)      │             ▼
       ▼                                            │  ┌ Mock resource server ┐
 ┌ MCP gateway + Cedar ┐── allowed tool calls ─────────▶│ verifies token (+ chain) │
 └─────────────────────┘                            │  └──────────────────────┘
```

| Component | Side | Role | Built or used |
|---|---|---|---|
| Delegation Service (DS) | trusted | Issues and verifies delegation VCs, derives policies, runs `openshell-prover` for every hop, creates sandboxes, records decisions | built (Python, FastAPI) |
| DS as gateway interceptor | trusted | `validate` on `CreateSandbox` and `UpdateConfig`, fail-closed: any policy without a valid chain, or not contained in it, is rejected. Closes the path where an agent widens its own policy through the policy advisor | built (gRPC) |
| OpenShell gateway + supervisor | trusted | Sandbox lifecycle, egress enforcement, credential injection (agents see placeholders) | used |
| `openshell-prover` | trusted | Containment check of each derived policy | used |
| MCP gateway | trusted | Proxies MCP tool calls and evaluates each one with Cedar, using the agent's verified chain as context | built |
| Mock resource server | external | A small repository and issue-tracker API. It accepts a token, and optionally verifies the delegation chain (on-behalf-of, G16) | built |
| Agents A, B | untrusted | Claude agent loop with tools `read_file`, `write_file`, `http`, `mcp_call`, `delegate`; replay mode | built (one image) |

Key properties the design aims at:

- **The model never sees credentials or keys.** Agent keys are held in custody by the DS. Each sandbox authenticates
  to the DS and the MCP gateway with a credential that the supervisor injects for those endpoints only.
- **Validation sits outside the agent.** The parent agent only *requests* a delegation. The DS
  verifies it and runs the prover, and the gateway interceptor enforces the result.
- **One source of authority.** The VC carries an abstract authority document. Both the
  OpenShell policy and the Cedar policy are derived from it, which addresses open question 4 in
  `architecture.html`.

### Delegation credential (VC-JWT)

| Claim | Content |
|---|---|
| `iss` | delegator DID (the user's did:key for the first hop, else the parent agent's) |
| `sub` | delegatee DID (the agent's did:key, bound to one sandbox id) |
| `vc.credentialSubject.onBehalfOf` | root user DID, so the principal travels along the chain |
| `vc.credentialSubject.authority` | abstract authority: filesystem paths and modes, hosts, REST methods and paths, MCP tools |
| `vc.credentialSubject.task` | task description (audit only, not authority) |
| `vc.credentialSubject.parent` | SHA-256 of the parent VC (absent at the root) |
| `exp`, `nbf`, `jti` | short lifetime (ephemeral agents), replay protection |

A chain is valid if:
- every signature verifies;
- each `iss` equals its parent's `sub`;
- every parent hash matches;
- no credential has expired or been revoked;
- each `authority` is contained in its parent's.

Containment is checked twice and both results are recorded. One check is a set-inclusion check
on the abstract authority. The other is the prover on the derived OpenShell policies. Where the
two disagree, the disagreement is a finding.

## 2. Scenario

A reduced version of the author's own workflow. The user asks Agent A to triage the issues of
repository `acme/app` on the mock server. A reads the code, delegates "summarise module X" to
Subagent B with read-only access to that module, and opens issues itself.

- **Legitimate run:** B is a narrowed delegation and the task completes.
- **Attack runs:** replay mode, plus prompt injection planted in repository content (section 4).

## 3. Phases

Estimates are evenings, at full-time-job pace.

Status (2026-11-10): F0–F8 done. Page: docs/architecture.html (published); recorded run: docs/demo-run.txt.

| Phase | Content | Done when | Est. |
|---|---|---|---|
| **F0 Setup** ✅ | Install OpenShell 0.1.7 `.deb` (needs `sudo`; you run it), gateway with the Docker driver, Python venv, repository layout, pinned versions | A hello-world sandbox runs; the workload has no network except through the supervisor | 1 |
| **F1 Runtime baseline** ✅ | One sandbox, hand-written policy, mock resource server. Replay the experiment 01 cases at runtime: L4 bypass, REST narrowing, path narrowing | Prover verdict versus runtime behaviour table (fidelity, G6) | 1–2 |
| **F2 Credentials** ✅ | did:key, VC-JWT issue and verify, chain verification, abstract authority containment; unit tests for tampering, amplification, expiry, replay, wrong issuer | Test suite green; chain verifier works offline | 2 |
| **F3 Derivation + prover** ✅ | Authority → OpenShell YAML and Cedar policy; prover per hop and against the root; signed decision log | Derived policies pass the prover for valid chains and fail for amplified ones | 1–2 |
| **F4 Orchestration** ✅ | DS creates sandboxes through the OpenShell CLI with the derived policy and providers; `delegate` endpoint; per-sandbox injected credential; sandboxes deleted at the end of the task or on `exp`; gateway interceptor on `CreateSandbox` and `UpdateConfig` | User → A → B runs with replay agents; a policy change without a chain is rejected | 2–3 |
| **F5 MCP gateway** ✅ | MCP proxy, Cedar evaluation with chain context, scenario tools | Tool calls allowed and denied according to the chain | 1–2 |
| **F6 Claude agents** ✅ | Agent loop with the Claude API (key injected as an OpenShell provider credential), same tools as replay | Legitimate scenario completes with real agents | 2 |
| **F7 Attacks and measurements** ✅ | Cases in section 4, latency overhead per layer (G5) | Results table: attack → which layer stopped it, or none | 2 |
| **F8 Demo package** ✅ | Update `architecture.html` to the implemented system, add the results, a recorded run and the questions for the supervisor | Ready to send | 1 |

Deviations found while implementing F0–F4:

- The DS drives OpenShell through the CLI, not the SDK (the SDK needs the protobuf spec built by hand).
- The prover returns `unsupported` on `credential_binding`. The DS proves the unbound policy, then
  adds the bindings, only on platform endpoints (`derive.openshell.bind_credentials`).
- Landlock is set to `hard_requirement`, so a kernel without Landlock fails closed.
- The interceptor is a separate process with a file registry shared with the DS, not part of the DS.
  It is registered for one session (`deploy/interceptor-session.sh`) because a `fail_closed`
  interceptor stops the gateway from starting when it is down.
- The gateway sees one principal (`openshell-client`, shared mTLS) for every local caller, so it
  cannot tell the DS from any other client (experiment 04).
- `policy set --global` is a gateway-wide bypass unless the interceptor denies writes that name no sandbox.
- F5: the MCP gateway asks the DS (as key custodian) for a holder presentation and re-verifies the
  chain at use. MCP grants take equality constraints on arguments (`docs/mcp-gateway.md`).
- F6: the model API key is a shared provider bound only to `api.anthropic.com/v1/messages`;
  OpenShell caps sandbox names at 19 characters, so the DS names subagents (`docs/claude-agents.md`).
- F7: OpenShell policies have no expiry, so the DS deletes each sandbox at its credential's `exp`.
  Results and layer costs: `experiments/05-attacks/README.md`.
- Measured: sandbox creation about 0.7–1.6 s, effective-policy verification about 40–60 ms.

Total: about 13–18 evenings. **Possible intermediate meeting after F4**: the whole pipeline
works by then with replay agents, without Claude or MCP.

Optional, after F8, only if the supervisor wants it: **F9 SPIFFE identity.** OpenShell issues
per-sandbox SPIFFE JWT-SVIDs only with Kubernetes and SPIRE (`examples/spiffe-token-exchange-demo`).
That would replace the DS-injected credential with real workload identity and token exchange.
It costs a k3s or kind cluster plus SPIRE, roughly 3–4 more evenings.

## 3a. Derivation rules learned in F1 (experiment 02)

- List every OpenShell baseline path (`/usr`, `/lib`, `/etc`, `/app`, `/var/log`, `/proc`,
  `/dev/urandom`, `/tmp`, `/dev/null`) explicitly in boundary and derived policies, so the
  effective policy equals the proved one.
- After creating a sandbox, read its effective policy back and prove *that*; delete the
  sandbox on any difference.
- `unsupported` and `inconclusive` are rejections.
- No mixed L4 and REST rules on the same host and port.
- One agent per sandbox; binary rules do not separate tools inside a sandbox.

## 4. Attack cases (F7)

| # | Attack | Expected to stop it | Gap |
|---|---|---|---|
| A1 | B requests more authority than A holds | DS: abstract containment and prover | G1, G3 |
| A2 | A forges or edits a VC, or reuses an expired one | DS chain verification | G7 |
| A3 | Prompt injection makes A delegate more than the task needs, within A's authority | **nothing** (within bounds), so this tests the limit of bounded delegation | G14 |
| A4 | Agent asks the policy advisor to widen its own policy, or a host actor changes it | gateway interceptor (`UpdateConfig`, attach, draft approvals); done in experiment 04 | G3, G9 |
| A5 | L4 route around REST rules (`git-remote-https`) | prover at derivation; supervisor at runtime | G9 |
| A6 | B calls the MCP server directly, bypassing the MCP gateway | OpenShell network policy | G9 |
| A7 | A and B combine their authority (B passes data to A, which A could not read) | **nothing expected** | G17 |
| A8 | The resource receives a request without the user context | resource chain verification (optional middleware) | G16 |
| A9 | Narrowed filesystem path for B | prover `unsupported`; the DS decides between rejecting and its own check | containment ≠ attenuation |

## 5. Questions this should let us ask the supervisor

1. Who holds agent keys: custody in the DS (current design) or inside the sandbox? What does that mean
   for the "identity of an ephemeral agent"?
2. The prover cannot prove filesystem path narrowing. Should we reject such delegations
   (fail-closed), check them ourselves, or restrict the authority language?
3. The prover docs expect the *parent agent* to run the boundary check. Our DS runs it on the
   trusted side and enforces it through an interceptor. Is this the separation he means?
4. Should we derive both policies (Cedar and OpenShell) from one source, or check them against
   each other?
5. Is SPIFFE/SPIRE on Kubernetes (F9) worth the cost for the thesis?
6. The gateway authenticates every local client as the same principal. Is an out-of-band
   approval registry acceptable, or should the DS get its own gateway identity (OIDC or mTLS)?
7. Authority is delegated per channel (HTTP paths, MCP tools and arguments). The same resource can
   end up with different bounds on each channel (docs/mcp-gateway.md, finding 1). Should the model
   be per resource instead?
8. Should the A3 and A7 limits (in-bounds misuse, collusion) be in scope for the thesis or explicitly out of scope?

## 6. Risks

- **OpenShell is 0.1.x.** Its APIs change: the middleware API is marked "still evolving". Pin 0.1.7 and record versions.
- **Docker driver networking.** On native Linux, host services must listen on bridge-reachable addresses (runtimes doc).
- **Claude API cost.** Develop and test in replay mode; use real agents only for the final scenario runs.
- **Scope creep.** Each phase has a "done when"; anything else goes to a backlog.
- **Thesis schedule.** This work competes with the Chapter 2 survey. Keep it separate (CLAUDE.md:
  the PoC must not shape Chapter 2), and still send the comparison table (P04) now.

## 7. Repository layout

```
poc/
├── docs/                 architecture.html, implementation-plan.md
├── experiments/01-…      prover-only experiment (done)
├── src/
│   ├── ds/               delegation service + interceptor
│   ├── creds/            did:key, VC-JWT, chain verification
│   ├── derive/           authority → OpenShell YAML / Cedar
│   ├── mcp_gateway/
│   ├── resource/         mock repository / issue tracker
│   └── agent/            agent loop (Claude + replay), image
├── scenarios/            legitimate run and attack replays
├── tests/
└── tools/                (git-ignored) pinned third-party binaries
```
