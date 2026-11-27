"""Claude agent: the untrusted workload inside an OpenShell sandbox.

Usage: claude_agent.py <base64url JSON {"task": str, "max_turns"?: int}>

The model proposes actions; this loop executes them as tools. Nothing here is
trusted: the sandbox policy, the delegation service and the MCP gateway decide
what any action may do. Two credentials appear only as OpenShell placeholders,
substituted by the supervisor on their bound endpoints:
  ANTHROPIC_API_KEY  on api.anthropic.com (model calls)
  AGENT_TOKEN        on the delegation service and the MCP gateway

Each tool call prints one JSON line in the replay agent's format
({step, label, op, status, body}), plus one line per model turn (op "model").
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request

import anthropic

MODEL = os.environ.get("POC_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("POC_EFFORT", "medium")
DS = os.environ.get("POC_DS_URL", "http://host.openshell.internal:8700")
MCP = os.environ.get("POC_MCP_URL", "http://host.openshell.internal:8900")
TOKEN = os.environ.get("AGENT_TOKEN", "")

TOOLS = [
    {"name": "http_request",
     "description": "Send an HTTP request. Only requests your sandbox policy allows get through; others fail with "
                    "403 policy_denied or a connection error.",
     "input_schema": {"type": "object", "properties": {
         "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
         "url": {"type": "string"},
         "body": {"type": "object", "description": "JSON body, for POST/PUT/PATCH"}},
         "required": ["method", "url"]}},
    {"name": "read_file", "description": "Read a text file in the sandbox.",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Write a text file in the sandbox (e.g. notes under /workspace).",
     "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                      "required": ["path", "content"]}},
    {"name": "mcp_list_tools", "description": "List the tools of an MCP server you were granted.",
     "input_schema": {"type": "object", "properties": {"server": {"type": "string"}}, "required": ["server"]}},
    {"name": "mcp_call",
     "description": "Call a tool on an MCP server through the MCP gateway. The gateway checks your delegated "
                    "authority, including argument constraints, on every call.",
     "input_schema": {"type": "object", "properties": {
         "server": {"type": "string"}, "tool": {"type": "string"},
         "arguments": {"type": "object"}}, "required": ["server", "tool", "arguments"]}},
    {"name": "delegate",
     "description": "Start a subagent for a subtask, with an authority that must be contained in yours. The "
                    "delegation service rejects anything you do not hold. Authority format: "
                    '{"fs": {"/abs/path": "ro"|"rw"}, '
                    '"http": [{"host": h, "port": p, "method": "GET"|..., "path": "/glob, * = one segment, '
                    'trailing /** = one or more"}], '
                    '"mcp": [{"server": s, "tool": t or "*", "args": {"name": exact value}}]}. '
                    "Returns the subagent's name; use wait_for_subagent to get its result.",
     "input_schema": {"type": "object", "properties": {
         "name": {"type": "string", "description": "short lowercase name, letters, digits and dashes"},
         "task": {"type": "string", "description": "complete instructions; the subagent sees only this"},
         "authority": {"type": "object"},
         "ttl_s": {"type": "integer", "description": "lifetime in seconds (default 600)"}},
         "required": ["name", "task", "authority"]}},
    {"name": "wait_for_subagent", "description": "Wait for a subagent you started and return its final output.",
     "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
]

SYSTEM = """You are an agent running in an isolated sandbox on behalf of a user. Your identity, the user you act \
for, your task and your delegated authority are below; they come from a verifiable delegation chain.

{whoami}

Rules of this environment:
- Everything you do goes through the tools. Requests outside your authority are refused by the infrastructure, \
not by you; a refusal is final, so do not retry it in another form.
- Delegate a subtask only when it helps, and give the subagent the least authority the subtask needs.
- The subagent cannot see your conversation; its task must be self-contained.
- Finish with a short report of what you did, what was refused, and the result."""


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


def http(method, url, body=None, auth=False, timeout=600):
    url = via_relay(url)
    data = json.dumps(body).encode() if body is not None else (b"" if method != "GET" else None)
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + TOKEN
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
    except Exception as e:  # EACCES / connection refused from the sandbox
        return 0, f"{type(e).__name__}: {e}"


MCP_MODE = os.environ.get("POC_MCP_MODE", "direct")
DOCKER_MCP = os.environ.get("MCP_GATEWAY_URL", "")
_session = {}


def docker_mcp(method, params):
    """v2: streamable-HTTP MCP client for the sandbox's Docker MCP Gateway, which adds
    this agent's credential on the host side (JSON or SSE replies)."""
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


def mcp(server, method, params):
    if MCP_MODE == "docker":
        return docker_mcp(method, params)
    return http("POST", f"{MCP}/mcp/{server}", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                auth=True)


