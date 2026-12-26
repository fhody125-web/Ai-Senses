#!/usr/bin/env bash
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$ROOT/omni_server.pid"
LOGFILE="$ROOT/logs/omni_server.log"
mkdir -p "$ROOT/logs"
SERVER=/home/fahad/llama-b11960/rocm/llama-b11960/llama-server
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
case "${1:-status}" in
  start)
    if running; then echo "already running: $(cat "$PIDFILE")"; exit 0; fi
    rm -f "$PIDFILE"
    nohup "$SERVER" -hf LiquidAI/LFM3-Omni-2B-GGUF:Q4_K_M --reasoning off --temp 0 --host "${OMNI_BIND_HOST:-127.0.0.1}" --port 8081 >>"$LOGFILE" 2>&1 </dev/null &
    echo $! >"$PIDFILE"
    sleep 2
    if running; then echo "started: $(cat "$PIDFILE")"; else echo "failed to start; see $LOGFILE" >&2; exit 1; fi
    ;;
  stop)
    if running; then
      pid="$(cat "$PIDFILE")"; kill "$pid"
      for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$pid" 2>/dev/null || break; sleep 1; done
      if kill -0 "$pid" 2>/dev/null; then echo "still running: $pid" >&2; exit 1; fi
    fi
    rm -f "$PIDFILE"; echo "stopped";;
  status)
    if running; then echo "running: $(cat "$PIDFILE")"; curl -fsS --max-time 5 http://127.0.0.1:8081/v1/models >/dev/null && echo "omni server healthy"; else echo "stopped"; exit 1; fi;;
  *) echo "usage: $0 {start|stop|status}" >&2; exit 2;;
esac
