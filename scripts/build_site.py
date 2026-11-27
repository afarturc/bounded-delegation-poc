#!/usr/bin/env python3
"""Build the GitHub Pages site from the overview pages in docs/.

The pages in docs/ are written as fragments, to be published as claude.ai artifacts. This
script wraps each one in a full HTML document, rewrites the artifact links to relative ones,
adds a navigation bar with a link to the repository, and writes an index page.

Usage: scripts/build_site.py <output dir>     (deployed to the gh-pages branch)
"""
import sys
from pathlib import Path

POC = Path(__file__).resolve().parents[1]
REPO = "https://github.com/afarturc/bounded-delegation-poc"
PAGES = {"architecture.html": "architecture-a.html", "architecture-b.html": "architecture-b.html",
         "test-results.html": "test-results.html"}
ARTIFACTS = {"https://claude.ai/artifact/BB2uK2HS5iWJAq7v5yZs9N": "architecture-a.html",
             "https://claude.ai/artifact/3s1vdn622WtG6eCgjurXo3": "architecture-b.html",
             "https://claude.ai/artifact/4TK8VVMvZWsJaMkVXJprDA": "test-results.html"}
NAV = [("index.html", "Overview"), ("architecture-a.html", "Architecture A"),
       ("architecture-b.html", "Architecture B"), ("test-results.html", "Test results")]
HEAD = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<style>body{margin:0}img{max-width:100%}</style>\n')
FONTS = ('<link rel="preconnect" href="https://fonts.googleapis.com">\n<link rel="stylesheet" '
         'href="https://fonts.googleapis.com/css2?family=Source+Serif+4:opsz,wght@8..60,500;8..60,600'
         '&family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&display=swap">\n')


def nav(current: str) -> str:
    items = [f"<strong>{n}</strong>" if h == current else f'<a href="{h}">{n}</a>' for h, n in NAV]
    items.append(f'<a href="{REPO}">Code on GitHub</a>')
    return f'<div class="col"><p class="note" style="margin:0 0 24px">{" · ".join(items)}</p></div>\n  '


def page(src: str, dst: str) -> str:
    t = (POC / "docs" / src).read_text()
    for a, b in ARTIFACTS.items():
        t = t.replace(f'href="{a}" target="_blank" rel="noopener"', f'href="{b}"').replace(a, b)
    if "claude.ai/artifact" in t:
        raise SystemExit(f"{src}: unmapped artifact link")
    t = t.replace('<div class="wrap">\n  ', '<div class="wrap">\n  ' + nav(dst), 1)
    end = t.index("</style>") + len("</style>")
    return HEAD + t[:end].strip() + "\n</head>\n<body>\n" + t[end:].strip() + "\n</body>\n</html>\n"


INDEX = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Bounded Delegation PoC</title>
{FONTS}<style>
:root {{ --bg: #f6f7f9; --surface: #ffffff; --fg: #1b2230; --muted: #5d6676; --rule: #c9cfd8; --accent: #1f5f8b; --accent-soft: #e3edf5;
  --serif: "Source Serif 4", Georgia, serif; --sans: "IBM Plex Sans", "Helvetica Neue", Arial, sans-serif; --mono: "IBM Plex Mono", ui-monospace, Menlo, monospace; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg: #12161d; --surface: #1a2029; --fg: #e3e7ee; --muted: #9aa3b2; --rule: #3a4352; --accent: #7fb6dd; --accent-soft: #1d3142; color-scheme: dark; }} }}
body {{ margin: 0; background: var(--bg); color: var(--fg); font: 15px/1.55 var(--sans); }}
.wrap {{ padding-block: 48px 64px; padding-left: max(16px, env(safe-area-inset-left, 0px)); padding-right: max(16px, env(safe-area-inset-right, 0px)); }}
.col {{ max-width: 68ch; margin: 0 auto; display: grid; gap: 14px; }}
h1 {{ font: 600 2rem/1.2 var(--serif); margin: 0; text-wrap: balance; }}
.eyebrow {{ font: 500 0.75rem/1 var(--sans); letter-spacing: 0.08em; text-transform: uppercase; color: var(--accent); }}
p {{ margin: 0; }} .lead {{ color: var(--muted); }}
.chain {{ font: 500 0.85rem var(--mono); color: var(--accent); background: var(--accent-soft); padding: 8px 12px; border-radius: 6px; overflow-x: auto; white-space: nowrap; }}
.list {{ list-style: none; margin: 12px 0 0; padding: 0; display: grid; gap: 10px; }}
.list a {{ display: block; padding: 14px 16px; background: var(--surface); border: 1px solid var(--rule); border-radius: 6px; color: var(--fg); text-decoration: none; }}
.list a:hover, .list a:focus-visible {{ border-color: var(--accent); outline: none; }}
.list b {{ display: block; font: 600 1.05rem var(--serif); color: var(--accent); }}
.list span {{ color: var(--muted); font-size: 0.9rem; }}
.note {{ font-size: 0.85rem; color: var(--muted); }} a {{ color: var(--accent); }}
code {{ font-family: var(--mono); font-size: 0.86em; }}
</style>
</head>
<body>
<div class="wrap">
  <div class="col">
    <div class="eyebrow">MSc thesis · proof of concept</div>
    <h1>Bounded Delegation PoC</h1>
    <p class="lead">A prototype of verifiable, bounded delegation of authority for AI agents and subagents: verifiable delegation → derived policy → formal containment check → runtime enforcement. Two architectures were built and tested with the same scenarios and attacks.</p>
    <div class="chain">User ─▶ Agent A ─▶ Subagent B ─▶ Subagent C</div>
    <ul class="list">
      <li><a href="architecture-a.html"><b>Architecture A: OpenShell</b><span>One OpenShell sandbox (microVM) per agent. The supervisor enforces the policy the Policy Prover proved.</span></a></li>
      <li><a href="architecture-b.html"><b>Architecture B: Docker Sandboxes and OpenShell</b><span>One Docker Sandbox per agent, tool calls through the Docker MCP Gateway, other traffic through a relay under OpenShell enforcement.</span></a></li>
      <li><a href="test-results.html"><b>Test results</b><span>How the tests were run, what each architecture stopped, and a side-by-side comparison.</span></a></li>
      <li><a href="{REPO}"><b>Code and experiments</b><span>Source code, scenarios, experiment reports and design notes on GitHub (Apache-2.0).</span></a></li>
    </ul>
    <p class="note">The use case is the triage of a fictional repository, <code>acme/app</code>, simulated locally; no real repository or service is involved. This site describes a working hypothesis for the PoC and does not inform the State of the Art.</p>
  </div>
</div>
</body>
</html>
"""


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for src, dst in PAGES.items():
        (out / dst).write_text(page(src, dst))
    (out / "index.html").write_text(INDEX)
    (out / ".nojekyll").write_text("")
    print("built", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
