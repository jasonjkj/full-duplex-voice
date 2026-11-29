#!/usr/bin/env bash
# 写者锁（单 worktree 单写者）：纯 shell，无守护进程、无轮询。
#
# 为什么：多个会话共用同一个工作树时，冲突不是「改的文件撞不撞」，而是**同一个 index 互相踩**
# （2026-11-05 本轮真实事故：一个会话的 `git add -A` 把别人已暂存的文件扫进了自己的提交）。
#
# 2026-11-05 门禁加固后的口径（路径/过期判据的单一真源见 scripts/hooks/writer-lock-lib.sh）：
#   - **按 worktree 分锁**：主工作区仍是 `.git/agent-writer.lock`；linked worktree 各自一把
#     `.git/agent-writer.<root-hash>.lock`。两个 worktree 可以同时持锁，同一树内仍互斥。
#   - **TTL 只认锁文件里的 ttl_min**（缺省 120），环境变量 `WRITER_LOCK_TTL_MIN` 不再生效。
#   - **过期 = 超 TTL 且 pid 不存活**：pid 写启动锁的 shell（PPID），长任务不会被静默判死。
#   - 过期抢占与旁路都会写 `<common>/writer-lock.log`。
#
# 用法：
#   bash scripts/ops/writer-lock.sh acquire <session-slug>
#   bash scripts/ops/writer-lock.sh release <session-slug>
#   bash scripts/ops/writer-lock.sh status
#
# 退出码：0 = 成功 / 空闲 / 过期；非 0 = 被别的活跃写者占用、或 release 的 slug 不匹配。
set -u

usage() {
  printf '用法：bash %s <acquire|release|status> [session-slug]\n' "$0" >&2
  printf '  acquire <slug>  获取写者锁；被别的活跃会话占用时非零退出\n' >&2
  printf '  release <slug>  释放写者锁；只有持有者能释放\n' >&2
  printf '  status          查看当前锁（0=空闲/过期，1=他人持有）\n' >&2
}

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { printf '✗ 不在 git 仓库内\n' >&2; exit 1; }
cd "$ROOT" || exit 1

LIB="$ROOT/scripts/hooks/writer-lock-lib.sh"
[ -f "$LIB" ] || { printf '✗ 缺少 %s（写者锁判据真源）\n' "$LIB" >&2; exit 1; }
# shellcheck source=scripts/hooks/writer-lock-lib.sh
. "$LIB"
writer_lock_init || { printf '✗ 解析 worktree / git 公共目录失败\n' >&2; exit 1; }

iso_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# 记录「哪个进程」：优先 PPID（启动本脚本的 shell，长任务期间一直活着），
# PPID 为 0/1（init 或异常环境）时退回自身 pid。
owner_pid() {
  local ppid="${PPID:-0}"
  case "$ppid" in
    ''|0|1) printf '%s' "$$" ;;
    *) printf '%s' "$ppid" ;;
  esac
}

