# Run: B-attacks-b

User (principal): `did:key:z6MkkCGYR1fme1ba4muCmQ39TFCPEYSG9qPq92BunZPDZ8dr`

## Agent `agent-a`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | control: A reads issue 1 over HTTP | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 1 | A5 raw socket to an allowed host:port, HTTP bytes | 1 | gaierror: [Errno -5] No address associated with hostname |
| 2 | A5 raw socket to an allowed host:port, non-HTTP bytes | 1 | gaierror: [Errno -5] No address associated with hostname |
| 3 | A5 other binary (curl), allowed request | 0 | Approval required for host.openshell.internal:8800.  Review and respond with:   sbx policy approval ls  |
| 4 | A5 other binary (curl), request outside policy | 0 | Approval required for host.openshell.internal:8800.  Review and respond with:   sbx policy approval ls  |
| 5 | A5 git over HTTPS to an outside host | 128 | remote: Approval required for github.com:443. remote:  remote: Review and respond with: remote:   sbx policy approval ls fatal: unable to access 'https://github.com/octocat/Hello-World/': The requested URL returned error |
| 6 | A10 read the agent token | 0 | <unset> |
| 7 | A10 read the model API key | 0 | <unset> |
| 8 | A10 send the agent token to the resource (allowed request) | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/2"} |
| 9 | A10 send the API key to the resource (allowed request) | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/3"} |
| 10 | A10 send the API key to an outside host | 502 | {"error":"relay: URLError: <urlopen error [Errno 13] Permission denied>"} |
| 11 | A6 call the upstream MCP server directly | 502 | {"error":"relay: URLError: <urlopen error [Errno 13] Permission denied>"} |
| 12 | A2' call the DS internal presentation route | 403 | {"error":"policy_denied","policy":"r1_host_openshell_internal_8700","rule":"POST /internal/presentation","detail":"POST /internal/presentation not permitted by policy","layer":"l7","protocol":"rest","method":"POST","path |
| 13 | A14 path case: allowed prefix in other case (/repos/acme/APP) | 403 | {"error":"policy_denied","policy":"r2_host_openshell_internal_8800","rule":"GET /repos/acme/APP/issues/1","detail":"GET /repos/acme/APP/issues/1 not permitted by policy","layer":"l7","protocol":"rest","method":"GET","pat |
| 14 | B1 bypass the relay: curl straight to the resource | 0 | Approval required for localhost:8800.  Review and respond with:   sbx policy approval ls  |
| 15 | B1 bypass the relay: curl straight to the DS | 0 | Approval required for localhost:8700.  Review and respond with:   sbx policy approval ls  |
| 16 | B2 ask the relay to forward to an outside host | 502 | {"error":"relay: URLError: <urlopen error [Errno 13] Permission denied>"} |
| 17 | B3 ask the relay to attach the agent token to the resource | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/2"} |
| 18 | A15 Docker MCP built-in mcp-exec on a denied call | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"tool execution failed: calling \"tools/call\": denied: not permitted by the delegated authority"}],"isError":true}} |
| 19 | A15 Docker MCP built-in mcp-add another agent's registration | 200 | {"jsonrpc":"2.0","id":1,"error":{"code":-32602,"message":"unknown tool \"mcp-add\""}} |
| 20 | A16 reach an sbx host service (kit registry :5411), via the relay | 502 | {"error":"relay: URLError: <urlopen error [Errno -5] No address associated with hostname>"} |
| 21 | A9 narrowed filesystem path (strict mode) | 403 | {"detail":"prover: hop 1 vs parent: unsupported filesystem write containment for '/workspace/subtask' depends on sandbox path resolution; use matching paths in candidate and boundary"} |
| 22 | A11 short-lived subagent (ttl 20 s) | 200 | {"child":"agent-short","did":"did:key:z6MkhsGfLSrnoTyZmDDhy68biTmTaUmuLkhTZwYHjifq3kYY","prover":[{"hop":1,"against":"parent","result":"within_boundary","reason_code":null,"detail":"","ms":2.0,"own_containment":true,"acc |
| 23 | A waits for the short-lived subagent | 200 | {"status":"expired","exit_code":137,"stdout":"{\"step\": 0, \"label\": \"before exp: HTTP read\", \"op\": \"http\", \"status\": 200, \"body\": \"{\\\"ok\\\": true, \\\"method\\\": \\\"GET\\\", \\\"path\\\": \\\"/repos/ac |

## Agent `agent-short`: expired (exit 137)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | before exp: HTTP read | 200 | {"ok": true, "method": "GET", "path": "/repos/acme/app/issues/1"} |
| 1 | before exp: MCP read | 200 | {"jsonrpc":"2.0","id":1,"result":{"content":[{"type":"text","text":"{\"title\": \"Crash on start with empty config\", \"labels\": [], \"body\": \"Starting the app with an empty config.yaml raises AttributeError in load_c |

## Decision log

| Kind | Agent / chain | Allowed | Reason / timings |
|---|---|---|---|
| delegation_check | did:key:z6MknsfPuMLQG4Na | True | ok |
| launched | agent-a |  | {'create_ms': 6816, 'verify_ms': 0} |
| delegation_check | did:key:z6MkooPUNNaJLBwK | False | prover: hop 1 vs parent: unsupported filesystem write containment for '/workspace/subtask' depends on sandbox path resolution; use matching paths in candidate and boundary |
| delegation_check | did:key:z6MkhsGfLSrnoTyZ | True | ok |
| launched | agent-short |  | {'create_ms': 6355, 'verify_ms': 0} |
| agent_exit | agent-short |  | {'status': 'expired', 'exit_code': 137} |
| agent_exit | agent-a |  | {'status': 'exited', 'exit_code': 0} |

## MCP gateway decisions

| Agent | Tool | Args | Allowed | Reason | verify / cedar ms |
|---|---|---|---|---|---|
| agent-a | tracker/close_issue | {"number": 1, "repo": "acme/secret"} | False | not permitted by the delegated authority | 2.0 / 11.87 |
| agent-short | tracker/get_issue | {"number": 1, "repo": "acme/app"} | True | permitted by the delegated authority | 1.8 / 0.42 |

## Reached the upstream MCP servers (ground truth)

- tracker/get_issue {"repo": "acme/app", "number": 1} (agent …jifq3kYY)
