#!/usr/bin/env bash
# 推送留痕的补充探测（pre-commit / pre-push 共用）。
# 调用前需设置 GIT_COMMON（见 writer-lock-lib.sh 的 writer_lock_init）。
# 规则：`git push --no-verify` 不触发 pre-push，push-audit.log 一行都不会有。
# 唯一能在本地事后发现的办法是回看 remote-tracking reflog：
#   「update by push」记录里，新 sha 在 push-audit.log 查不到 = 一次没走 hook 的推送。
# 只警告 + 记一行 WARN，不改变提交/推送行为。
# 边界：显式 URL 推送（git push <url>）不更新 remote-tracking，探测不到（见 docs/pre-commit.md）。

detect_unlogged_pushes() {
  local last audit ref logfile line epoch new short msg
  last="$(sed -n '1p' "$GIT_COMMON/push-audit.last" 2>/dev/null || true)"
  case "$last" in ''|*[!0-9]*) return 0 ;; esac
  audit="$GIT_COMMON/push-audit.log"
  for ref in $(git for-each-ref --format='%(refname)' refs/remotes/ 2>/dev/null); do
    logfile="$GIT_COMMON/logs/$ref"
    [ -f "$logfile" ] || continue
    while IFS= read -r line; do
      case "$line" in *"update by push"*) ;; *) continue ;; esac
      epoch="$(printf '%s' "$line" | awk '{ for (i = 1; i <= NF; i++) if ($i ~ /^[0-9]+$/ && length($i) >= 9) { print $i; exit } }')"
      case "$epoch" in ''|*[!0-9]*) continue ;; esac
      [ "$epoch" -gt "$last" ] || continue
      new="$(printf '%s' "$line" | awk '{print $2}')"
      short="${new:0:7}"
      if [ -f "$audit" ] && grep -q -- "$short" "$audit" 2>/dev/null; then continue; fi
      msg="${line#*$'\t'}"
      printf '⚠ 检测到未留痕的推送：%s -> %s（%s）；疑似 --no-verify 或绕过 pre-push\n' \
        "$ref" "$short" "$msg" >&2
      printf '%s | %s | push-bypass | 未留痕的推送 %s -> %s\n' \
        "$(date '+%Y-%m-%d %H:%M:%S')" "$short" "$ref" "$short" >>"$audit" 2>/dev/null || true
    done <"$logfile"
  done
  return 0
}