cmd_acquire() {
  local slug="${1:-}" tmp started pid
  [ -n "$slug" ] || { usage; exit 1; }
  if [ -f "$WRITER_LOCK" ]; then
    local cur_slug cur_started cur_pid
    cur_slug="$(writer_lock_field "$WRITER_LOCK" slug)"
    cur_started="$(writer_lock_field "$WRITER_LOCK" started)"
    cur_pid="$(writer_lock_field "$WRITER_LOCK" pid)"
    if [ "$cur_slug" = "$slug" ]; then
      printf '✓ 写者锁已由你持有（%s，开始于 %s）\n' "$slug" "$cur_started"
      return 0
    fi
    if ! writer_lock_expired "$WRITER_LOCK"; then
      printf '✗ 该 worktree 已有另一写者\n' >&2
      printf '  当前树：%s\n' "$WRITER_WORKTREE" >&2
      printf '  另一写者：%s\n' "${cur_slug:-?}" >&2
      printf '  开始于：%s（pid %s，剩余约 %s 分钟）\n' \
        "${cur_started:-?}" "${cur_pid:-?}" "$(writer_lock_remaining_min "$WRITER_LOCK")" >&2
      printf '  建议：排队等 release，或另开 worktree（bash scripts/ops/wt-new.sh new <branch>）\n' >&2
      return 1
    fi
    writer_lock_log "抢占过期锁 slug=${cur_slug:-?} started=${cur_started:-?} pid=${cur_pid:-?} ttl_min=$(writer_lock_ttl_min "$WRITER_LOCK")（pid 不存活或超时）"
    printf '⚠ 发现过期锁（%s，开始于 %s，pid %s 已不存活），按可抢占处理；已记 %s\n' \
      "${cur_slug:-?}" "${cur_started:-?}" "${cur_pid:-?}" "$WRITER_LOG" >&2
  fi
  started="$(iso_now)"
  pid="$(owner_pid)"
  tmp="$(mktemp "$(dirname "$WRITER_LOCK")/.agent-writer.XXXXXX")" || return 1
  printf 'slug=%s\nstarted=%s\npid=%s\nttl_min=%s\nworktree=%s\n' \
    "$slug" "$started" "$pid" "$WRITER_LOCK_TTL_DEFAULT" "$WRITER_WORKTREE" >"$tmp" \
    || { rm -f "$tmp"; return 1; }
  mv -f "$tmp" "$WRITER_LOCK" || { rm -f "$tmp"; return 1; }
  printf '✓ 已获取写者锁：%s（%s，pid %s，TTL %s 分钟，worktree %s）\n' \
    "$slug" "$WRITER_LOCK" "$pid" "$WRITER_LOCK_TTL_DEFAULT" "$WRITER_WORKTREE"
}

cmd_release() {
  local slug="${1:-}"
  [ -n "$slug" ] || { usage; exit 1; }
  if [ ! -f "$WRITER_LOCK" ]; then
    printf '无写者锁，无需释放\n'
    return 0
  fi
  local cur_slug
  cur_slug="$(writer_lock_field "$WRITER_LOCK" slug)"
  if [ "$cur_slug" != "$slug" ]; then
    printf '✗ 拒绝释放：锁由 %s 持有（你声明的是 %s）\n' "${cur_slug:-?}" "$slug" >&2
    return 1
  fi
  rm -f "$WRITER_LOCK"
  printf '✓ 已释放写者锁（%s，worktree %s）\n' "$slug" "$WRITER_WORKTREE"
}

cmd_status() {
  if [ ! -f "$WRITER_LOCK" ]; then
    printf '空闲：当前 worktree（%s）无写者锁（可 acquire）\n' "$WRITER_WORKTREE"
    return 0
  fi
  local cur_slug cur_started cur_pid
  cur_slug="$(writer_lock_field "$WRITER_LOCK" slug)"
  cur_started="$(writer_lock_field "$WRITER_LOCK" started)"
  cur_pid="$(writer_lock_field "$WRITER_LOCK" pid)"
  if writer_lock_expired "$WRITER_LOCK"; then
    printf '过期：%s 开始于 %s（pid %s 不存活），已超 %s 分钟（可抢占）\n' \
      "${cur_slug:-?}" "${cur_started:-?}" "${cur_pid:-?}" "$(writer_lock_ttl_min "$WRITER_LOCK")"
    return 0
  fi
  printf '占用：%s 开始于 %s（pid %s，剩余约 %s 分钟，worktree %s）\n' \
    "${cur_slug:-?}" "${cur_started:-?}" "${cur_pid:-?}" \
    "$(writer_lock_remaining_min "$WRITER_LOCK")" "$WRITER_WORKTREE"
  return 1
}

case "${1:-}" in
  acquire) shift; cmd_acquire "${1:-}" ;;
  release) shift; cmd_release "${1:-}" ;;
  status)  cmd_status ;;
  *)       usage; exit 1 ;;
esac
