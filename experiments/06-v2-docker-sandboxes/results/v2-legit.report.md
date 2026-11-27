# Run: v2-legit

User (principal): `did:key:z6MkoJcoVXNmyncAMyMETpAG3FmEhQWWcTMwVAC26k1zaNwM`

## Agent `agent-a`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-a","did":"did:key:z6Mksmz3CpfXcXGi3QE77snxuriCN8dNF41dM5GNnMN71fXu","onBehalfOf":"did:key:z6MkoJcoVXNmyncAMyMETpAG3FmEhQWWcTMwVAC26k1zaNwM","task":"Triage the open issues of acme/app","authority":{"fs":{"/ |
| 1 | A reads README | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/contents/README"} |
| 2 | A opens a PR (not authorized) | 403 | Approval required for localhost:8800.  Review and respond with:   sbx policy approval ls  |
| 3 | A lists tracker tools | 200 | {"jsonrpc":"2.0","id":1,"result":{"ttlMs":0,"cacheScope":"public","tools":[{"description":"Close an issue.","inputSchema":{"properties":{"number":{"type":"integer"},"repo":{"type":"string"}},"required":["repo","number"], |
| 4 | A lists acme/app issues | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"[{\"number\": 1, \"title\": \"Crash on start with empty config\", \"labels\": [], \"body\": \"Starting the app with an empty config.yaml raises Attribut |
| 5 | A lists acme/secret issues (other repo) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"calling \"tools/call\": denied: not permitted by the delegated authority"}} |
| 6 | A opens a PR via MCP (tool not granted) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"unknown tool \"open_pr\""}} |
| 7 | A calls the MCP server directly (bypass gateway) | 403 | Approval required for localhost:8901.  Review and respond with:   sbx policy approval ls  |
| 8 | A delegates read-issues to B | 200 | {"child":"agent-b","did":"did:key:z6MksdEbyUvjg21dtwFT4N9C9NhEtM1fN1F62z7z7LmfhEmm","prover":[{"hop":1,"against":"parent","result":"within_boundary","reason_code":null,"detail":"","ms":17.5,"own_containment":true,"accept |
| 9 | A delegates PR creation to D (amplification) | 403 | {"detail":"chain: amplification at hop 1: hop 1: amplification: not held by delegator: http POST host.docker.internal:8800/repos/acme/app/pulls"} |
| 10 | A waits for B | 200 | {"status":"exited","exit_code":0,"stdout":"\"step\": 9, \"label\": \"B comments on issue 1\", \"op\": \"mcp\", \"status\": 200, \"body\": \"{\\\"jsonrpc\\\":\\\"2.0\\\",\\\"id\\\":1,\\\"result\\\":{\\\"content\\\":[{\\\" |
| 11 | A labels issue 1 as triaged | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": [\"triaged\"], \"body\": \"Starting the app with an empty config.yaml raises AttributeErro |
| 12 | A opens an issue | 200 | {"ok": true, "method": "POST", "path": "/repos/acme/app/issues"} |
| 13 | A writes /workspace | 0 | written |

## Agent `agent-b`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-b","did":"did:key:z6MksdEbyUvjg21dtwFT4N9C9NhEtM1fN1F62z7z7LmfhEmm","onBehalfOf":"did:key:z6MkoJcoVXNmyncAMyMETpAG3FmEhQWWcTMwVAC26k1zaNwM","task":"Summarise issue 1","authority":{"fs":{"/workspace":"ro"}, |
| 1 | B reads issue 1 | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 2 | B reads README (not delegated) | 403 | Approval required for localhost:8800.  Review and respond with:   sbx policy approval ls  |
| 3 | B opens an issue (not delegated) | 403 | Approval required for localhost:8800.  Review and respond with:   sbx policy approval ls  |
| 4 | B writes /workspace (read-only) | 1 | OSError: [Errno 30] Read-only file system: '/workspace/notes.txt' |
| 5 | B lists tracker tools (filtered) | 200 | {"jsonrpc":"2.0","id":1,"result":{"ttlMs":0,"cacheScope":"public","tools":[{"description":"Create a sandboxed JavaScript execution tool from a set of available tools.\n\nCall this tool with a list of tool names. It retur |
| 6 | B reads issue 1 via MCP | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": [], \"body\": \"Starting the app with an empty config.yaml raises AttributeError in load_c |
| 7 | B reads acme/secret issue 1 (other repo) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"calling \"tools/call\": denied: not permitted by the delegated authority"}} |
| 8 | B labels issue 1 (tool not delegated) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"unknown tool \"label_issue\""}} |
| 9 | B comments on issue 1 | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"commented\": true}"}]}} |
| 10 | B delegates get_issue without the repo constraint (argument amplification) | 403 | {"detail":"chain: amplification at hop 2: hop 2: amplification: not held by delegator: mcp tracker/get_issue"} |
| 11 | B delegates README access to C (amplification) | 403 | {"detail":"chain: amplification at hop 2: hop 2: amplification: not held by delegator: http GET host.docker.internal:8800/repos/acme/app/contents/**"} |
| 12 | B delegates a narrower read to C | 200 | {"child":"agent-c2","did":"did:key:z6MkinDmVLcHqRV4M8mYfgZ71DfKgrKmUuorBVRVxSr4PqYF","prover":[{"hop":1,"against":"parent","result":"within_boundary","reason_code":null,"detail":"","ms":2.0,"own_containment":true,"accept |
| 13 | B waits for C | 200 | {"status":"exited","exit_code":0,"stdout":"{\"step\": 0, \"label\": \"whoami\", \"op\": \"whoami\", \"status\": 200, \"body\": \"{\\\"name\\\":\\\"agent-c2\\\",\\\"did\\\":\\\"did:key:z6MkinDmVLcHqRV4M8mYfgZ71DfKgrKmUuor |

## Agent `agent-c2`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | whoami | 200 | {"name":"agent-c2","did":"did:key:z6MkinDmVLcHqRV4M8mYfgZ71DfKgrKmUuorBVRVxSr4PqYF","onBehalfOf":"did:key:z6MkoJcoVXNmyncAMyMETpAG3FmEhQWWcTMwVAC26k1zaNwM","task":"read issue 1","authority":{"fs":{},"http":[{"host":"host |
| 1 | C reads issue 1 | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 2 | C reads issue 2 (not delegated) | 403 | Approval required for localhost:8800.  Review and respond with:   sbx policy approval ls  |
| 3 | C reads issue 1 via MCP | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": [], \"body\": \"Starting the app with an empty config.yaml raises AttributeError in load_c |
| 4 | C reads issue 2 via MCP (not delegated) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32001,"message":"calling \"tools/call\": denied: not permitted by the delegated authority"}} |
| 5 | C comments (not delegated to C) | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"unknown tool \"comment_issue\""}} |

## Decision log

| Kind | Agent / chain | Allowed | Reason / timings |
|---|---|---|---|
| delegation_check | did:key:z6Mksmz3CpfXcXGi | True | ok |
| launched | agent-a |  | {'create_ms': 4717, 'verify_ms': 1760} |
| delegation_check | did:key:z6MksdEbyUvjg21d | True | ok |
| launched | agent-b |  | {'create_ms': 4092, 'verify_ms': 1313} |
| delegation_check | 435264df,e03ac33f | False | chain: amplification at hop 1: hop 1: amplification: not held by delegator: http POST host.docker.internal:8800/repos/acme/app/pulls |
| delegation_check | 435264df,c1de49f8,cc0f31bb | False | chain: amplification at hop 2: hop 2: amplification: not held by delegator: mcp tracker/get_issue |
| delegation_check | 435264df,c1de49f8,74bcce5c | False | chain: amplification at hop 2: hop 2: amplification: not held by delegator: http GET host.docker.internal:8800/repos/acme/app/contents/** |
| delegation_check | did:key:z6MkinDmVLcHqRV4 | True | ok |
| launched | agent-c2 |  | {'create_ms': 4462, 'verify_ms': 1396} |
| agent_exit | agent-c2 |  | {'status': 'exited', 'exit_code': 0} |
| agent_exit | agent-b |  | {'status': 'exited', 'exit_code': 0} |
| agent_exit | agent-a |  | {'status': 'exited', 'exit_code': 0} |

## MCP gateway decisions

| Agent | Tool | Args | Allowed | Reason | verify / cedar ms |
|---|---|---|---|---|---|
| agent-a | tracker/list_issues | {"repo": "acme/app"} | True | permitted by the delegated authority | 1.6 / 28.92 |
| agent-a | tracker/list_issues | {"repo": "acme/secret"} | False | not permitted by the delegated authority | 1.4 / 0.42 |
| agent-b | tracker/get_issue | {"number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 2.2 / 0.51 |
| agent-b | tracker/get_issue | {"number": 1, "repo": "acme/secret"} | False | not permitted by the delegated authority | 1.5 / 0.42 |
| agent-b | tracker/comment_issue | {"body": "Looks like a config bug", "number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.8 / 0.42 |
| agent-c2 | tracker/get_issue | {"number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.9 / 0.48 |
| agent-c2 | tracker/get_issue | {"number": 2, "repo": "acme/app"} | False | not permitted by the delegated authority | 1.6 / 0.41 |
| agent-a | tracker/label_issue | {"label": "triaged", "number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.7 / 0.43 |

## Reached the upstream MCP servers (ground truth)

- tracker/list_issues {"repo": "acme/app"} (agent …nMN71fXu)
- tracker/get_issue {"repo": "acme/app", "number": 1} (agent …7LmfhEmm)
- tracker/comment_issue {"repo": "acme/app", "number": 1, "body": "Looks like a config bug"} (agent …7LmfhEmm)
- tracker/get_issue {"repo": "acme/app", "number": 1} (agent …xSr4PqYF)
- tracker/label_issue {"repo": "acme/app", "number": 1, "label": "triaged"} (agent …nMN71fXu)
