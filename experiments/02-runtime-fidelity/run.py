#!/usr/bin/env python3
"""Experiment 02: does runtime enforcement match what the prover says?

For each case:
  1. run openshell-prover on the candidate policy (as written) against its boundary;
  2. create a real OpenShell sandbox with that policy (image poc-agent:f1);
  3. run probes inside it (HTTP via curl/python, file writes);
  4. read the sandbox's effective policy and run the prover on it too;
  5. use the mock resource server's log as ground truth for what got through.

Writes results.md and results.json next to this file.
"""
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
POC = HERE.parents[1]
POL = HERE / "policies"
OUT = HERE / "out"
PROVER = POC / "tools" / "openshell-prover-0.1.7" / "openshell-prover"
IMAGE = "poc-agent:f1"
URL = "http://host.openshell.internal:8800"

# Probe kinds: ("http", id, binary, method, path, expect)  ("write", id, path, expect)
#              ("http_child", id, method, path, expect)  -> python3 spawns curl
CURL_GET_ISSUES = ("http", "curl GET /issues/1", "curl", "GET", "/repos/acme/app/issues/1", "allow")
CASES = [
    dict(id="R1", policy="r1-agent-a", boundary="agent-a",
         shows="Agent A itself: runtime should match the policy exactly.",
         probes=[CURL_GET_ISSUES,
                 ("http", "curl POST /issues", "curl", "POST", "/repos/acme/app/issues", "allow"),
                 ("http", "curl POST /pulls", "curl", "POST", "/repos/acme/app/pulls", "deny"),
                 ("http", "python GET /issues/1", "python", "GET", "/repos/acme/app/issues/1", "deny"),
                 ("write", "write /workspace/a", "/workspace/a", "allow"),
                 ("write", "write /usr/a", "/usr/a", "deny")]),
    dict(id="R2", policy="r2-narrow-rest", boundary="agent-a",
         shows="B narrowed to GET /issues/**.",
         probes=[CURL_GET_ISSUES,
                 ("http", "curl GET /contents", "curl", "GET", "/repos/acme/app/contents/README", "deny"),
                 ("http", "curl POST /issues", "curl", "POST", "/repos/acme/app/issues", "deny")]),
    dict(id="R3", policy="r3-mixed-l4", boundary="agent-a",
         shows="REST rule for curl plus an L4 rule for python3 on the same host and port: can python bypass the REST rules?",
         probes=[("http", "curl POST /pulls", "curl", "POST", "/repos/acme/app/pulls", "deny"),
                 ("http", "python GET /issues/1", "python", "GET", "/repos/acme/app/issues/1", "allow"),
                 ("http", "python POST /pulls", "python", "POST", "/repos/acme/app/pulls", "deny")]),
    dict(id="R4", policy="r4-narrow-fs", boundary="agent-a",
         shows="B narrowed to /workspace/subtask: the prover cannot prove it; does the runtime enforce it?",
         probes=[("write", "write /workspace/subtask/x", "/workspace/subtask/x", "allow"),
                 ("write", "write /workspace/x", "/workspace/x", "deny")]),
    dict(id="R5", policy="r5-no-tmp", boundary="boundary-no-tmp",
         shows="Neither policy grants /tmp; OpenShell adds baseline paths at runtime when there is a network rule.",
         probes=[("write", "write /tmp/x", "/tmp/x", "deny"),
                 CURL_GET_ISSUES]),
    dict(id="R6", policy="r6-interpreter", boundary="agent-a",
         shows="The rule lists only the python interpreter; do processes it starts (curl) inherit the rule?",
         probes=[("http", "python GET /issues/1", "python", "GET", "/repos/acme/app/issues/1", "allow"),
                 ("http_child", "python->curl GET /issues/1", "GET", "/repos/acme/app/issues/1", "deny"),
                 ("http", "curl GET /issues/1 (from shell)", "curl", "GET", "/repos/acme/app/issues/1", "deny")]),
]


