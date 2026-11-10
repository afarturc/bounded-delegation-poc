"""Abstract authority carried in a delegation credential, and containment.

The same document is later derived into an OpenShell policy and a Cedar policy
(phase F3). Containment here is our own check, independent of the prover, so
the two results can be compared.

Grammar (deliberately small):
  fs:   {absolute normalised path: "ro" | "rw"}
  http: [{host, port, method ("GET", ... or "*"), path}]  REST path globs where
        '*' matches one segment and a trailing '/**' matches one or more segments
  mcp:  [{server, tool ("name" or "*"), args?: {name: string | int}}]  args are equality
        constraints on the call's arguments; a child must keep every constraint
        of the grant that covers it (it may add more)

Filesystem containment is lexical: '/workspace/subtask' is inside '/workspace'.
That is only sound if no component of the path is a symlink that leaves the
parent directory in the sandbox image. The prover refuses to assume this
('unsupported'); we assume it and record the assumption.
"""
from __future__ import annotations

import posixpath
from dataclasses import dataclass, field

MODES = {"ro": 1, "rw": 2}
METHODS = {"GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "*"}


class AuthorityError(ValueError):
    pass


def _check_fs_path(p: str) -> None:
    if not p.startswith("/") or posixpath.normpath(p) != p or "/../" in p + "/" or "//" in p:
        raise AuthorityError(f"filesystem path must be absolute and normalised: {p!r}")


def _check_http_path(p: str) -> None:
    if not p.startswith("/") or ".." in p or "?" in p or "[" in p:
        raise AuthorityError(f"unsupported REST path: {p!r}")
    segs = p.split("/")[1:]
    for i, s in enumerate(segs):
        if s == "**" and i != len(segs) - 1:
            raise AuthorityError(f"'**' is allowed only as the last segment: {p!r}")
        if "*" in s and s not in ("*", "**"):
            raise AuthorityError(f"partial-segment wildcards are not supported: {p!r}")


@dataclass(frozen=True)
class HttpRule:
    host: str
    port: int
    method: str
    path: str


@dataclass(frozen=True)
class McpRule:
    server: str
    tool: str
    args: tuple[tuple[str, str | int], ...] = ()  # sorted (name, required value) pairs

    def to_dict(self) -> dict:
        d = {"server": self.server, "tool": self.tool}
        if self.args:
            d["args"] = dict(self.args)
        return d


@dataclass(frozen=True)
class Authority:
    fs: dict[str, str] = field(default_factory=dict)
    http: tuple[HttpRule, ...] = ()
    mcp: tuple[McpRule, ...] = ()

    # --- (de)serialisation -------------------------------------------------
    @classmethod
    def from_dict(cls, d: dict) -> "Authority":
        fs = dict(d.get("fs", {}))
        for p, m in fs.items():
            _check_fs_path(p)
            if m not in MODES:
                raise AuthorityError(f"bad mode {m!r} for {p!r}")
        http = []
        for r in d.get("http", []):
            m = r["method"].upper()
            if m not in METHODS:
                raise AuthorityError(f"bad method {m!r}")
            _check_http_path(r["path"])
            http.append(HttpRule(r["host"].lower(), int(r["port"]), m, r["path"]))
        mcp = []
        for r in d.get("mcp", []):
            args = r.get("args") or {}
            if not all(isinstance(k, str) and isinstance(v, (str, int)) and not isinstance(v, bool)
                       for k, v in args.items()):
                raise AuthorityError(f"mcp args must map names to strings or integers: {args!r}")
            mcp.append(McpRule(r["server"], r["tool"], tuple(sorted(args.items()))))
        return cls(fs, tuple(http), tuple(mcp))

    def to_dict(self) -> dict:
        return {
            "fs": dict(sorted(self.fs.items())),
            "http": [r.__dict__ for r in self.http],
            "mcp": [r.to_dict() for r in self.mcp],
        }


# --- containment -------------------------------------------------------------

def _fs_covered(path: str, mode: str, parent: dict[str, str]) -> bool:
    for q, qm in parent.items():
        inside = path == q or path.startswith(q.rstrip("/") + "/")
        if inside and MODES[mode] <= MODES[qm]:
            return True
    return False


def _glob_contained(child: str, parent: str) -> bool:
    """Every concrete path matched by `child` is matched by `parent` (conservative)."""
    c, p = child.split("/")[1:], parent.split("/")[1:]
    p_tail = bool(p) and p[-1] == "**"
    c_tail = bool(c) and c[-1] == "**"
    if p_tail:
        p_fixed = p[:-1]
        c_fixed = c[:-1] if c_tail else c
        # child must have at least one segment beyond parent's fixed prefix
        if len(c_fixed) < len(p_fixed) or (len(c_fixed) == len(p_fixed) and not c_tail):
            return False
        return all(ps == "*" or ps == cs for cs, ps in zip(c_fixed, p_fixed))
    if c_tail or len(c) != len(p):
        return False
    return all(ps == "*" or ps == cs for cs, ps in zip(c, p))


def _http_covered(r: HttpRule, parent: tuple[HttpRule, ...]) -> bool:
    return any(
        r.host == q.host and r.port == q.port
        and (q.method == "*" or q.method == r.method)
        and _glob_contained(r.path, q.path)
        for q in parent
    )


def _mcp_covered(r: McpRule, parent: tuple[McpRule, ...]) -> bool:
    return any(r.server == q.server and (q.tool == "*" or q.tool == r.tool) and set(q.args) <= set(r.args)
               for q in parent)


def uncovered(child: Authority, parent: Authority) -> list[str]:
    """Return the grants in `child` not contained in `parent` (empty = contained)."""
    out = [f"fs {m} {p}" for p, m in child.fs.items() if not _fs_covered(p, m, parent.fs)]
    out += [f"http {r.method} {r.host}:{r.port}{r.path}" for r in child.http if not _http_covered(r, parent.http)]
    out += [f"mcp {r.server}/{r.tool}" + (f" {dict(r.args)}" if r.args else "")
            for r in child.mcp if not _mcp_covered(r, parent.mcp)]
    return out


def contained(child: Authority, parent: Authority) -> bool:
    return not uncovered(child, parent)
