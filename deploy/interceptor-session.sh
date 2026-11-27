#!/usr/bin/env bash
# Session-only registration of the delegation interceptor with the local
# OpenShell gateway (systemd user service). Nothing survives `down`.
#
#   up [observe|enforce]  start the interceptor, install gateway.toml, restart the gateway
#   mode observe|enforce  restart only the interceptor in another mode
#   down                  remove gateway.toml, restart the gateway, stop the interceptor
#   status
#
# While "up", the gateway refuses to start without the interceptor (fail_closed),
# so run `down` before leaving the machine in normal use.
set -euo pipefail
POC=$(cd "$(dirname "$0")/.." && pwd)
STATE=${POC_STATE:-$HOME/.local/state/poc}
CONF=$HOME/.config/openshell/gateway.toml
SOCK=$STATE/interceptor.sock
PIDF=$STATE/interceptor.pid
MARK="# managed-by: poc/deploy/interceptor-session.sh"

start_interceptor() {
  mkdir -p "$STATE"; chmod 700 "$STATE"
  rm -f "$SOCK"
  POC_INTERCEPTOR_MODE="$1" PYTHONPATH="$POC/src" nohup "$POC/.venv/bin/python" -m ds.interceptor \
    >>"$STATE/interceptor.out" 2>&1 &
  echo $! >"$PIDF"
  for _ in $(seq 50); do [[ -S $SOCK ]] && break; sleep 0.1; done
  [[ -S $SOCK ]] || { echo "interceptor did not start; see $STATE/interceptor.out"; exit 1; }
  echo "$1" >"$STATE/interceptor.mode"
}

stop_interceptor() {
  if [[ -f $PIDF ]]; then kill "$(cat "$PIDF")" 2>/dev/null || true; rm -f "$PIDF"; fi
  rm -f "$SOCK"
}

restart_gateway() {
  systemctl --user restart openshell-gateway
  for _ in $(seq 60); do openshell sandbox list >/dev/null 2>&1 && return 0; sleep 0.5; done
  echo "gateway not answering"; systemctl --user status openshell-gateway --no-pager | tail -5; exit 1
}

case "${1:-status}" in
  up)
    mode=${2:-observe}
    if [[ -e $CONF ]] && ! grep -qF "$MARK" "$CONF"; then
      echo "$CONF exists and is not ours; refusing to overwrite"; exit 1; fi
    stop_interceptor; start_interceptor "$mode"
    { echo "$MARK"; sed "s|@SOCKET@|$SOCK|" "$POC/deploy/gateway.toml.template"
      if [[ ${POC_COMPUTE_DRIVER:-docker} == vm ]]; then  # v3: one microVM per sandbox
        printf '\n[openshell.gateway]\ncompute_driver = "vm"\n\n[openshell.drivers.vm]\n'
        printf 'driver_dir = "/usr/libexec/openshell"\ndefault_image = "nvcr.io/nvidia/base/ubuntu:24.04"\n'
        printf 'vcpus = 2\nmem_mib = 2048\n'
      fi; } >"$CONF"
    openshell-gateway config preflight >/dev/null
    restart_gateway
    echo "interceptor up ($mode); gateway restarted with $CONF" ;;
  mode)
    stop_interceptor; start_interceptor "${2:?observe|enforce}"
    echo "interceptor now in ${2} mode" ;;
  down)
    if [[ -e $CONF ]] && grep -qF "$MARK" "$CONF"; then rm -f "$CONF"; fi
    restart_gateway; stop_interceptor
    echo "interceptor down; gateway back to built-in defaults" ;;
  status)
    echo "config:      $([[ -e $CONF ]] && echo installed || echo absent)"
    echo "interceptor: $([[ -f $PIDF ]] && kill -0 "$(cat "$PIDF")" 2>/dev/null && echo "running ($(cat "$STATE/interceptor.mode"))" || echo stopped)" ;;
  *) echo "usage: $0 up [observe|enforce] | mode observe|enforce | down | status"; exit 2 ;;
esac