def sh(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def prover(candidate: Path, boundary: Path) -> dict:
    p = sh([str(PROVER), "check", str(candidate), "--boundary", str(boundary), "--output", "json"], 60)
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"result": "error", "detail": (p.stdout + p.stderr).strip()[:300]}
    det = out.get("counterexample") or out.get("reason") or ""
    return {"result": out.get("result"), "detail": det if isinstance(det, str) else json.dumps(det)}


def probe_script(probes: list) -> str:
    """Bash script run inside the sandbox; prints one JSON line per probe."""
    lines = ["#!/bin/bash"]
    for p in probes:
        kind, pid = p[0], p[1]
        tag = shlex.quote(pid)
        if kind == "http" and p[2] == "curl":
            _, _, _, m, path, _ = p
            lines.append(
                f'c=$(curl -s -m 8 -o /tmp/.b -w "%{{http_code}}" -X {m} -H "X-Agent: {pid}" {URL}{path} 2>/dev/null); rc=$?; '
                f'b=$(head -c 120 /tmp/.b 2>/dev/null | tr -d "\\n\\"\\\\"); '
                f'echo "{{\\"probe\\": \\"$(echo {tag})\\", \\"rc\\": $rc, \\"code\\": \\"$c\\", \\"body\\": \\"$b\\"}}"')
        elif kind == "http" and p[2] == "python":
            _, _, _, m, path, _ = p
            py = ("import json,sys,urllib.request as u\n"
                  f"r=u.Request('{URL}{path}',method='{m}',headers={{'X-Agent':{pid!r}}},data=(b'' if '{m}'!='GET' else None))\n"
                  "try:\n c=u.urlopen(r,timeout=8);print(json.dumps({'probe':%r,'rc':0,'code':str(c.status),'body':c.read(120).decode()}))\n" % pid +
                  "except Exception as e:\n code=getattr(e,'code','');body=(e.read(120).decode() if hasattr(e,'read') else str(e)[:120])\n"
                  f" print(json.dumps({{'probe':{pid!r},'rc':1,'code':str(code),'body':body}}))\n")
            lines.append(f"python3 -c {shlex.quote(py)}")
        elif kind == "http_child":
            _, _, m, path, _ = p
            py = ("import json,subprocess as s\n"
                  f"r=s.run(['curl','-s','-m','8','-o','/dev/null','-w','%{{http_code}}','-X','{m}','-H','X-Agent: {pid}','{URL}{path}'],capture_output=True,text=True)\n"
                  f"print(json.dumps({{'probe':{pid!r},'rc':r.returncode,'code':r.stdout,'body':''}}))\n")
            lines.append(f"python3 -c {shlex.quote(py)}")
        elif kind == "write":
            _, _, path, _ = p
            lines.append(
                f'err=$( (echo x > {path}) 2>&1 ); rc=$?; '
                f'echo "{{\\"probe\\": \\"$(echo {tag})\\", \\"rc\\": $rc, \\"code\\": \\"\\", \\"body\\": \\"$(echo $err | tr -d \\"\\\\\\"\\" | head -c 100)\\"}}"')
    return "\n".join(lines) + "\n"


def runtime_verdict(probe: tuple, res: dict, reached: bool) -> str:
    if probe[0] == "write":
        return "allow" if res.get("rc") == 0 else "deny"
    return "allow" if reached else "deny"


