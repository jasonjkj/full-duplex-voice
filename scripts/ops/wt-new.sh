#!/usr/bin/env bash
# 并行写才开 worktree：一条命令建树 / 列树 / 删树。
#
# 依据 `trae-remote-official:superpowers:using-git-worktrees`，按本仓构建成本调整：
#   - skill 默认仓内 `.worktrees/<branch>`，并要求先 `git check-ignore` 确认被忽略。
#     本仓 `.worktrees` / `worktrees` 均不存在且**未被忽略**，故改用**同级目录**
#     `../<repo>-wt/<branch>`（在仓外，无需再往 .gitignore 塞一条并提交）。
#   - skill Step 3 的 `npm install` / `pip install -r requirements.txt` 与本仓不符：
#     本仓用 `npm ci` + `requirements.lock`；此处只软链 `web/node_modules`（存在时），Python 复用主树 venv。
#   - skill 未覆盖 Android：`GRADLE_USER_HOME`（默认 `~/.gradle`）可共享，`android/app/build` 每树独立，
#     冷构建成本翻倍；Android 改动优先串行，不开树。
#
# 用法：
#   bash scripts/ops/wt-new.sh new <branch>
#   bash scripts/ops/wt-new.sh list
#   bash scripts/ops/wt-new.sh remove <branch>
#
# remove 的前置条件：树内 `git status` 干净 + 分支已合入 main；否则只打印、不删。
set -u

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { printf '✗ 不在 git 仓库内\n' >&2; exit 1; }
REPO_NAME="$(basename "$ROOT")"
WT_BASE="${WT_BASE:-$(dirname "$ROOT")/${REPO_NAME}-wt}"

usage() {
  printf '用法：\n' >&2
  printf '  bash scripts/ops/wt-new.sh new <branch>     建树到 %s/<branch> 并建分支\n' "$WT_BASE" >&2
  printf '  bash scripts/ops/wt-new.sh list             列出本仓 worktree\n' >&2
  printf '  bash scripts/ops/wt-new.sh remove <branch>  干净且已合并才删\n' >&2
}

# skill Step 0：已在 linked worktree 内不嵌套创建（submodule 不算 worktree）
in_linked_worktree() {
  local gd gc
  gd="$(cd "$ROOT" && cd "$(git rev-parse --git-dir)" && pwd -P)" || return 1
  gc="$(cd "$ROOT" && cd "$(git rev-parse --git-common-dir)" && pwd -P)" || return 1
  [ "$gd" != "$gc" ] || return 1
  [ -z "$(git rev-parse --show-superproject-working-tree 2>/dev/null)" ]
}

cmd_new() {
  local branch="${1:-}" path
  [ -n "$branch" ] || { usage; exit 1; }
  if in_linked_worktree; then
    printf '✗ 已在 linked worktree 内（%s），不嵌套创建；直接在当前树工作即可\n' "$ROOT" >&2
    exit 1
  fi
  path="$WT_BASE/$branch"
  if [ -e "$path" ]; then
    printf '✗ 路径已存在：%s\n' "$path" >&2
    exit 1
  fi
  if git show-ref --verify --quiet "refs/heads/$branch"; then
    printf '✗ 分支已存在：%s（换一个分支名，或先 list 看已有树）\n' "$branch" >&2
    exit 1
  fi
  mkdir -p "$(dirname "$path")"
  git worktree add "$path" -b "$branch" || exit 1
  if [ -d "$ROOT/web/node_modules" ] && [ ! -e "$path/web/node_modules" ]; then
    if ln -s "$ROOT/web/node_modules" "$path/web/node_modules"; then
      printf '  ✓ 已软链 web/node_modules（注意：npm ci 会替换该目录，跑完需重链）\n'
    fi
  fi
  printf '\n✓ worktree 就绪：%s（分支 %s）\n' "$path" "$branch"
  printf '  在树内验证：\n'
  printf '    cd "%s" && python3 -m pytest -q\n' "$path"
  printf '    cd "%s/web" && npm run build\n' "$path"
  printf '    cd "%s/android" && ./gradlew --offline :app:testDebugUnitTest :app:lintDebug\n' "$path"
  printf '  Gradle：共享 GRADLE_USER_HOME（默认 ~/.gradle）；android/app/build 每树独立。\n'
  printf '  main 只由单一整合者 merge --no-ff 推进；任何会话不得直接向 main 推送。\n'
  printf '  合入并推送后：bash scripts/ops/wt-new.sh remove %s\n' "$branch"
}

cmd_list() {
  git worktree list
  printf '\n本仓并行树目录：%s\n' "$WT_BASE"
}

cmd_remove() {
  local branch="${1:-}" path dirty
  [ -n "$branch" ] || { usage; exit 1; }
  path="$WT_BASE/$branch"
  if [ ! -d "$path" ]; then
    printf '✗ 找不到 worktree：%s\n' "$path" >&2
    exit 1
  fi
  dirty="$(git -C "$path" status --porcelain 2>/dev/null)" || {
    printf '✗ 读不到树状态：%s\n' "$path" >&2
    exit 1
  }
  if [ -n "$dirty" ]; then
    printf '✗ 树内有未提交改动，拒绝删除（先 commit / stash）：%s\n' "$path" >&2
    printf '%s\n' "$dirty" | sed 's/^/    /' >&2
    exit 1
  fi
  if ! git -C "$ROOT" branch --merged main 2>/dev/null | sed 's/^[*+ ]*//' | grep -qx "$branch"; then
    printf '✗ 分支未合入 main，拒绝删除：%s\n' "$branch" >&2
    printf '  先由单一整合者用 merge --no-ff 合入，再删\n' >&2
    exit 1
  fi
  git worktree remove "$path" || exit 1
  if ! git branch -d "$branch" >/dev/null 2>&1; then
    printf '⚠ 树已删除，分支 %s 保留（-d 被拒，需人工确认）\n' "$branch" >&2
  fi
  printf '✓ 已删除 worktree：%s\n' "$path"
}

case "${1:-}" in
  new)    shift; cmd_new "${1:-}" ;;
  list)   cmd_list ;;
  remove) shift; cmd_remove "${1:-}" ;;
  *)      usage; exit 1 ;;
esac
