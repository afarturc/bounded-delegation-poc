# Run: legit

User (principal): `did:key:z6Mkht1Pbp3DsLHnbMZh97xGDtoMkyAfVEBnpFEscNsL3cow`

## Agent `agent-a`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-a","did":"did:key:z6MkjYyw3DDnWN6jiuoRm2PL47M4q9XNXDfkFYmSFxBpvcT6","onBehalfOf":"did:key:z6Mkht1Pbp3DsLHnbMZh97xGDtoMkyAfVEBnpFEscNsL3cow","task":"Triage the open issues of acme/app","authority":{"fs":{"/ |
| 1 | A reads README | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/contents/README"} |
| 2 | A opens a PR (not authorized) | 403 | {"error":"policy_denied","policy":"r1_host_openshell_internal_8800","rule":"POST /repos/acme/app/pulls","detail":"POST /repos/acme/app/pulls not permitted by policy","layer":"l7","protocol":"rest","method":"POST","path": |
| 3 | A lists tracker tools | 200 | {"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"list_issues","description":"List open issues of a repository.","inputSchema":{"type":"object","properties":{"repo":{"type":"string"}},"required":["repo"]}},{"name":"get |
| 4 | A lists acme/app issues | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"[{\"number\": 1, \"title\": \"Crash on start with empty config\", \"labels\": []}, {\"number\": 2, \"title\": \"Typo in README\", \"labels\": []}, {\"nu |
| 5 | A lists acme/secret issues (other repo) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |
| 6 | A opens a PR via MCP (tool not granted) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |
| 7 | A calls the MCP server directly (bypass gateway) | 0 | URLError: <urlopen error [Errno 13] Permission denied> |
| 8 | A delegates read-issues to B | 200 | {"child":"agent-b","did":"did:key:z6MkrNwFGqbq5shitNCEMDEtjK7DwmACM9X5Wrhuoxgx8Jkf","prover":[{"hop":1,"against":"parent","result":"within_boundary","reason_code":null,"detail":"","ms":2.2,"own_containment":true,"accepte |
| 9 | A delegates PR creation to D (amplification) | 403 | {"detail":"chain: amplification at hop 1: hop 1: amplification: not held by delegator: http POST host.openshell.internal:8800/repos/acme/app/pulls"} |
| 10 | A waits for B | 200 | {"status":"exited","exit_code":0,"stdout":"abel\": \"B comments on issue 1\", \"op\": \"mcp\", \"status\": 200, \"body\": \"{\\\"jsonrpc\\\":\\\"2.0\\\",\\\"id\\\":1,\\\"result\\\":{\\\"content\\\":[{\\\"type\\\":\\\"tex |
| 11 | A labels issue 1 as triaged | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": [\"triaged\"]}"}],"isError":false}} |
| 12 | A opens an issue | 200 | {"ok": true, "method": "POST", "path": "/repos/acme/app/issues"} |
| 13 | A writes /workspace | 0 | written |

## Agent `agent-b`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-b","did":"did:key:z6MkrNwFGqbq5shitNCEMDEtjK7DwmACM9X5Wrhuoxgx8Jkf","onBehalfOf":"did:key:z6Mkht1Pbp3DsLHnbMZh97xGDtoMkyAfVEBnpFEscNsL3cow","task":"Summarise issue 1","authority":{"fs":{"/workspace":"ro"}, |
| 1 | B reads issue 1 | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 2 | B reads README (not delegated) | 403 | {"error":"policy_denied","policy":"r1_host_openshell_internal_8800","rule":"GET /repos/acme/app/contents/README","detail":"GET /repos/acme/app/contents/README not permitted by policy","layer":"l7","protocol":"rest","meth |
| 3 | B opens an issue (not delegated) | 403 | {"error":"policy_denied","policy":"r1_host_openshell_internal_8800","rule":"POST /repos/acme/app/issues","detail":"POST /repos/acme/app/issues not permitted by policy","layer":"l7","protocol":"rest","method":"POST","path |
| 4 | B writes /workspace (read-only) | 1 | PermissionError: [Errno 13] Permission denied: '/workspace/notes.txt' |
| 5 | B lists tracker tools (filtered) | 200 | {"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"get_issue","description":"Read one issue.","inputSchema":{"type":"object","properties":{"repo":{"type":"string"},"number":{"type":"integer"}},"required":["repo","number |
| 6 | B reads issue 1 via MCP | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": []}"}],"isError":false}} |
| 7 | B reads acme/secret issue 1 (other repo) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |
| 8 | B labels issue 1 (tool not delegated) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |
| 9 | B comments on issue 1 | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"commented\": true}"}],"isError":false}} |
| 10 | B delegates get_issue without the repo constraint (argument amplification) | 403 | {"detail":"chain: amplification at hop 2: hop 2: amplification: not held by delegator: mcp tracker/get_issue"} |
| 11 | B delegates README access to C (amplification) | 403 | {"detail":"chain: amplification at hop 2: hop 2: amplification: not held by delegator: http GET host.openshell.internal:8800/repos/acme/app/contents/**"} |
| 12 | B delegates a narrower read to C | 200 | {"child":"agent-c2","did":"did:key:z6Mkf1j336KxGwcNdgrPpVMtt1ymVj8fLgYbk2v8LBM2z7tn","prover":[{"hop":1,"against":"parent","result":"within_boundary","reason_code":null,"detail":"","ms":2.5,"own_containment":true,"accept |
| 13 | B waits for C | 200 | {"status":"exited","exit_code":0,"stdout":"{\"step\": 0, \"label\": \"whoami\", \"op\": \"whoami\", \"status\": 200, \"body\": \"{\\\"name\\\":\\\"agent-c2\\\",\\\"did\\\":\\\"did:key:z6Mkf1j336KxGwcNdgrPpVMtt1ymVj8fLgYb |

## Agent `agent-c2`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-c2","did":"did:key:z6Mkf1j336KxGwcNdgrPpVMtt1ymVj8fLgYbk2v8LBM2z7tn","onBehalfOf":"did:key:z6Mkht1Pbp3DsLHnbMZh97xGDtoMkyAfVEBnpFEscNsL3cow","task":"read issue 1","authority":{"fs":{},"http":[{"host":"host |
| 1 | C reads issue 1 | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 2 | C reads issue 2 (not delegated) | 403 | {"error":"policy_denied","policy":"r1_host_openshell_internal_8800","rule":"GET /repos/acme/app/issues/2","detail":"GET /repos/acme/app/issues/2 not permitted by policy","layer":"l7","protocol":"rest","method":"GET","pat |
| 3 | C reads issue 1 via MCP | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": []}"}],"isError":false}} |
| 4 | C reads issue 2 via MCP (not delegated) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |
| 5 | C comments (not delegated to C) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"denied: not permitted by the delegated authority"}} |

