# Pinned versions

Recorded at F0 (2026-11-09).

| Component | Version |
|---|---|
| OpenShell CLI / gateway (.deb) | 0.1.7 |
| openshell-prover (standalone) | 0.1.7 |
| OpenShell Python SDK | 0.1.7 |
| Compute driver | docker |
| Docker Engine | 29.9.3 |
| Default sandbox image | nvcr.io/nvidia/base/ubuntu:24.04 |
| Python (host) | 3.13.12 |
| Host OS / kernel | Debian 13, 6.12.113+deb13-amd64 |

## F0 observations

- Sandbox runs as uid 1000 (`ubuntu`), with no network interfaces visible and no routes.
- A direct TCP connect from the workload returns `Permission denied`.
- The supervisor CA is injected through `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE` and `NODE_EXTRA_CA_CERTS`, so TLS is terminated by the supervisor.
- Egress through the supervisor with an allow rule is tested in F1 with our own image. The base image has no curl or python.
