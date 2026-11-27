# Experiment 06: v2 on Docker Sandboxes (2026-11-27)

A layered architecture on `sbx` v0.54.1 microVMs. Design,
results table, findings and setup: `../../docs/v2-docker-sandboxes.md`.

- `attacks.json`: the v1 attack battery (experiment 05) with `host.docker.internal`, plus three
  v2-specific cases: A14 (path letter case), A15 (Docker MCP Gateway built-in tools) and A16
  (sbx host services).
- `a4-widen.json`: someone on the host widens a running sandbox (`host_actions` in
  `scenarios/run_v2.py`). The DS watcher removes the sandbox.
- `results/`: reports of the `legit`, `claude`, `attacks` and `a4-widen` runs.

Run: `scenarios/run_v2.py experiments/06-v2-docker-sandboxes/{attacks,a4-widen}.json`.
