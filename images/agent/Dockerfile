# Agent image: the untrusted workload. Tools only; no credentials, no keys.
# Build from the repository root: docker build -f images/agent/Dockerfile -t poc-agent:f5 .
FROM nvcr.io/nvidia/base/ubuntu:24.04@sha256:d9461f428eea54e553add3a5158a0f245c6e1ea73efc59fff8e98e3d4a38e378
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl git python3 ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /workspace/subtask && chown -R 1000:1000 /workspace
COPY src/agent/replay.py /usr/local/lib/poc/agent.py
USER 1000:1000
WORKDIR /workspace
