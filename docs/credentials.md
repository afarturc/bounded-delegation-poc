# Delegation credentials (phase F2)

Code: `src/creds/`. Tests: `tests/test_creds.py` (`.venv/bin/python -m pytest`).

## Format

Each hop is a VC-JWT (compact JWS, `alg: EdDSA`, `typ: vc+jwt`) signed by the delegator's
did:key (Ed25519):

```json
{
  "iss": "did:key:z6Mk…A",            "sub": "did:key:z6Mk…B",
  "nbf": 1794240000, "exp": 1794240300, "jti": "urn:uuid:…",
  "vc": {"type": ["VerifiableCredential", "DelegationCredential"],
         "credentialSubject": {
           "id": "did:key:z6Mk…B",
           "onBehalfOf": "did:key:z6Mk…User",
           "authority": {"fs": {...}, "http": [...], "mcp": [...]},
           "task": "summarise module X",
           "parent": "sha256:<hash of A's credential>"}}}
```

## What `verify_chain` checks, per hop

| Check | Error code | Threat |
|---|---|---|
| The root issuer is a trusted principal | `untrusted_root` | forged origin of authority |
| `iss` equals the previous `sub` | `issuer_mismatch` | delegating authority one does not hold |
| EdDSA signature by `iss`, `alg` pinned | `bad_signature` | tampering, `alg: none` |
| `parent` equals the hash of the previous credential | `bad_parent` | splicing a credential onto another chain |
| `onBehalfOf` equals the root issuer at every hop | `principal_mismatch` | losing or changing the principal |
| `nbf ≤ now < exp`, and `exp` is not later than the parent's | `expired`, `exp_extends_parent` | out-of-period use |
| Not revoked, `jti` unique, depth ≤ max | `revoked`, `duplicate_jti`, `too_deep` | |
| Authority contained in the parent's | `amplification` | privilege amplification |

Holder binding (`presentation.py`): the leaf subject signs `{aud, nonce, iat, chain hash}`.
The verifier issues single-use nonces. Checks: `not_holder`, `wrong_audience`, `wrong_chain`,
`stale`, `replay`.

## Assumptions and known limits

- **Key custody.** The delegation service holds the agents' private keys, so possession proves
  "the DS acting for this sandbox", not "this sandbox". Binding a key to a running sandbox
  instance is the open identity question (G12; F9 SPIFFE).
- **Lexical filesystem containment.** `/workspace/subtask` counts as inside `/workspace`. This is
  sound only if the image has no symlink that escapes the parent. The OpenShell prover refuses to
  assume this (experiment 01, E4), while the runtime enforces the narrower path (experiment 02, R4).
- **Revocation** is a set passed in by the verifier. There is no distribution mechanism (G15).
- **Containment is checked at verification**, by every verifier, offline. Issuance control (G3)
  comes from the delegation service refusing to sign an amplified credential (F4).
- **The authority grammar is deliberately small.** No partial-segment wildcards, no query
  matching, exact hosts. Anything outside it is rejected at parse time.
