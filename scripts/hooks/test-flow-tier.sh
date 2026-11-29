#!/usr/bin/env bash
# 轻档判法反例（B2）：直接执行 `.trae/skills/refactor-discipline/SKILL.md` 里的「一行判法」。
#
# 为什么需要：2026-11-05 实测两种静默降档——
#   ① `git mv session/core/turn.py docs/turn.md`：`git diff HEAD --name-only` 默认只报新路径
#      `docs/turn.md`，于是全档改动被判轻档；加 `--no-renames` 才会同时报出旧路径。
#   ② 只在 index 里改、工作树已还原：`git diff HEAD`（比 HEAD 与工作树）输出为空，也判轻档；
#      必须并上 `git diff --cached`（比 HEAD 与 index）。
# 判法写在 SKILL.md 里，本脚本从文档里**提取同一行**执行，避免「文档改了、判法没改」两套真源。
#
# 用法：bash scripts/hooks/test-flow-tier.sh
# 退出码：0 = 全部场景符合预期；1 = 有场景不符。
set -u

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "✗ 不在 git 仓库内" >&2; exit 1; }
SKILL="$ROOT/.trae/skills/refactor-discipline/SKILL.md"
SNIP="$(grep -m1 '^f=\$({' "$SKILL" 2>/dev/null || true)"
if [ -z "$SNIP" ]; then
  echo "✗ 未能从 $SKILL 提取「一行判法」（找不到以 f=\$({ 开头的行）" >&2
  exit 1
fi

STAGE="$(mktemp -d "${TMPDIR:-/tmp}/zhiqiu-flow-tier.XXXXXX")" || { echo "✗ mktemp 失败" >&2; exit 1; }
# shellcheck disable=SC2064
trap 'rm -rf "$STAGE"' EXIT
WORK="$STAGE/repo"
git init --quiet "$WORK" || exit 1
git -C "$WORK" config user.name "test-flow-tier"
git -C "$WORK" config user.email "test-flow-tier@example.invalid"
mkdir -p "$WORK/session/core" "$WORK/docs"
printf 'x\n' >"$WORK/session/core/turn.py"
printf 'd\n' >"$WORK/docs/readme.md"
printf 'm\n' >"$WORK/README.md"
git -C "$WORK" add .
git -C "$WORK" commit --quiet -m seed
BASE="$(git -C "$WORK" rev-parse HEAD)"

PASS=0
FAIL=0
ok()  { PASS=$((PASS + 1)); printf '  ✓ %s\n' "$*"; }
bad() { FAIL=$((FAIL + 1)); printf '  ✗ %s\n' "$*"; }

reset_case() {
  git -C "$WORK" reset --quiet --hard "$BASE"
  git -C "$WORK" clean --quiet -fd
}

# expect <场景名> <期望输出；空字符串＝轻档>
expect() {
  local name="$1" want="$2" got
  got="$(cd "$WORK" && eval "$SNIP")"
  if [ "$got" = "$want" ]; then
    ok "${name} → [${got:-轻档}]"
  else
    bad "${name}：期望 [${want}]，实际 [${got:-空}]"
  fi
  reset_case
}

note() { printf '\n── %s\n' "$*"; }

note "B2 反例①：重命名（session/core → docs）"
git -C "$WORK" mv session/core/turn.py docs/turn.md
expect "git mv session/core/turn.py docs/turn.md" "不在轻档"

note "B2 反例②：只在 index 里改（工作树已还原）"
printf 'y\n' >>"$WORK/session/core/turn.py"
git -C "$WORK" add session/core/turn.py
git -C "$WORK" show "HEAD:session/core/turn.py" >"$WORK/session/core/turn.py"
expect "index 改 session/core/turn.py、工作树还原" "不在轻档"

note "B2 反例③：未跟踪新文件"
printf 'z\n' >"$WORK/session/new_module.py"
expect "未跟踪 session/new_module.py" "不在轻档"

note "B2 对照：docs/protocol 永不进轻档"
mkdir -p "$WORK/docs/protocol"
printf 'p\n' >"$WORK/docs/protocol/voice-ws-v2.yaml"
expect "docs/protocol/voice-ws-v2.yaml" "不在轻档"

note "B2 对照：纯文档改动应判轻档（空输出）"
printf 'more\n' >>"$WORK/docs/readme.md"
printf 'more\n' >>"$WORK/README.md"
expect "docs/readme.md + README.md" ""

printf '\n轻档判法自测结果：%s passed / %s failed\n' "$PASS" "$FAIL"
if [ "$FAIL" -ne 0 ]; then
  printf '✗ 有用例未达预期（轻档判法会静默降档），修好再提交。\n' >&2
  exit 1
fi
printf '✓ 轻档判法反例全部符合预期。\n'
exit 0