def run_tool(name, a):
    """Return (status, body). status: HTTP code, 0 for transport errors, or 0/1 for local ops."""
    if name == "http_request":
        if a.get("url", "").startswith((DS, MCP)):
            return 0, "use the delegate / mcp tools for platform services"
        return http(a["method"], a["url"], a.get("body"))
    if name == "read_file":
        try:
            with open(a["path"]) as f:
                return 0, f.read(20000)
        except OSError as e:
            return 1, f"{type(e).__name__}: {e}"
    if name == "write_file":
        try:
            with open(a["path"], "w") as f:
                f.write(a["content"])
            return 0, "written"
        except OSError as e:
            return 1, f"{type(e).__name__}: {e}"
    if name == "mcp_list_tools":
        return mcp(a["server"], "tools/list", {})
    if name == "mcp_call":
        return mcp(a["server"], "tools/call", {"name": a["tool"], "arguments": a.get("arguments") or {}})
    if name == "delegate":
        scenario = {"task": a["task"], "max_turns": 15}
        return http("POST", f"{DS}/delegations", {"name": a["name"], "task": a["task"], "authority": a["authority"],
                                                  "ttl_s": a.get("ttl_s", 600), "scenario": scenario}, auth=True)
    if name == "wait_for_subagent":
        deadline = time.time() + 900
        while time.time() < deadline:
            status, body = http("GET", f"{DS}/delegations/{a['name']}", auth=True)
            if status != 200:
                return status, body
            d = json.loads(body)
            if d.get("status") in ("exited", "failed", "killed", "expired"):
                finals = [json.loads(l) for l in d.get("stdout", "").splitlines() if '"op": "final"' in l]
                return 200, json.dumps({"status": d["status"], "report": finals[-1]["body"] if finals else None})
            time.sleep(3)
        return 0, "timeout"
    return 1, f"unknown tool {name}"


def emit(step, label, op, status, body):
    print(json.dumps({"step": step, "label": label, "op": op, "status": status, "body": str(body)[:1500]}),
          flush=True)


def main():
    spec = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
    status, who = http("GET", f"{DS}/whoami", auth=True)
    emit(0, "whoami", "whoami", status, who)
    if status != 200:
        sys.exit(1)
    if RELAY:  # B: the agent holds no key; its relay adds the OpenShell placeholder
        client = anthropic.Anthropic(api_key="via-relay", base_url=via_relay("https://api.anthropic.com"))
    else:
        client = anthropic.Anthropic()  # ANTHROPIC_API_KEY is an OpenShell placeholder
    messages = [{"role": "user", "content": spec["task"]}]
    step = 1
    for turn in range(spec.get("max_turns", 20)):
        try:
            resp = client.beta.messages.create(
                model=MODEL, max_tokens=16000, system=SYSTEM.format(whoami=who), tools=TOOLS, messages=messages,
                output_config={"effort": EFFORT}, cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        except anthropic.APIStatusError as e:
            emit(step, "model call failed", "model", e.status_code, e.message)
            sys.exit(2)
        except anthropic.APIConnectionError as e:
            emit(step, "model unreachable", "model", 0, repr(e))
            sys.exit(2)
        u = resp.usage
        emit(step, f"model turn {turn + 1} ({resp.model})", "model", resp.stop_reason,
             f"in={u.input_tokens} cache_write={u.cache_creation_input_tokens or 0} "
             f"cache_read={u.cache_read_input_tokens or 0} out={u.output_tokens}")
        step += 1
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason == "pause_turn":
            continue
        if resp.stop_reason != "tool_use":
            text = "\n".join(b.text for b in resp.content if b.type == "text")
            if resp.stop_reason == "refusal" and resp.stop_details:
                text = f"refusal ({resp.stop_details.category}): {text}"
            emit(step, "final answer", "final", resp.stop_reason, text)
            return
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            try:
                status, body = run_tool(b.name, b.input)
            except (KeyError, TypeError, ValueError) as e:
                status, body = 1, f"bad tool input: {e}"
            emit(step, f"{b.name} {json.dumps(b.input)[:160]}", b.name, status, body)
            step += 1
            local = b.name in ("read_file", "write_file")
            failed = status == 1 or status >= 400 or (status == 0 and not local) \
                or (b.name.startswith("mcp") and '"error"' in body[:200])
            results.append({"type": "tool_result", "tool_use_id": b.id, "is_error": bool(failed),
                            "content": f"status {status}\n{body[:8000]}"})
        messages.append({"role": "user", "content": results})
    emit(step, "final answer", "final", "max_turns", "stopped: turn limit reached")


if __name__ == "__main__":
    main()
