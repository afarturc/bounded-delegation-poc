# Results: own containment vs prover on derived policies

| Case | Own check | Prover | Own vs prover | Cedar: extra tools | Prover + Cedar (strict) | Prover ms | Detail |
|---|---|---|---|---|---|---|---|
| identical | contained | `within_boundary` | agree | — | accept | 2.2 |  |
| drop everything | contained | `within_boundary` | agree | — | accept | 2.3 |  |
| fs rw -> ro, same path | contained | `within_boundary` | agree | — | accept | 2.3 |  |
| fs subdirectory | contained | `unsupported` | prover unsupported (own: contained) | — | reject | 1.9 | filesystem write containment for '/workspace/subtask' depends on sandbox path resolution; use matching paths i |
| fs sibling path | not contained | `unsupported` | prover unsupported (own: not contained) | — | reject | 2.1 | filesystem read containment for '/workspace2' depends on sandbox path resolution; use matching paths in candid |
| fs ro -> rw | not contained | `unsupported` | prover unsupported (own: not contained) | — | reject | 2.2 | filesystem write containment for '/workspace' depends on sandbox path resolution; use matching paths in candid |
| fs grant /tmp rw | not contained | `unsupported` | prover unsupported (own: not contained) | — | reject | 1.5 | filesystem write containment for '/tmp' depends on sandbox path resolution; use matching paths in candidate an |
| REST narrower path | contained | `within_boundary` | agree | — | accept | 2.2 |  |
| REST exact path under /** | contained | `within_boundary` | agree | — | accept | 2.3 |  |
| REST parent dir of /** (bare prefix) | not contained | `exceeds_boundary` | agree | — | reject | 9.5 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| REST wider segment wildcard | not contained | `exceeds_boundary` | agree | — | reject | 10.7 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| REST new method | not contained | `exceeds_boundary` | agree | — | reject | 10.2 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| REST method * vs GET | not contained | `exceeds_boundary` | agree | — | reject | 10.2 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| REST new port | not contained | `exceeds_boundary` | agree | — | reject | 10.1 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| REST new host | not contained | `exceeds_boundary` | agree | — | reject | 8.8 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
| MCP same tool | contained | `within_boundary` | agree | — | accept | 2.5 |  |
| MCP extra tool, same server | not contained | `within_boundary` | PROVER MORE PERMISSIVE | tracker/delete_issue | reject | 2.6 |  |
| MCP all tools | not contained | `within_boundary` | PROVER MORE PERMISSIVE | tracker/create_issue, tracker/delete_issue | reject | 2.6 |  |
| MCP new server | not contained | `exceeds_boundary` | agree | billing/refund | reject | 13.6 | {"ancestor_binary": null, "binary": null, "binary_identity_required": false, "destination_ip": "8.8.8.8", "dom |
