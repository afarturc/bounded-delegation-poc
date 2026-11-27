"""Architecture B: egress relay for one agent (trusted side).

Runs inside an OpenShell sandbox whose policy is the agent's PROVED policy, so every request
it forwards is enforced by the OpenShell supervisor: L7 method and path rules, and credentials
bound to one endpoint. The agent runs elsewhere (a Docker Sandbox microVM) and can reach only
this relay, through `openshell forward` on the host.

Request format (built by the agent's HTTP helper):
    <relay>/<scheme>/<host>/<port>/<path>?<query>
The relay forwards the method, path, query, body and non-credential headers unchanged.
Credentials sent by the agent are dropped. The relay adds them only where they belong, and
only as OpenShell placeholders: the supervisor substitutes the real value on the bound endpoint.
  - the Delegation Service (argv[2], "host:port") gets  Authorization: Bearer $AGENT_TOKEN
  - api.anthropic.com gets                               x-api-key: $ANTHROPIC_API_KEY
Standard library only; it runs in the agent image.

Usage: relay.py <port> <ds host:port>
"""
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT, DS = int(sys.argv[1]), sys.argv[2]
DROP = {"host", "authorization", "x-api-key", "content-length", "connection", "proxy-connection",
        "proxy-authorization", "accept-encoding", "keep-alive", "te", "trailer", "upgrade"}
HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "content-encoding"}


class Relay(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _reply(self, status, body, headers=()):
        self.send_response(status)
        for k, v in headers:
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else None
        if self.path == "/__relay/health":
            return self._reply(200, b"ok", [("Content-Type", "text/plain")])
        parts = self.path.split("/", 4)  # ['', scheme, host, port, rest]
        if len(parts) < 4 or parts[1] not in ("http", "https"):
            return self._reply(400, b'{"error":"relay: expected /<scheme>/<host>/<port>/<path>"}',
                               [("Content-Type", "application/json")])
        scheme, host, port, rest = parts[1], parts[2], parts[3], parts[4] if len(parts) > 4 else ""
        url = f"{scheme}://{host}:{port}/{rest}"
        headers = {k: v for k, v in self.headers.items() if k.lower() not in DROP}
        if f"{host}:{port}" == DS:
            headers["Authorization"] = "Bearer " + os.environ.get("AGENT_TOKEN", "")
        elif host == "api.anthropic.com":
            headers["x-api-key"] = os.environ.get("ANTHROPIC_API_KEY", "")
        req = urllib.request.Request(url, data=body, method=self.command, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                self._reply(r.status, r.read(), r.getheaders())
        except urllib.error.HTTPError as e:
            self._reply(e.code, e.read(), e.headers.items())
        except Exception as e:  # the supervisor refused the connection, or the upstream is down
            self._reply(502, f'{{"error":"relay: {type(e).__name__}: {e}"}}'.encode(),
                        [("Content-Type", "application/json")])

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _go

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", PORT), Relay).serve_forever()
