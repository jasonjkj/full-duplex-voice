#!/usr/bin/env bash
# 仓库卫生守卫（规则单一真源）：本地 pre-commit 与远端 CI 共用本脚本，禁止两边各写一套。
#
# 用法：
#   scripts/hooks/repo-hygiene.sh staged    # 检查暂存文件（pre-commit 用）
#   scripts/hooks/repo-hygiene.sh tracked   # 检查全部已跟踪文件（CI 用）
#
# 规则（口径见 docs/pre-commit.md）：
#   1. 禁止真实本机绝对路径 /Users/<用户名>/ 入库；白名单 .workbuddy/、disabled/
#   2. 禁止单文件 >2MB 入库；白名单 android/dist/*.apk
#   3. 禁止 .env / *.env 入库（密钥只留本机；模板用 .env.example）
#
# 非 ASCII 文件名：git 默认按 core.quotePath 输出 `"session/tests/\344\270\255..."`，
# 那种带引号的路径喂给 `git show ":<path>"` 会解析失败 → 规则静默落空（2026-11-05 实测绕过）。
# 因此**取列表一律用 `-z`（NUL 分隔）**，读循环用 `read -r -d ''`，全程拿到的都是真实路径。
#
# 命中即打印明细并 exit 1；无命中 exit 0；用法/环境/读取错误 exit 2（绝不静默吞掉）。
set -u

MODE="${1:-staged}"
ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "✗ 不在 git 仓库内" >&2; exit 2; }
cd "$ROOT" || exit 2

TMP_DIR="${TMPDIR:-/tmp}"
LIST="$(mktemp "$TMP_DIR/zhiqiu-hygiene-list.XXXXXX")" || { echo "✗ mktemp 失败" >&2; exit 2; }
CONTENT="$(mktemp "$TMP_DIR/zhiqiu-hygiene-content.XXXXXX")" || { rm -f "$LIST"; echo "✗ mktemp 失败" >&2; exit 2; }
ERRTXT="$(mktemp "$TMP_DIR/zhiqiu-hygiene-err.XXXXXX")" || { rm -f "$LIST" "$CONTENT"; echo "✗ mktemp 失败" >&2; exit 2; }
# shellcheck disable=SC2064
trap 'rm -f "$LIST" "$CONTENT" "$ERRTXT"' EXIT

case "$MODE" in
  staged)  git diff --cached --name-only -z --diff-filter=ACMR >"$LIST" || exit 2 ;;
  tracked) git ls-files -z >"$LIST" || exit 2 ;;
  *) echo "✗ 未知模式：$MODE（只支持 staged / tracked）" >&2; exit 2 ;;
esac

ABS_HITS=""
SIZE_HITS=""
ENV_HITS=""
READ_ERRS=""
MAX_BYTES=2000000   # 2MB；现役唯一超限入库文件是 android/dist/*.apk（白名单）

while IFS= read -r -d '' f; do
  [ -z "$f" ] && continue
  case "$f" in
    .workbuddy/*|disabled/*) continue ;;
  esac
  # 密钥文件：`.env` 与 `.env.*`（`.env.local` / `.env.production` / `.env.bak` 等最常见命名）
  # 一律拦截；`.env.example` 是唯一允许入库的模板。
  # 注意：旧实现只匹配「以 .env 结尾」，`.env.local` 这类全部漏拦；内层 `*.env.example`
  # 分支因外层不匹配而不可达，现在按 `*.env|*.env.*` 外层 + `.env.example` 白名单改写。
  case "$f" in
    *.env|*.env.*)
      case "$f" in
        *.env.example) : ;;   # 模板：允许
        *) ENV_HITS="${ENV_HITS}
  $f" ;;
      esac
      ;;
  esac
  # 只认「真的本机路径」形如 /Users/<用户名>/… 或 Windows 的 C:\Users\<用户名>\…；
  # 纯文本提到 /Users/ 这个前缀不算
  if ! git show ":$f" >"$CONTENT" 2>"$ERRTXT"; then
    READ_ERRS="${READ_ERRS}
  $f（$(tr '\n' ' ' <"$ERRTXT")）"
    continue
  fi
  if grep -Eq '/Users/[A-Za-z0-9_.-]+/' "$CONTENT" \
     || grep -Eq '[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9_.-]+[\\/]' "$CONTENT"; then
    ABS_HITS="${ABS_HITS}
  $f"
  fi
done <"$LIST"

while IFS= read -r -d '' f; do
  [ -z "$f" ] && continue
  case "$f" in
    android/dist/*.apk) continue ;;
  esac
  if ! bytes="$(git cat-file -s ":$f" 2>"$ERRTXT")"; then
    READ_ERRS="${READ_ERRS}
  $f（$(tr '\n' ' ' <"$ERRTXT")）"
    continue
  fi
  if [ "$bytes" -gt "$MAX_BYTES" ]; then
    SIZE_HITS="${SIZE_HITS}
  $f ($((bytes / 1024)) KB)"
  fi
done <"$LIST"

if [ -n "$READ_ERRS" ]; then
  printf '✗ 读不到下列文件的对象（不让规则静默落空，按环境错误退出）：%s\n' "$READ_ERRS" >&2
  exit 2
fi
if [ -n "$ENV_HITS" ]; then
  printf '✗ 这些 .env 文件不许入库（密钥只留本机，入库即泄露）：%s\n  规则：.env 与 .env.* 一律拦截；模板请用 .env.example\n' "$ENV_HITS" >&2
  exit 1
fi
if [ -n "$ABS_HITS" ]; then
  printf '✗ 这些文件含本机绝对路径 /Users/，入库会泄露本机信息：%s\n  白名单（既有例外，不追溯）：.workbuddy/、disabled/\n' "$ABS_HITS" >&2
  exit 1
fi
if [ -n "$SIZE_HITS" ]; then
  printf '✗ 文件超过 %s 字节（>2MB 不许入库）：%s\n  白名单：android/dist/*.apk（交付物按 BUILD.md 口径入库）\n' "$MAX_BYTES" "$SIZE_HITS" >&2
  exit 1
fi
exit 0
