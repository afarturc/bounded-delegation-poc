#!/usr/bin/env python3
"""Live view of a scenario run: every layer in one stream.

Usage: scenarios/watch.py [run/<scenario>]     (default: the most recently started run)

Start it in one terminal, then run the scenario in another. It follows:
  agents       run/<s>/sandboxes/<agent>.stdout.jsonl   each step the agent takes
  DS           run/<s>/decisions.jsonl                  delegation checks, launches, exits
  MCP gateway  run/<s>/gateway.jsonl                    every tool-call decision
  interceptor  ~/.local/state/poc/interceptor.jsonl     gateway admission (when it is up)
  upstream     run/<s>/upstream.jsonl                   what reached the MCP servers
  resource     run/<s>/resource.jsonl                   what reached the HTTP resource
Ctrl-C to stop.
"""
import json
import os
import sys
import time
from pathlib import Path

POC = Path(__file__).resolve().parents[1]
ILOG = Path(os.environ.get("POC_STATE", Path.home() / ".local/state/poc")) / "interceptor.jsonl"
C = {"agent": "36", "DS": "35", "gateway": "34", "intercept": "33", "upstream": "32", "resource": "32"}
OK, NO = "\033[32m✔\033[0m", "\033[31m✘\033[0m"


def paint(code, s):
    return f"\033[{code}m{s}\033[0m"


def short(s, n=150):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def fmt_agent(name, r):
    st = r.get("status")
    if r.get("op") == "model":
        return paint("2", f"{name:<20} model  {r['label']}  [{st}] {r['body']}")
    if r.get("op") == "final":
        return f"{name:<20} {paint('1', 'FINAL')}  {short(r['body'], 300)}"
    bad = st in (1, 403, 401, 500) or (isinstance(st, int) and st >= 400) or \
        (st == 0 and any(k in r["body"] for k in ("Error", "denied", "Permission"))) or '"error"' in r["body"][:120]
    return f"{name:<20} {NO if bad else OK} {r['label']}  [{st}] {paint('2', short(r['body'], 110))}"


def fmt_ds(r):
    k = r["kind"]
    if k == "delegation_check":
        hops = len(r.get("chain", []))
        verdict = OK + " allowed" if r["allowed"] else NO + " DENIED: " + short(r["reason"], 160)
        prov = [p for p in r.get("prover", []) if p.get("layer") != "cedar"]
        extra = f"  (prover: {', '.join(p['result'] for p in prov)})" if prov else ""
        return f"delegation check, chain of {hops}: {verdict}{extra}"
    if k == "launched":
        return f"{OK} sandbox {r['agent']} created in {r['create_ms']} ms, effective policy verified in {r['verify_ms']} ms"
    if k == "launch_failed":
        return f"{NO} launch of {r['agent']} failed: {short(r['reason'])}"
    if k == "agent_exit":
        return f"sandbox {r['agent']} removed (agent {r['status']}, exit {r['exit_code']})"
    return short(json.dumps(r))


def fmt_gw(r):
    tool = r.get("tool") or r["method"]
    v = OK if r["allowed"] else NO
    return (f"{v} {r['server']}/{tool} {json.dumps(r.get('args', {}))}  "
            f"{paint('2', r['reason'])} {paint('2', str(r.get('verify_ms', '')) + '/' + str(r.get('cedar_ms', '')) + ' ms')}")


def fmt_int(r):
    name = r["op"].get("name") or r["op"].get("sandbox") or ("<global>" if r["op"].get("global") else "?")
    return f"{OK if r['allowed'] else NO} {r['method']} {name}: {r['reason']}"


class Follow:
    def __init__(self, path, label, fmt, since=0.0):
        self.path, self.label, self.fmt, self.pos, self.since = path, label, fmt, 0, since

    def poll(self):
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            return []
        if size < self.pos:
            self.pos = 0  # truncated: a new run started
        with self.path.open() as f:
            f.seek(self.pos)
            data = f.read()
        nl = data.rfind("\n")
        if nl < 0:
            return []
        self.pos += len(data[: nl + 1].encode())
        out = []
        for line in data[: nl + 1].splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            r = r.get("record", r)
            if r.get("t", time.time()) < self.since:
                continue
            try:
                out.append(self.fmt(r))
            except Exception:  # never let one odd record stop the view
                out.append(short(line))
        return out


def latest_run() -> Path:
    runs = [p for p in (POC / "run").glob("*") if (p / "started").exists()]
    return max(runs, key=lambda p: (p / "started").stat().st_mtime)


def main():
    run = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    current, follows, agents = None, [], {}
    print(paint("1", "waiting for a run… (start scenarios/run.py in another terminal)"))
    while True:
        target = run or (latest_run() if (POC / "run").exists() and any((POC / "run").glob("*/started")) else None)
        started = (target / "started").stat().st_mtime if target and (target / "started").exists() else None
        if target and started and (target, started) != current:
            current, agents = (target, started), {}
            print(paint("1", f"\n=== {target.name}  (started {time.strftime('%H:%M:%S', time.localtime(started))}) ==="))
            follows = [Follow(target / "decisions.jsonl", "DS", fmt_ds),
                       Follow(target / "gateway.jsonl", "gateway", fmt_gw),
                       Follow(ILOG, "intercept", fmt_int, since=started),
                       Follow(target / "upstream.jsonl", "upstream",
                              lambda r: f"{r['server']} {r['method']} {r['params'].get('name', '')} "
                                        f"{json.dumps(r['params'].get('arguments', {}))}"),
                       Follow(target / "resource.jsonl", "resource", lambda r: f"{r['method']} {r['path']}")]
        if current:
            for f in sorted((current[0] / "sandboxes").glob("*.stdout.jsonl")):
                name = f.name.removesuffix(".stdout.jsonl")
                if name not in agents:
                    agents[name] = Follow(f, "agent", lambda r, n=name: fmt_agent(n, r))
            for fol in [*follows, *agents.values()]:
                for line in fol.poll():
                    ts = time.strftime("%H:%M:%S")
                    print(f"{paint('2', ts)} {paint(C[fol.label], f'{fol.label:<9}')} {line}", flush=True)
        time.sleep(0.3)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
