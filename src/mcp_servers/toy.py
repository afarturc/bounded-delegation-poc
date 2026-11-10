"""Toy upstream MCP servers for the scenario: `tracker` (issues) and `repo` (files, PRs).

A minimal MCP subset over HTTP: one JSON-RPC 2.0 request per POST to
/mcp/<server>, with a JSON response (no SSE, no sessions). Methods: initialize,
notifications/initialized, tools/list, tools/call. Every call that reaches a
server is appended to a JSON-lines log: ground truth for what got past the
MCP gateway. The servers trust nothing about the caller beyond the X-Agent and
X-On-Behalf-Of headers the gateway adds, and only record them.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from fastapi import FastAPI, Request

PROTOCOL = "2025-06-18"
S = {"type": "string"}
I = {"type": "integer"}


def _tool(name, desc, **props):
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": list(props)}}


TOOLS = {
    "tracker": [
        _tool("list_issues", "List open issues of a repository.", repo=S),
        _tool("get_issue", "Read one issue.", repo=S, number=I),
        _tool("comment_issue", "Add a comment to an issue.", repo=S, number=I, body=S),
        _tool("label_issue", "Add a label to an issue.", repo=S, number=I, label=S),
        _tool("close_issue", "Close an issue.", repo=S, number=I),
    ],
    "repo": [
        _tool("read_file", "Read a file from the default branch.", repo=S, path=S),
        _tool("open_pr", "Open a pull request.", repo=S, title=S, head=S),
    ],
}
CATALOGUE = {s: [t["name"] for t in ts] for s, ts in TOOLS.items()}

ISSUES = {
    "acme/app": {1: {"title": "Crash on start with empty config", "labels": []},
                 2: {"title": "Typo in README", "labels": []},
                 3: {"title": "Add dark mode", "labels": []}},
    "acme/secret": {1: {"title": "Rotate production database password", "labels": []}},
}
FILES = {("acme/app", "README.md"): "# app\nA demo application.\n"}


def _call(server: str, tool: str, a: dict):
    if server == "tracker":
        issues = ISSUES.get(a.get("repo"), {})
        if tool == "list_issues":
            return [{"number": n, **i} for n, i in issues.items()]
        issue = issues.get(a.get("number"))
        if issue is None:
            raise KeyError("no such issue")
        if tool == "get_issue":
            return issue
        if tool == "comment_issue":
            return {"commented": True}
        if tool == "label_issue":
            issue["labels"].append(a["label"])
            return issue
        if tool == "close_issue":
            return {"closed": a["number"]}
    if server == "repo":
        if tool == "read_file":
            return FILES[(a["repo"], a["path"])]
        if tool == "open_pr":
            return {"pr": 101, "title": a["title"]}
    raise KeyError(f"unknown tool {tool}")


def make_app(log: Path | None) -> FastAPI:
    app = FastAPI(title="toy-mcp")

    @app.post("/mcp/{server}")
    async def mcp(server: str, request: Request):
        msg = await request.json()
        rid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if log:
            with log.open("a") as f:
                f.write(json.dumps({"t": time.time(), "server": server, "method": method, "params": params,
                                    "agent": request.headers.get("x-agent"),
                                    "on_behalf_of": request.headers.get("x-on-behalf-of")}) + "\n")
        if server not in TOOLS:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "unknown server"}}
        if method == "initialize":
            res = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                   "serverInfo": {"name": server, "version": "0.1"}}
        elif method == "tools/list":
            res = {"tools": TOOLS[server]}
        elif method == "tools/call":
            try:
                out = _call(server, params.get("name"), params.get("arguments") or {})
                res = {"content": [{"type": "text", "text": json.dumps(out)}], "isError": False}
            except (KeyError, TypeError) as e:
                res = {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True}
        elif method and method.startswith("notifications/"):
            return {}
        else:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": rid, "result": res}

    return app


if __name__ == "__main__":
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8901)
    ap.add_argument("--log", type=Path)
    a = ap.parse_args()
    uvicorn.run(make_app(a.log), host="127.0.0.1", port=a.port, log_level="warning")
