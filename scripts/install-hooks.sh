#!/usr/bin/env bash
# 幂等安装本地 git hook（不引入 pre-commit 框架、不加依赖）。
#
#   bash scripts/install-hooks.sh          # 装（pre-commit + pre-push + pre-merge-commit）
#   rm .git/hooks/pre-commit .git/hooks/pre-push .git/hooks/pre-merge-commit   # 卸
#
# 说明见 docs/pre-commit.md；逃生门 SKIP_HOOK=1。
set -eu

ROOT="$(git rev-parse --show-toplevel)"
HOOKS_DIR="$(git -C "$ROOT" rev-parse --git-path hooks)"
case "$HOOKS_DIR" in
  /*) ;;
  *) HOOKS_DIR="$ROOT/$HOOKS_DIR" ;;
esac

mkdir -p "$HOOKS_DIR"

for name in pre-commit pre-push pre-merge-commit; do
  SRC="$ROOT/scripts/hooks/$name"
  DST="$HOOKS_DIR/$name"
  [ -f "$SRC" ] || { printf '✗ 找不到 %s\n' "$SRC" >&2; exit 1; }
  if [ -f "$DST" ] && cmp -s "$SRC" "$DST"; then
    printf '已是最新：%s\n' "$DST"
  else
    cp "$SRC" "$DST"
    printf '已安装：%s\n' "$DST"
  fi
  chmod +x "$DST"
done

printf '\n装了什么：\n'
printf '  pre-commit        每次 git commit 前跑 docs/pre-commit.md 里的门禁（按改动面触发）\n'
printf '  pre-push          每次 git push 前向 .git/push-audit.log 追加一行留痕（只记录，不阻断）\n'
printf '  pre-merge-commit  合并提交同样过门禁（git merge 不走 pre-commit），委派给同一份 pre-commit\n'
printf '怎么卸：  rm %s/pre-commit %s/pre-push %s/pre-merge-commit\n' "$HOOKS_DIR" "$HOOKS_DIR" "$HOOKS_DIR"
printf '怎么跳：  SKIP_HOOK=1 git commit -m "..."\n'
printf '怎么验：  bash scripts/hooks/test-gate.sh   （临时 clone 里跑全组反例，必须全绿）\n'
