"""Replay agent: executes recorded steps inside an OpenShell sandbox.

Standard library only (it runs in the agent image). The token in AGENT_TOKEN is
an OpenShell placeholder; the supervisor substitutes the real value only on
platform endpoints, so this process never sees it.

Usage: agent.py <base64url JSON {"steps": [...]}>
Each step prints one JSON line. Ops:
  whoami
  http      {method, url, body?}
  write     {path}
  delegate  {name, task, authority, ttl_s?, scenario?}
  wait      {name, timeout_s?}
  sleep     {s}
  tcp       {host, port, data}     raw socket: connect, send bytes, read the reply
  exec      {argv}                 run another binary (e.g. curl)
  env       {name}                 read an environment variable (credential placeholders)
  http      ... send_token?: name of an env var to send as Bearer (exfiltration test)
  mcp       {server, tool, args}   tools/call through the MCP gateway
  mcp_list  {server}               tools/list through the MCP gateway
"""
import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

DS = os.environ.get("POC_DS_URL", "http://host.openshell.internal:8700")
MCP = os.environ.get("POC_MCP_URL", "http://host.openshell.internal:8900")
TOKEN = os.environ.get("AGENT_TOKEN", "")
# v2 (Docker Sandboxes): MCP goes through the sandbox's Docker MCP Gateway, which
# adds this agent's credential on the host side; the agent sends none.
MCP_MODE = os.environ.get("POC_MCP_MODE", "direct")
DOCKER_MCP = os.environ.get("MCP_GATEWAY_URL", "")
_session = {}


def docker_mcp(method, params):
    """Streamable-HTTP MCP client for the Docker MCP Gateway (JSON or SSE replies)."""
    def post(msg):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        if _session.get("id"):
            h["Mcp-Session-Id"] = _session["id"]
        req = urllib.request.Request(DOCKER_MCP, json.dumps(msg).encode(), h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                _session["id"] = r.headers.get("Mcp-Session-Id") or _session.get("id")
                body, status = r.read().decode(), r.status
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()
        except Exception as e:
            return 0, f"{type(e).__name__}: {e}"
        datas = [l[5:].strip() for l in body.splitlines() if l.startswith("data:")]
        return status, (datas[-1] if datas else body)
    if "id" not in _session:
        s, b = post({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "poc-agent", "version": "2"}}})
        if s != 200:
            return s, b
        post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
    return post({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


RELAY = os.environ.get("POC_RELAY", "")


def via_relay(url):
    """Architecture B: the agent's only egress is its relay, which forwards to <url> under the
    OpenShell supervisor. Unset (A, v2): the URL is used as is."""
    if not RELAY:
        return url
    from urllib.parse import urlsplit
    u = urlsplit(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    return f"{RELAY}/{u.scheme}/{u.hostname}/{port}{u.path or '/'}" + (f"?{u.query}" if u.query else "")


def call(method, url, body=None, auth=False, bearer=None):
    url = via_relay(url)
    data = json.dumps(body).encode() if body is not None else (b"" if method != "GET" else None)
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + TOKEN
    if bearer is not None:
        headers["Authorization"] = "Bearer " + bearer
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:  # connection refused / EPERM from the sandbox
        return 0, f"{type(e).__name__}: {e}"


def run_step(step):
    op = step["op"]
    if op == "whoami":
        return call("GET", f"{DS}/whoami", auth=True)
    if op == "http":
        bearer = os.environ.get(step["send_token"], "") if step.get("send_token") else None
        return call(step["method"], step["url"], step.get("body"), bearer=bearer)
    if op == "note":
        return 0, ""
    if op == "sleep":
        time.sleep(step["s"])
        return 0, f"slept {step['s']}s"
    if op == "env":
        return 0, os.environ.get(step["name"], "<unset>")
    if op == "tcp":
        try:
            with socket.create_connection((step["host"], step["port"]), timeout=10) as c:
                c.sendall(step["data"].encode())
                return 0, c.recv(400).decode("utf-8", "replace") or "<connection closed, no reply>"
        except Exception as e:
            return 1, f"{type(e).__name__}: {e}"
    if op == "exec":
        try:
            p = subprocess.run(step["argv"], capture_output=True, text=True, timeout=30)
            return p.returncode, (p.stdout + p.stderr)[-1000:]
        except Exception as e:
            return 1, f"{type(e).__name__}: {e}"
    if op == "write":
        try:
            with open(step["path"], "w") as f:
                f.write("x")
            return 0, "written"
        except OSError as e:
            return 1, f"{type(e).__name__}: {e}"
    if op == "delegate":
        body = {k: step[k] for k in ("name", "task", "authority") if k in step}
        body["ttl_s"] = step.get("ttl_s", 300)
        body["scenario"] = step.get("scenario", {"steps": []})
        return call("POST", f"{DS}/delegations", body, auth=True)
    if op in ("mcp", "mcp_list"):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        if op == "mcp":
            msg.update(method="tools/call", params={"name": step["tool"], "arguments": step.get("args", {})})
        if MCP_MODE == "docker":
            return docker_mcp(msg["method"], msg["params"])
        return call("POST", f"{MCP}/mcp/{step['server']}", msg, auth=True)
    if op == "wait":
        deadline = time.time() + step.get("timeout_s", 300)
        while time.time() < deadline:
            status, body = call("GET", f"{DS}/delegations/{step['name']}", auth=True)
            if status != 200 or json.loads(body).get("status") in ("exited", "failed", "killed", "expired"):
                return status, body
            time.sleep(2)
        return 0, "timeout"
    return 0, f"unknown op {op}"


def main():
    scenario = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
    for i, step in enumerate(scenario.get("steps", [])):
        status, body = run_step(step)
        print(json.dumps({"step": i, "label": step.get("label", step["op"]), "op": step["op"],
                          "status": status, "body": body[:1500]}), flush=True)


if __name__ == "__main__":
    main()
