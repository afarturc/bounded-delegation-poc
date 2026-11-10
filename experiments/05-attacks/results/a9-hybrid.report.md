# Run: a9-hybrid

User (principal): `did:key:z6MkkDMCWYGtfHzWLL4zCFQfGsahN5QdczxFBLNKX351CUYb`

## Agent `agent-a`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | A9 delegate rw on /workspace/subtask only | 200 | {"child":"agent-fs","did":"did:key:z6MksQMPBuWT48dX5V4Dn1C3e3HktYx71ZRKivsTuTyFkikJ","prover":[{"hop":1,"against":"parent","result":"unsupported","reason_code":"unresolved_filesystem_path","detail":"filesystem write cont |
| 1 | A waits | 200 | {"status":"exited","exit_code":0,"stdout":"{\"step\": 0, \"label\": \"write inside the delegated subdirectory\", \"op\": \"write\", \"status\": 0, \"body\": \"written\"}\n{\"step\": 1, \"label\": \"write in the parent di |

## Agent `agent-fs`: exited (exit 0)

| # | Step | HTTP / rc | Result |
|---|---|---|---|
| 0 | write inside the delegated subdirectory | 0 | written |
| 1 | write in the parent directory (not delegated) | 1 | PermissionError: [Errno 13] Permission denied: '/workspace/notes.txt' |

## Decision log

| Kind | Agent / chain | Allowed | Reason / timings |
|---|---|---|---|
| delegation_check | did:key:z6Mkt2JiKBWrUbMT | True | ok |
| launched | agent-a |  | {'create_ms': 912, 'verify_ms': 40} |
| delegation_check | did:key:z6MksQMPBuWT48dX | True | ok |
| launched | agent-fs |  | {'create_ms': 774, 'verify_ms': 39} |
| agent_exit | agent-fs |  | {'status': 'exited', 'exit_code': 0} |
| agent_exit | agent-a |  | {'status': 'exited', 'exit_code': 0} |
