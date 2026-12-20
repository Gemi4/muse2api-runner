#!/usr/bin/env bash
# muse2api 公网隧道守护
# 通过 Pinggy 免费隧道把本机 18610 暴露为 https 地址。
# Pinggy 免费隧道约 60 分钟过期，本脚本会在断开/失联后自动重连，并把最新地址写入状态文件。
set -u

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT_ROOT="$(cd "$BASE_DIR/.." && pwd)"
STATUS_FILE="$PROJECT_ROOT/muse2api_status.txt"
TUNNEL_LOG="$BASE_DIR/data/pinggy_tunnel.log"
PORT=18610

api_key() {
  grep -E '^MUSE2API_KEY=' "$BASE_DIR/.env" 2>/dev/null | head -1 | cut -d= -f2-
}

write_status() {
  local url="$1" key
  key="$(api_key)"
  cat > "$STATUS_FILE" <<EOF
# muse2api 部署状态（自动生成）
更新时间: $(date '+%Y-%m-%d %H:%M:%S %Z')

[管理面板]   $url/admin
[API 地址]   $url/v1
[API Key]    $key
[本机地址]   http://127.0.0.1:$PORT  （仅云主机内部）
[接入方式]   Authorization: Bearer $key

说明:
- 公网地址由 Pinggy 免费隧道提供，约 60 分钟自动重连并更换域名，以本文件最新内容为准。
- 管理面板不要用 ?key=... 打开，直接在页面里粘贴上面的 API Key。
- 当前云主机出口无法直连 muse.ai（返回 503），需要在账号里配置可用的海外代理后再导入 Muse Cookie。
EOF
}

write_status "（隧道建立中）"

while true; do
  : > "$TUNNEL_LOG"
  ssh -p 443 -T \
    -o StrictHostKeyChecking=accept-new \
    -o ServerAliveInterval=30 \
    -o ExitOnForwardFailure=yes \
    -R0:localhost:$PORT free.pinggy.io >> "$TUNNEL_LOG" 2>&1 &
  SSHPID=$!

  URL=""
  for _ in $(seq 1 40); do
    sleep 2
    URL=$(grep -oE 'https://[A-Za-z0-9.-]+\.(run\.pinggy-free\.link|free\.pinggy\.net)' "$TUNNEL_LOG" | grep 'pinggy-free' | head -1)
    [ -z "$URL" ] && URL=$(grep -oE 'https://[A-Za-z0-9.-]+\.(run\.pinggy-free\.link|free\.pinggy\.net)' "$TUNNEL_LOG" | head -1)
    [ -n "$URL" ] && break
    kill -0 "$SSHPID" 2>/dev/null || break
  done

  if [ -z "$URL" ]; then
    # 80 秒内没拿到地址：结束本次 ssh，重来
    kill "$SSHPID" 2>/dev/null || true
  else
    write_status "$URL"
    # 健康看门狗：连续 3 次探测失败则断开重连（ssh 进程假活时也能自愈）
    FAILS=0
    while kill -0 "$SSHPID" 2>/dev/null; do
      sleep 30
      if curl -fsS -m 10 -o /dev/null "$URL/healthz" 2>/dev/null; then
        FAILS=0
      else
        FAILS=$((FAILS + 1))
        if [ "$FAILS" -ge 3 ]; then
          kill "$SSHPID" 2>/dev/null || true
          break
        fi
      fi
    done
  fi

  wait "$SSHPID" 2>/dev/null
  sleep 3
done