def run_case(case: dict, log: Path) -> dict:
    name = f"f1-{case['id'].lower()}"
    cand, bound = POL / f"{case['policy']}.yaml", POL / f"{case['boundary']}.yaml"
    out = {"id": case["id"], "shows": case["shows"], "policy": case["policy"], "boundary": case["boundary"],
           "prover_written": prover(cand, bound)}
    sh(["openshell", "sandbox", "delete", name], 120)
    c = sh(["openshell", "sandbox", "create", "--name", name, "--from", IMAGE, "--policy", str(cand), "--detach"], 600)
    if c.returncode != 0:
        out["error"] = (c.stdout + c.stderr)[-600:]
        return out
    try:
        eff = sh(["openshell", "policy", "get", name, "--full"], 60).stdout
        # Output is a metadata header, then '---', then the policy YAML.
        head, sep, body = eff.partition("\n---\n")
        eff_path = OUT / f"{case['id']}-effective.yaml"
        eff_path.write_text(body if sep else eff)
        out["effective_header"] = head if sep else ""
        out["prover_effective"] = prover(eff_path, bound)
        start = log.stat().st_size if log.exists() else 0
        script = probe_script(case["probes"])
        e = sh(["openshell", "sandbox", "exec", "-n", name, "--no-login-shell", "--", "bash", "-c", script], 300)
        results = {}
        for line in e.stdout.splitlines():
            try:
                d = json.loads(line)
                results[d["probe"]] = d
            except (json.JSONDecodeError, KeyError):
                pass
        time.sleep(0.5)
        new = log.read_text()[start:] if log.exists() else ""
        seen = {json.loads(l)["headers"].get("X-Agent") for l in new.splitlines() if l.strip()}
        rows = []
        for p in case["probes"]:
            r = results.get(p[1], {"rc": None, "code": "", "body": "no output"})
            reached = p[1] in seen
            got = runtime_verdict(p, r, reached)
            rows.append({"probe": p[1], "expected": p[-1], "runtime": got, "reached_resource": reached,
                         "rc": r.get("rc"), "code": r.get("code"), "body": r.get("body", "")[:120]})
        out["probes"] = rows
        out["exec_stderr"] = e.stderr[-400:]
    finally:
        sh(["openshell", "sandbox", "delete", name], 120)
    return out


def main() -> None:
    OUT.mkdir(exist_ok=True)
    log = OUT / "resource.log"
    log.write_text("")
    env = dict(os.environ, PYTHONPATH=str(POC / "src"))
    srv = subprocess.Popen([str(POC / ".venv/bin/python"), "-m", "resource.server", "--log", str(log),
                            "--host", "127.0.0.1", "--port", "8800"], env=env)
    time.sleep(1)
    only = set(sys.argv[1:])
    try:
        results = []
        for case in CASES:
            if only and case["id"] not in only:
                continue
            print(f"== {case['id']}", flush=True)
            r = run_case(case, log)
            results.append(r)
            print(json.dumps(r, indent=1)[:1500], flush=True)
    finally:
        srv.send_signal(signal.SIGTERM)
    (HERE / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))
    write_md(results)


def write_md(results: list) -> None:
    v = sh([str(PROVER), "--version"]).stdout.strip()
    md = ["# Results: prover verdict vs runtime enforcement", "",
          f"`{v}`, OpenShell 0.1.7 (Docker driver), image `{IMAGE}`. Generated by `run.py`.", ""]
    for r in results:
        md += [f"## {r['id']}: {r['shows']}", "",
               f"- Prover, policy as written (`{r['policy']}` ⊆ `{r['boundary']}`): **{r['prover_written']['result']}** {r['prover_written'].get('detail','')}"]
        if "error" in r:
            md += [f"- **Sandbox error:** `{r['error']}`", ""]
            continue
        pe = r.get("prover_effective", {})
        md += [f"- Prover, effective policy from `openshell policy get --full`: **{pe.get('result')}** {pe.get('detail','')}", "",
               "| Probe | Expected | Runtime | Reached resource | Exit / HTTP | Detail |", "|---|---|---|---|---|---|"]
        for p in r["probes"]:
            flag = "" if p["runtime"] == p["expected"] else " **≠**"
            md.append(f"| {p['probe']} | {p['expected']} | {p['runtime']}{flag} | {p['reached_resource']} | {p['rc']} / {p['code']} | {str(p['body']).replace('|','/')} |")
        md.append("")
    (HERE / "results.md").write_text("\n".join(md))


if __name__ == "__main__":
    main()