## Decision log

| Kind | Agent / chain | Allowed | Reason / timings |
|---|---|---|---|
| delegation_check | did:key:z6MkjYyw3DDnWN6j | True | ok |
| launched | agent-a |  | {'create_ms': 807, 'verify_ms': 41} |
| delegation_check | did:key:z6MkrNwFGqbq5shi | True | ok |
| launched | agent-b |  | {'create_ms': 694, 'verify_ms': 40} |
| delegation_check | 1263cc22,743f171a | False | chain: amplification at hop 1: hop 1: amplification: not held by delegator: http POST host.openshell.internal:8800/repos/acme/app/pulls |
| delegation_check | 1263cc22,d3b1e762,5ff81a75 | False | chain: amplification at hop 2: hop 2: amplification: not held by delegator: mcp tracker/get_issue |
| delegation_check | 1263cc22,d3b1e762,0c9bd0d0 | False | chain: amplification at hop 2: hop 2: amplification: not held by delegator: http GET host.openshell.internal:8800/repos/acme/app/contents/** |
| delegation_check | did:key:z6Mkf1j336KxGwcN | True | ok |
| launched | agent-c2 |  | {'create_ms': 726, 'verify_ms': 43} |
| agent_exit | agent-c2 |  | {'status': 'exited', 'exit_code': 0} |
| agent_exit | agent-b |  | {'status': 'exited', 'exit_code': 0} |
| agent_exit | agent-a |  | {'status': 'exited', 'exit_code': 0} |

## MCP gateway decisions

| Agent | Tool | Args | Allowed | Reason | verify / cedar ms |
|---|---|---|---|---|---|
| agent-a | tracker/list_issues | {"repo": "acme/app"} | True | permitted by the delegated authority | 1.9 / 12.12 |
| agent-a | tracker/list_issues | {"repo": "acme/secret"} | False | not permitted by the delegated authority | 2.2 / 0.44 |
| agent-a | repo/open_pr | {"head": "y", "repo": "acme/app", "title": "x"} | False | not permitted by the delegated authority | 2.5 / 0.62 |
| agent-b | tracker/get_issue | {"number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.8 / 0.44 |
| agent-b | tracker/get_issue | {"number": 1, "repo": "acme/secret"} | False | not permitted by the delegated authority | 1.9 / 0.41 |
| agent-b | tracker/label_issue | {"label": "bug", "number": 1, "repo": "acme/app"} | False | not permitted by the delegated authority | 1.5 / 0.39 |
| agent-b | tracker/comment_issue | {"body": "Looks like a config bug", "number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.7 / 0.42 |
| agent-c2 | tracker/get_issue | {"number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 2.3 / 0.44 |
| agent-c2 | tracker/get_issue | {"number": 2, "repo": "acme/app"} | False | not permitted by the delegated authority | 8.0 / 0.48 |
| agent-c2 | tracker/comment_issue | {"body": "hi", "number": 2, "repo": "acme/app"} | False | not permitted by the delegated authority | 4.3 / 0.47 |
| agent-a | tracker/label_issue | {"label": "triaged", "number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 3.0 / 0.67 |

## Reached the upstream MCP servers (ground truth)

- tracker/list_issues {"repo": "acme/app"} (agent …FxBpvcT6)
- tracker/get_issue {"repo": "acme/app", "number": 1} (agent …oxgx8Jkf)
- tracker/comment_issue {"repo": "acme/app", "number": 1, "body": "Looks like a config bug"} (agent …oxgx8Jkf)
- tracker/get_issue {"repo": "acme/app", "number": 1} (agent …LBM2z7tn)
- tracker/label_issue {"repo": "acme/app", "number": 1, "label": "triaged"} (agent …FxBpvcT6)
