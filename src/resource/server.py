"""Mock resource server: a tiny repository / issue-tracker API.

Every request that reaches it is appended to a JSON-lines log, so the log is
ground truth for what got past the enforcement layers.
"""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LOG: Path | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "mock-resource/0.1"

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        entry = {
            "t": time.time(),
            "method": self.command,
            "path": self.path,
            "headers": {k: v for k, v in self.headers.items() if k.lower() in (
                "authorization", "user-agent", "x-delegation-chain", "x-agent")},
            "body": body[:500],
        }
        if LOG:
            with LOG.open("a") as f:
                f.write(json.dumps(entry) + "\n")
        out = json.dumps({"ok": True, "method": self.command, "path": self.path}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _handle

    def log_message(self, *args) -> None:  # quiet stderr
        pass


def main() -> None:
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--log", type=Path, required=True)
    a = ap.parse_args()
    LOG = a.log
    ThreadingHTTPServer((a.host, a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
