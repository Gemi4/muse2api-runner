#!/usr/bin/env bash
# muse2api 本地控制脚本（适用于无 systemd 的云主机 / 沙箱环境）
# 用法: bash muse2api_ctl.sh {start|stop|restart|status|url}
set -u

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT_ROOT="$(cd "$BASE_DIR/.." && pwd)"
VENV="$BASE_DIR/.venv"
PY="$VENV/bin/python"
DATA_DIR="$BASE_DIR/data"
SERVER_LOG="$DATA_DIR/server.log"
SERVER_PID="$DATA_DIR/server.pid"
STATUS_FILE="$PROJECT_ROOT/muse2api_status.txt"
PORT=18610
HOST=0.0.0.0

server_alive() {
  [ -f "$SERVER_PID" ] && kill -0 "$(cat "$SERVER_PID" 2>/dev/null)" 2>/dev/null
}

tunnel_alive() {
  local pidf="$DATA_DIR/tunnel_guard.pid"
  [ -f "$pidf" ] && kill -0 "$(cat "$pidf" 2>/dev/null)" 2>/dev/null \
    && tr '\0' ' ' < "/proc/$(cat "$pidf")/cmdline" 2>/dev/null | grep -q "muse2api_tunnel_guard"
}

start_server() {
  if server_alive; then
    echo "[muse2api] 服务已在运行 (PID $(cat "$SERVER_PID"))"
    return 0
  fi
  mkdir -p "$DATA_DIR"
  cd "$BASE_DIR"
  setsid nohup "$PY" -m uvicorn app:app --host "$HOST" --port "$PORT" >> "$SERVER_LOG" 2>&1 < /dev/null &
  echo $! > "$SERVER_PID"
  for _ in $(seq 1 30); do
    sleep 1
    if curl -fsS -m 2 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
      echo "[muse2api] 已启动: http://127.0.0.1:$PORT (PID $(cat "$SERVER_PID"))"
      return 0
    fi
  done
  echo "[muse2api] 启动超时，请查看 $SERVER_LOG"
  return 1
}

stop_server() {
  if server_alive; then
    kill "$(cat "$SERVER_PID")" 2>/dev/null || true
    sleep 2
    kill -9 "$(cat "$SERVER_PID")" 2>/dev/null || true
    echo "[muse2api] 已停止服务"
  else
    echo "[muse2api] 服务未在运行"
  fi
  rm -f "$SERVER_PID"
  # 清理服务拉起的无头 Chromium
  pkill -f "muse2api-profiles/generate" 2>/dev/null || true
}

start_tunnel() {
  if tunnel_alive; then
    echo "[muse2api] 隧道守护已在运行"
    return 0
  fi
  setsid nohup bash "$BASE_DIR/deploy/local/muse2api_tunnel_guard.sh" > "$DATA_DIR/tunnel_guard.log" 2>&1 < /dev/null &
  echo $! > "$DATA_DIR/tunnel_guard.pid"
  echo "[muse2api] 已启动公网隧道守护 (PID $(cat "$DATA_DIR/tunnel_guard.pid"))"
}

stop_tunnel() {
  local pidf="$DATA_DIR/tunnel_guard.pid"
  if [ -f "$pidf" ]; then
    kill "$(cat "$pidf")" 2>/dev/null || true
    rm -f "$pidf"
  fi
  # 只匹配以 ssh 开头的隧道进程，避免误伤当前 shell
  pkill -f "^ssh -p 443 .*-R0:localhost:$PORT" 2>/dev/null || true
  echo "[muse2api] 已停止公网隧道"
}

show_status() {
  if server_alive && curl -fsS -m 3 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then
    echo "服务: 运行中 (PID $(cat "$SERVER_PID"))  http://127.0.0.1:$PORT"
  else
    echo "服务: 未运行"
  fi
  if tunnel_alive; then
    echo "隧道守护: 运行中"
  else
    echo "隧道守护: 未运行"
  fi
  if [ -f "$STATUS_FILE" ]; then
    echo "---- $STATUS_FILE ----"
    cat "$STATUS_FILE"
  fi
}

case "${1:-status}" in
  start)   start_server; start_tunnel; show_status ;;
  stop)    stop_tunnel; stop_server ;;
  restart) stop_server; start_server ;;
  tunnel)  start_tunnel; show_status ;;
  tunnel-stop) stop_tunnel ;;
  tunnel-restart) stop_tunnel; sleep 2; start_tunnel ;;
  status|url) show_status ;;
  *) echo "用法: $0 {start|stop|restart|status|tunnel|tunnel-stop|tunnel-restart}"; exit 1 ;;
esac