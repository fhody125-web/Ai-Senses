#!/usr/bin/env bash
set -u
ROOT="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$ROOT/gateway.pid"
LOGFILE="$ROOT/logs/gateway.log"
mkdir -p "$ROOT/logs"

running() {
  [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null
}

case "${1:-status}" in
  start)
    if running; then
      echo "already running: $(cat "$PIDFILE")"
      exit 0
    fi
    rm -f "$PIDFILE"
    nohup "$ROOT/.venv/bin/python" "$ROOT/gateway.py" >>"$LOGFILE" 2>&1 </dev/null &
    echo $! >"$PIDFILE"
    sleep 1
    if running; then
      echo "started: $(cat "$PIDFILE")"
    else
      echo "failed to start; see $LOGFILE" >&2
      exit 1
    fi
    ;;
  stop)
    if running; then
      pid="$(cat "$PIDFILE")"
      kill "$pid"
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 1
      done
      if kill -0 "$pid" 2>/dev/null; then
        echo "still running: $pid" >&2
        exit 1
      fi
    fi
    rm -f "$PIDFILE"
    echo "stopped"
    ;;
  status)
    if running; then
      echo "running: $(cat "$PIDFILE")"
      curl -fsS --max-time 5 http://127.0.0.1:8780/health
      echo
    else
      echo "stopped"
      exit 1
    fi
    ;;
  *)
    echo "usage: $0 {start|stop|status}" >&2
    exit 2
    ;;
esac
