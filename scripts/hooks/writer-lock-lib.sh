#!/usr/bin/env bash
# 写者锁的路径与过期判据（单一真源）：pre-commit 与 scripts/ops/writer-lock.sh 共用。
# 调用方保证 cwd 在目标 worktree 内；source 后调用 writer_lock_init。
#
# 三条口径（2026-11-05 门禁加固）：
#   1. 锁按 worktree 分文件：主工作区仍是 <common>/agent-writer.lock（行为不变）；
#      linked worktree 是 <common>/agent-writer.<worktree-root-hash>.lock，互不阻塞。
#   2. TTL 只认锁文件里的 ttl_min（缺省 120），**不读环境变量**——校验者用自己的
#      WRITER_LOCK_TTL_MIN=0 就能把别人刚拿的锁判成过期（2026-11-05 实测）。
#   3. 过期 = 超过 TTL **且** 记录里的 pid 已不存活。pid 写的是启动锁的 shell（PPID），
#      长任务（全量 pytest / Android 冷构建）只要 shell 还活着就不会被静默判死。

WRITER_LOCK_TTL_DEFAULT=120

writer_lock_init() {
  local common root main_wt key
  common="$(cd "$(git rev-parse --git-common-dir 2>/dev/null)" 2>/dev/null && pwd -P)" || return 1
  root="$(cd "$(git rev-parse --show-toplevel 2>/dev/null)" 2>/dev/null && pwd -P)" || return 1
  # worktree list 的第一条永远是主工作区（linked worktree 里同样是这一条）
  main_wt="$(git worktree list --porcelain 2>/dev/null | sed -n 's/^worktree //p' | head -n 1)"
  main_wt="$(cd "${main_wt:-/nonexistent}" 2>/dev/null && pwd -P)" || main_wt=""
  GIT_COMMON="$common"
  WRITER_WORKTREE="$root"
  if [ -n "$main_wt" ] && [ "$root" = "$main_wt" ]; then
    WRITER_KEY="main"
    WRITER_LOCK="$common/agent-writer.lock"
  else
    # 用 worktree 根路径的 hash 做文件名，避免路径里的 / 与空格污染文件名
    key="$(printf '%s' "$root" | git hash-object --stdin 2>/dev/null | cut -c1-12)"
    [ -n "$key" ] || key="wt$RANDOM"
    WRITER_KEY="wt-$key"
    WRITER_LOCK="$common/agent-writer.$key.lock"
  fi
  WRITER_LOG="$common/writer-lock.log"
  return 0
}

writer_lock_field() {  # $1=锁文件 $2=字段名
  sed -n "s/^$2=//p" "$1" 2>/dev/null | head -n 1
}

writer_lock_ttl_min() {  # $1=锁文件；缺失/非数字 → 缺省 120
  local ttl
  ttl="$(writer_lock_field "$1" ttl_min)"
  case "$ttl" in
    ''|*[!0-9]*) ttl="$WRITER_LOCK_TTL_DEFAULT" ;;
  esac
  printf '%s' "$ttl"
}

writer_lock_epoch() {  # ISO(UTC) → epoch，兼容 macOS(BSD date) 与 Linux(GNU date)
  local iso="$1" out
  [ -n "$iso" ] || return 1
  if out="$(date -u -d "$iso" +%s 2>/dev/null)"; then printf '%s\n' "$out"; return 0; fi
  if out="$(date -u -j -f "%Y-%m-%dT%H:%M:%SZ" "$iso" +%s 2>/dev/null)"; then printf '%s\n' "$out"; return 0; fi
  return 1
}

writer_lock_pid_alive() {
  local pid="${1:-}"
  case "$pid" in ''|*[!0-9]*) return 1 ;; esac
  kill -0 "$pid" 2>/dev/null
}

writer_lock_expired() {  # $1=锁文件；0=过期可抢占，1=仍活跃
  local started now ttl pid
  started="$(writer_lock_epoch "$(writer_lock_field "$1" started)")" || return 0
  now="$(date -u +%s)"
  ttl="$(writer_lock_ttl_min "$1")"
  [ $(( now - started )) -ge $(( ttl * 60 )) ] || return 1
  pid="$(writer_lock_field "$1" pid)"
  # TTL 到了但写者进程还活着 → 长任务，不判过期（避免两个写者同时写同一 index）
  writer_lock_pid_alive "$pid" && return 1
  return 0
}

writer_lock_remaining_min() {  # $1=锁文件
  local started now ttl
  started="$(writer_lock_epoch "$(writer_lock_field "$1" started)")" || { printf '?'; return 0; }
  now="$(date -u +%s)"
  ttl="$(writer_lock_ttl_min "$1")"
  printf '%s' $(( ttl - (now - started) / 60 ))
}

writer_lock_log() {  # $1=消息；写 <common>/writer-lock.log（不入库）
  printf '%s | %s | %s\n' \
    "$(date '+%Y-%m-%d %H:%M:%S')" "${WRITER_WORKTREE:-?}" "$1" \
    >>"${WRITER_LOG:-/dev/null}" 2>/dev/null || true
}
