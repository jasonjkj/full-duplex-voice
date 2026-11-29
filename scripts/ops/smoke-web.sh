#!/usr/bin/env bash
# 网页端到端烟测：**干净目录**（无编译产物、无 node_modules 实体）→ 构建 → 起服务 → 抓全部模块产物。
#
# 为什么要有：`app/static/*.js` 是编译产物、不入库。干净 clone 后没人跑 build，
# 服务照样能起，但页面白屏 —— 单测和 pytest 都发现不了（复核意见 P1-6）。
#
# 做法：把工作树复制到临时目录，**排除**所有产物与 node_modules（模拟干净 clone），
#       用本仓 node_modules 软链回去（离线可跑），构建 → 起服务 → curl 断言。
#
# 用法：bash scripts/ops/smoke-web.sh        # 退出码 0 = 全绿
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/doubao-smoke.XXXXXX")
PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()')
LOG="$TMP/serve.log"
REPO="$TMP/repo"
PID=""

cleanup() {
  if [ -n "$PID" ]; then
    kill "$PID" 2>/dev/null || true
    wait "$PID" 2>/dev/null || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

echo "→ 干净目录：${REPO}（端口 ${PORT}）"
# 产物名单从 `web/src/*.ts` 推导（与 check-web-build.py 同一份推导），不手写：
# 手写名单漏一个模块时，`/` 仍 200、烟测假绿（2026-11-05 link.js 实测）。
WEB_ARTIFACTS="$(cd "$ROOT" && python3 scripts/ops/check-web-build.py --list --from-src)" \
  || { echo "✗ 推导网页产物名单失败" >&2; exit 1; }
[ -n "$WEB_ARTIFACTS" ] || { echo "✗ 没从 web/src/*.ts 推导出任何网页产物" >&2; exit 1; }
RSYNC_EXCLUDES=""
for n in $WEB_ARTIFACTS; do RSYNC_EXCLUDES="$RSYNC_EXCLUDES --exclude app/static/$n"; done
rsync -a \
  --exclude '.git' --exclude 'node_modules' --exclude '.test-build' \
  --exclude '.local' --exclude '.venv' --exclude '__pycache__' \
  --exclude '*.js.map' \
  $RSYNC_EXCLUDES \
  "$ROOT/" "$REPO/"
ln -s "$ROOT/web/node_modules" "$REPO/web/node_modules"
# 配置里的密钥来自 .local/*.env：只软链（不复制），保持临时目录里没有密钥副本
[ -d "$ROOT/.local" ] && ln -s "$ROOT/.local" "$REPO/.local"

carried=0
for n in $WEB_ARTIFACTS; do
  if [ -e "$REPO/app/static/$n" ]; then carried=1; fi
done
if [ "$carried" = "0" ]; then
  echo "✓ 干净目录里确实没有产物（这正是要验的场景）"
else
  echo "✗ 复制失败：产物被带进来了" >&2; exit 1
fi

echo "→ 构建（npm run build）"
(cd "$REPO/web" && npm run build >/dev/null)

echo "→ 起服务（serve-lan.py，fail-closed 自检也在这一趟里验证）"
(cd "$REPO" && python3 scripts/ops/serve-lan.py --bind 127.0.0.1 --port "$PORT" >"$LOG" 2>&1) &
PID=$!

code="000"
for _ in $(seq 1 40); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --noproxy '*' --max-time 2 \
         "http://127.0.0.1:$PORT/api/health" || true)
  [ "$code" = "200" ] && break
  sleep 0.5
done
if [ "$code" != "200" ]; then
  echo "✗ 服务没起来（/api/health → ${code}）"; cat "$LOG"; exit 1
fi
echo "✓ /api/health → 200"

fail=0
CHECK_PATHS="/"
for n in $WEB_ARTIFACTS; do CHECK_PATHS="$CHECK_PATHS /$n"; done
for path in $CHECK_PATHS; do
  code=$(curl -s -o /dev/null -w '%{http_code}' --noproxy '*' --max-time 5 \
         "http://127.0.0.1:$PORT$path")
  echo "  GET $path → $code"
  [ "$code" = "200" ] || fail=1
done
[ "$fail" = "0" ] || { echo "✗ 有模块没返回 200"; exit 1; }
echo "✓ 烟测通过：${CHECK_PATHS} 全部 200"
