# Experiment 03: own containment vs prover on derived policies (phase F3)

**Date:** 2026-11-09 · `openshell-prover 0.1.7`, derivation in `src/derive/`.

## Question

The delegation service checks containment twice. One check is our own, on the abstract
authority in the credentials (`creds.authority`). The other is the prover, on the OpenShell
policies derived from that authority. Where do they agree, and what does each one miss?
A third check, Cedar containment over the MCP tool catalogue, covers the second policy
language.

## Results

19 (child, parent) pairs. Full table in [`results.md`](results.md).

| Group | Own check | Prover | Cedar | Combined (strict) |
|---|---|---|---|---|
| Identical; drop everything; fs `rw`→`ro` on the same path | contained | within | — | accept |
| REST narrowing (narrower glob, exact path under `/**`) | contained | within | — | accept |
| REST widening (bare prefix of `/**`, wider `*` segment, new method, `*` method, new port, new host) | not contained | exceeds | — | reject |
| fs subdirectory (`/workspace/subtask` under `/workspace`) | **contained** | **unsupported** | — | **reject** |
| fs widening (sibling path, `ro`→`rw`, `/tmp` writable) | not contained | **unsupported** (not exceeds) | — | reject |
| MCP extra tool on the same server; MCP `*` | not contained | **within** | extra tools listed | reject |
| MCP new server | not contained | exceeds | extra tool | reject |

The prover took 2–10 ms per check.

## Findings

1. **REST: the two checks agree on every case.** The prover's glob semantics matched ours,
   including the edge case that `/x/**` does not cover `/x`.
2. **Filesystem: the prover gives a definite answer only when the paths match.** Every
   other filesystem comparison, whether it narrows or widens, is `unsupported`. The prover never
   says `exceeds` for a filesystem widening once the boundary grants any write path (`/dev/null` is
   always writable). Strict mode is safe but rejects legitimate attenuation. Our lexical
   check does the real filesystem work, under its symlink assumption.
3. **MCP tools are invisible to the prover.** Derived OpenShell policies only see `POST
   /mcp/<server>`, so a child with extra tools on the same server is `within_boundary`. Only
   the Cedar check catches it. This answers the "two policy languages" question in part: both
   policies are derived from one source and each is checked in its own language. The Cedar
   check is exact only for the tools in the catalogue.
4. **Combined strict decision vs our own check:** the same decision in 18 of 19 cases. The one
   difference is the filesystem subdirectory, a false rejection. Hybrid mode accepts it and
   records why. Choosing between the modes is a question for the supervisor.

## Implication for the thesis question

"Authority(B) ⊆ Authority(A)" is not one check. In this pipeline it is three checks with
different coverage:
- our own check on the credential authority, which covers all three domains under stated assumptions;
- the prover on the network and process policy;
- Cedar on MCP tools, over a finite catalogue.

The prover adds independent assurance mainly for REST and L4 network rules, and for the
runtime-relevant details of the derived policy (binaries, ports, baseline paths).
