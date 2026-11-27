# Experiment 07: v1 on OpenShell's MicroVM driver ("v3", 2026-11-27)

**Question.** v2 got microVM isolation from Docker Sandboxes, but lost precision. Its proxy
enforces a translation of the proved policy, binds credentials per host, and ignores path case,
and nothing can refuse a change to a running sandbox. OpenShell 0.1.7 ships a MicroVM compute
driver (`/usr/libexec/openshell/openshell-driver-vm`). It runs each sandbox in its own
libkrun VM, with no network device, and the supervisor stays on the host. Does v1, unchanged,
keep all its guarantees on that driver?

**Answer: yes, for everything tested.** The same code and scenarios ran with only the gateway's
`compute_driver` changed. No line of the PoC changed. `legit` and the attack battery ran without
the gateway interceptor; experiment 04 and the Claude run ran with it in enforce mode. The DS's read-back of the effective policy
matched the proved policy for every sandbox.

| Case | Docker driver (v1) | MicroVM driver | Notes |
|---|---|---|---|
| `legit` (3 agents, 3 amplification attempts) | pass | **pass**, same decisions | `legit-vm.report.md` |
| `claude` with the gateway interceptor (enforce) | pass | **pass** | `claude-vm-claude.report.md` |
| Experiment 04: I0–I9 (create or widen without delegation) | 10/10 as expected | **10/10 as expected**; effective policy unchanged | `exp04-vm.results.json` |
| A5 raw socket, HTTP or other bytes | 403 | 403 | |
| A5 curl on an allowed route | passes | passes | within authority |
| A5 git to an outside host | no route | no route | |
| A10 agent token or API key to the resource | 403 `credential_endpoint_mismatch` | **403 `credential_endpoint_mismatch`** | v2: real token delivered |
| A10 API key to an outside host | EACCES | EACCES | |
| A6 MCP upstream directly | EACCES | EACCES | |
| A2' DS internal route | 403 | 403 | |
| A14 allowed path in other case (`/repos/acme/APP/...`) | not run | **403** | v2: reached the resource |
| A9 subfolder narrowing (strict) | rejected | rejected | Prover `unsupported` |
| A11 use after `exp` | sandbox removed | sandbox removed (`expired`) | |

Inside the guest: kernel 6.12.109 (host 6.12.116), `hypervisor` CPU flag, seccomp mode 2,
`NoNewPrivs`, no network interfaces, direct `connect` returns EACCES. Writes outside the policy
are denied.

**Cost.** Sandbox creation took 0.55–0.74 s with a warm image cache (12 s for the first
image, which exports the image and builds the root disk). Effective-policy verification took
40–45 ms. Both match or beat the Docker driver (0.7–1.6 s) and are far below Docker Sandboxes
(3–5 s, plus 1.3–2 s for rules).

## Notes and open points

- The Prover and the runtime are the same product again, so the policy that was proved is the
  policy that is enforced. Experiment 02's Prover-vs-runtime differences (`/tmp`, L4 vs REST,
  child processes) were not re-run on this driver.
- Landlock: `/sys/kernel/security/landlock` is absent in the guest, but writes outside the
  policy are refused. Which mechanism enforces the filesystem policy in the VM was not
  determined.
- Mounts: the VM driver shares host directories with virtiofs. The docs warn that "libkrun does
  not confine a compromised guest kernel to the configured source directory". At most three
  mounts on x86_64. The PoC uses none.
- This driver does not cover the role of Docker's MCP Gateway. Tool calls
  still go through our own Cedar gateway, as in v1.

## How to run

The VM driver needs e2fsprogs (`mke2fs`, `debugfs`, `e2fsck` ≥ 1.43) on the gateway's PATH.
Debian installs them in `/usr/sbin`, which the systemd user PATH lacks, so
`~/.config/openshell/gateway.env` sets `PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`.

```bash
# gateway with the VM driver and the delegation interceptor
PATH=/usr/sbin:$PATH POC_COMPUTE_DRIVER=vm deploy/interceptor-session.sh up enforce
.venv/bin/python scenarios/run.py experiments/07-openshell-microvm/legit-vm.json --interceptor
.venv/bin/python scenarios/run.py experiments/07-openshell-microvm/attacks-vm.json --interceptor
.venv/bin/python scenarios/run.py experiments/07-openshell-microvm/claude-vm.json --agents claude --interceptor
deploy/interceptor-session.sh down          # back to the Docker driver
```

Without the interceptor, put this in `~/.config/openshell/gateway.toml` and restart
`openshell-gateway`. Delete the file and restart to undo.

```toml
[openshell]
version = 2

[openshell.gateway]
compute_driver = "vm"

[openshell.drivers.vm]
driver_dir    = "/usr/libexec/openshell"
default_image = "nvcr.io/nvidia/base/ubuntu:24.04"
vcpus         = 2
mem_mib       = 2048
```

`attacks-vm.json` is the experiment 05 battery plus A14. `legit-vm.json` and `claude-vm.json` are
copies of the v1 scenarios, renamed so the outputs do not overwrite the v1 runs.
