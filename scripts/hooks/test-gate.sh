#!/usr/bin/env bash
# 门禁自测（test-gate）：在临时 clone 里真的跑一遍 pre-commit，断言「该红的必须红、该跑的必须跑」。
#
# 为什么需要：2026-11-05 实测发现，非 ASCII 文件名会被 git 默认的 core.quotePath 包成
# `"session/tests/\344\270\255..."`，导致 pre-commit 的触发面匹配与 repo-hygiene 的路径匹配
# 全部落空——一个含 `assert False` 的中文名测试文件能直接提交成功（HOOK_EXIT=0）。
# 规则本身修好后，必须有一组**可执行**的反例把它钉住，否则同类绕过会再次静默复发。
#
# 用法：bash scripts/hooks/test-gate.sh
# 退出码：0 = 全部用例符合预期；1 = 有用例不符（打印每一组实测输出）。
#
# 覆盖（下列仅为早期样例；**完整清单与编号以本脚本实际输出为准**，本文件不写死用例数）：
#   ① ASCII 正常提交 → 必须绿，且 pytest 真跑了
#   ② 中文名测试文件 + `assert False` → 必须红（此前可绕过）
#   ③ 删除测试文件导致收集条数低于基线 → 必须红
#   ④ 缺 ANDROID_HOME 且暂存了 android 改动 → 必须 blocked + exit 1
#   ⑤ 中文名文档含本机绝对路径 → 必须红（repo-hygiene 看得到非 ASCII 路径）
#   ⑥ 无写者锁提交 → 放行（门槛在并发不在单人）
#   ⑦ 写者锁由别的 slug 持有 → 必须红
#   ⑧ `SKIP_WRITER_LOCK=1` → 放行且必须记 `.git/writer-lock.log`
#   ⑨ 过期锁 → 可被抢占（`writer-lock.sh acquire` 成功并落到新 slug）
#   ⑩ `wt-new.sh` 建树 / 脏树拒删 / 干净后删（临时仓，不碰本仓工作树）
set -u

# 外部导出的门禁开关必须在这里 scrub 掉（C3）：内层用例逐条自己给 env，
# 外层带着 `GATE_FORCE_FULL=1` 跑自测时，若不清理，每个内层提交都会被逼成六面全跑
# （pytest/Android/Web 全上阵）→ 整组用例假红。scrub 之后「用外层变量跑自测」与不带变量等价。
scrub_gate_env() {
  unset GATE_FORCE_FULL GATE_ALLOW_COLLECTOR GATE_SELFTEST_FULL \
        SKIP_HOOK SKIP_WRITER_LOCK DOUBAO_WRITER_SLUG
}
scrub_gate_env

# C3 自测探针：子进程只跑到这里就退出，用来证明「启动路径确实执行过 scrub」。
# 去掉上面那行 scrub_gate_env，探针输出就会变回 `set`，对应用例必红。
if [ "${GATE_SELFTEST_SCRUB_PROBE:-}" = 1 ]; then
  printf 'GATE_FORCE_FULL=%s\n' "${GATE_FORCE_FULL+x}"
  exit 0
fi

ROOT="$(git rev-parse --show-toplevel 2>/dev/null)" || { echo "✗ 不在 git 仓库内" >&2; exit 1; }
cd "$ROOT" || exit 1

SRC_HEAD="$(git rev-parse HEAD)" || { echo "✗ 取不到 HEAD" >&2; exit 1; }
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/zhiqiu-test-gate.XXXXXX")" || { echo "✗ mktemp 失败" >&2; exit 1; }
REPO="$STAGE/repo"
# shellcheck disable=SC2064
trap 'rm -rf "$STAGE"' EXIT

PASS=0
FAIL=0
CASE_N=0

note() { printf '\n── %s\n' "$*"; }
ok()   { PASS=$((PASS + 1)); printf '  ✓ %s\n' "$*"; }
bad()  { FAIL=$((FAIL + 1)); printf '  ✗ %s\n' "$*"; }

# 伪 pytest 的汇总行必须**从基线推导**，不能写死 454（F5）：条数一涨，两条「预期绿」用例
# 会因为伪输出与 passed_min 不一致而假红。参数是基线文件路径。
fake_pytest_stub() {  # fake_pytest_stub <baseline-file> → 打印 __main__.py 内容
  local v
  v="$(fake_passed_value "$1")"
  printf 'print("%s passed in 0.01s")\n' "$v"
}
fake_passed_value() {  # fake_passed_value <baseline-file> → 打印基线条数（无则 1）
  local v
  v="$(sed -n 's/^passed_min=//p' "$1" 2>/dev/null | head -n 1 | tr -cd '0-9')"
  [ -n "$v" ] || v=1
  printf '%s' "$v"
}


show_log() {  # 用例不符时打实测输出，便于定位「到底跑没跑」
  printf '    实测输出（最后 30 行）：\n'
  tail -n 30 "$1" | sed 's/^/    | /'
}

# ---------------------------------------------------------------- 临时 clone
note "准备临时 clone（HEAD=${SRC_HEAD}）"
git clone --no-local --quiet "$ROOT" "$REPO" || { echo "✗ clone 失败" >&2; exit 1; }
git -C "$REPO" cat-file -e "$SRC_HEAD^{commit}" 2>/dev/null \
  || git -C "$REPO" fetch --quiet "$ROOT" "$SRC_HEAD" || { echo "✗ fetch 失败" >&2; exit 1; }
git -C "$REPO" reset --quiet --hard "$SRC_HEAD" || exit 1
git -C "$REPO" config user.name "test-gate"
git -C "$REPO" config user.email "test-gate@example.invalid"

# 覆盖为**当前工作树**里的 hook 版本：测的是待提交的规则，而不是上一个提交里的旧规则。
for f in pre-commit pre-push pre-merge-commit repo-hygiene.sh pytest-baseline.txt \
         android-test-baseline.txt writer-lock-lib.sh gate-audit-lib.sh; do
  cp "$ROOT/scripts/hooks/$f" "$REPO/scripts/hooks/$f" || { echo "✗ 覆盖 $f 失败" >&2; exit 1; }
done
# 写者锁与建树脚本被测：同样覆盖成当前工作树版本（可能尚未提交）
for f in writer-lock.sh wt-new.sh android-report-check.py; do
  cp "$ROOT/scripts/ops/$f" "$REPO/scripts/ops/$f" || { echo "✗ 覆盖 scripts/ops/$f 失败" >&2; exit 1; }
done
# Web 产物名单推导是夹具的同源来源，必须测当前工作树版本（HEAD 里可能还没有 --list）
cp "$ROOT/scripts/ops/check-web-build.py" "$REPO/scripts/ops/check-web-build.py" \
  || { echo "✗ 覆盖 check-web-build.py 失败" >&2; exit 1; }
# 产物忽略规则也要用工作树版本：HEAD 若是逐个模块点名的旧名单，新增产物会变成未跟踪文件。
cp "$ROOT/.gitignore" "$REPO/.gitignore" || { echo "✗ 覆盖 .gitignore 失败" >&2; exit 1; }
cp "$ROOT/scripts/install-hooks.sh" "$REPO/scripts/install-hooks.sh" || { echo "✗ 覆盖 install-hooks.sh 失败" >&2; exit 1; }
# 条数基线必须在**当前 HEAD** 上重算：别的会话加测试后，仓里的旧基线会偏低，
# 用例 ③「删测试跌破基线」就会假绿（本轮实测就是这样翻车的）。
# 2026-11-05 起基线只认「实际通过数」（passed_min），不再认 collected。
PASSED_BASE="$(cd "$REPO" && env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS python3 -m pytest -q 2>/dev/null \
  | grep -Eo '[0-9]+ passed' | tail -n 1 | grep -Eo '[0-9]+')"
if [ -n "$PASSED_BASE" ]; then
  printf '# test-gate 在 HEAD 上重算（实际通过数）\npassed_min=%s\nskipped_max=0\nxfailed_max=0\n' \
    "$PASSED_BASE" >"$REPO/scripts/hooks/pytest-baseline.txt"
  printf '  ✓ 基线按实测通过数重算：%s\n' "$PASSED_BASE"
else
  printf '  ⚠ 实测通过数取不到，沿用仓里的基线文件\n'
fi
git -C "$REPO" add scripts/hooks scripts/install-hooks.sh scripts/ops/writer-lock.sh scripts/ops/wt-new.sh scripts/ops/check-web-build.py scripts/ops/android-report-check.py .gitignore
# hook 文件已提交时（规则改完后）没有 diff，不能强行 commit（会报 nothing to commit 假失败）
if [ -n "$(git -C "$REPO" status --porcelain)" ]; then
  git -C "$REPO" commit --quiet --no-verify -m "test-gate: overlay hooks from working tree" || exit 1
fi
BASE="$(git -C "$REPO" rev-parse HEAD)"

( cd "$REPO" && bash scripts/install-hooks.sh >/dev/null ) || { echo "✗ 安装 hook 失败" >&2; exit 1; }
printf '  ✓ hook 已安装（%s）\n' "$(git -C "$REPO" rev-parse --git-path hooks)/pre-commit"

reset_case() {
  # 用例 26/27 会故意打 assume-unchanged / skip-worktree；这两个标记会让 reset --hard 报
  # "Entry ... not uptodate. Cannot merge." 并留下脏 index，所以复位前先摘标记。
  # 注意：`update-index --no-assume-unchanged --no-skip-worktree` **两个选项一起传时对
  # skip-worktree 无效**（rc=0 但标记仍在，2026-11-05 实测），必须分两次调用。
  git -C "$REPO" ls-files -v 2>/dev/null \
    | awk '{ if ($1 == "h" || $1 == "s" || $1 == "S") { $1=""; sub(/^ /,""); print } }' \
    | while IFS= read -r _p; do
        [ -z "$_p" ] && continue
        git -C "$REPO" update-index --no-assume-unchanged -- "$_p" 2>/dev/null || true
        git -C "$REPO" update-index --no-skip-worktree -- "$_p" 2>/dev/null || true
      done
  # C（2026-11-05 实测）：旧实现 `git reset --hard` 不给失败判定，出现
  # "Could not reset index file to revision …" 后脚本继续，后续用例全在脏 index 上跑，
  # 汇总仍报全绿。复位失败必须立刻停，且复位后断言工作树/暂存区为空。
  if ! git -C "$REPO" reset --quiet --hard "$BASE"; then
    printf '✗ reset_case：git reset --hard %s 失败，后续用例会在脏 index 上执行，立即停止\n' "$BASE" >&2
    exit 1
  fi
  if ! git -C "$REPO" clean --quiet -fd; then
    printf '✗ reset_case：git clean -fd 失败，工作树仍有残留，立即停止\n' >&2
    exit 1
  fi
  local dirty
  dirty="$(git -C "$REPO" status --porcelain 2>/dev/null)" || {
    printf '✗ reset_case：读不到 git status，立即停止\n' >&2
    exit 1
  }
  if [ -n "$dirty" ]; then
    printf '✗ reset_case：复位后仍不干净（后续用例会在脏树上执行），立即停止：\n' >&2
    printf '%s\n' "$dirty" | sed 's/^/    /' >&2
    exit 1
  fi
  # 写者锁在 .git/ 内，reset/clean 不会清；每个用例自带锁状态。
  # writer-lock.log 故意保留：用例 ⑧ 要在提交后回读，不能被 reset 抹掉。
  rm -f "$REPO/.git"/agent-writer*.lock
}

# 在临时 clone 内执行（写者锁脚本按 cwd 找仓库，不能用主仓库的锁）
in_repo() { ( cd "$REPO" && "$@" ); }

# commit_case <名称> <expect: pass|fail> <关键字或空> <命令...>
commit_case() {
  local name="$1" expect="$2" kw="$3"; shift 3
  CASE_N=$((CASE_N + 1))
  local log="$STAGE/case-$CASE_N.log"
  local rc=0
  # 反假绿：expect=fail 只认 exit≠0 时，任何原因的报错都算「拦住」。
  # 强制要求关键字，把「拦住的原因」钉死；没有关键字直接判本用例失败。
  if [ "$expect" = "fail" ] && [ -z "$kw" ]; then
    printf '\n── 用例 %s：%s（期望 fail，但未给关键字）\n' "$CASE_N" "$name"
    bad "fail 用例必须提供关键字（否则任何非零退出都算拦住）"
  fi
  note "用例 ${CASE_N}：${name}（期望 ${expect}${kw:+，输出须含「}${kw}${kw:+」}）"
  "$@" >"$log" 2>&1 || rc=$?
  if [ "$expect" = "pass" ]; then
    if [ "$rc" -eq 0 ]; then ok "退出码 0"; else bad "期望通过，实际 exit=${rc}"; show_log "$log"; fi
  else
    if [ "$rc" -ne 0 ]; then ok "退出码非 0（exit=${rc}）"; else bad "期望被拦，实际 exit=0（绕过成功）"; show_log "$log"; fi
  fi
  if [ -n "$kw" ]; then
    # 反假绿（B3，2026-11-05 实测）：旧写法 grep 任意位置，gradle 自己在缺 SDK 时打印的
    # `ANDROID_HOME` 就能命中预埋关键字，用例④即使 guard 被删也绿。fail 用例的关键字
    # 必须出现在**以 ✗ 开头的那一行**（blocked()/fail() 的专属前缀），且按字面量匹配。
    if [ "$expect" = "fail" ]; then
      if grep '^✗ ' "$log" | grep -qF -- "$kw"; then ok "输出（✗ 行）含「${kw}」"; else bad "以 ✗ 开头的行不含「${kw}」"; show_log "$log"; fi
    elif grep -q -- "$kw" "$log"; then
      ok "输出含「${kw}」"
    else
      bad "输出不含「${kw}」"; show_log "$log"
    fi
  fi
  reset_case
}

# ---------------------------------------------------------------- ① 正常提交该绿
printf 'def test_gate_fixture_ok():\n    assert True\n' >"$REPO/session/tests/test_gate_fixture_ok.py"
# 新增测试必须同步 passed_min（④ 基线漂移会拒绝「实测 > 基线」），这里一起暂存
printf 'passed_min=%s\nskipped_max=0\nxfailed_max=0\n' "$((PASSED_BASE + 1))" \
  >"$REPO/scripts/hooks/pytest-baseline.txt"
git -C "$REPO" add session/tests/test_gate_fixture_ok.py scripts/hooks/pytest-baseline.txt
commit_case "ASCII 正常测试文件" pass "pytest ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: ascii ok"
# 「该跑的必须跑」：pytest 真执行了才算数（skip 成 skipped-by-filter 就不是真跑）
if grep -q 'pytest ran(' "$STAGE/case-1.log"; then
  ok "pytest 真跑了（非 skipped-by-filter）"
else
  bad "pytest 未真跑"
  show_log "$STAGE/case-1.log"
fi

# ---------------------------------------------------------------- ② 中文名 + assert False 必须红
printf 'def test_门禁绕过():\n    assert False\n' >"$REPO/session/tests/test_门禁绕过.py"
git -C "$REPO" add "session/tests/test_门禁绕过.py"
commit_case "中文名测试文件 + assert False" fail "pytest（全量） 未通过" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: non-ascii failing test"

# ---------------------------------------------------------------- ③ 删测试跌破基线必须红
git -C "$REPO" rm --quiet session/tests/test_media_tags.py
commit_case "删除测试文件（条数跌破基线）" fail "低于基线" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: delete tests"

# ---------------------------------------------------------------- ④ 缺 ANDROID_HOME 必须 blocked
FAKE_JDK="$STAGE/fakejdk"
mkdir -p "$FAKE_JDK/bin"
printf '#!/bin/sh\nexit 0\n' >"$FAKE_JDK/bin/java"
chmod +x "$FAKE_JDK/bin/java"
printf 'gate fixture\n' >"$REPO/android/gate-fixture.txt"
git -C "$REPO" add android/gate-fixture.txt
# JAVA_HOME 给一个「存在且可执行」的假 JDK，确保先撞到 ANDROID_HOME 这一条（本机/CI 判定一致）
# 关键字只用 blocked() 会打印的串：`ANDROID_HOME` 会被 gradle 自己的报错命中（B3，2026-11-05 实测）。
commit_case "缺 ANDROID_HOME" fail "被阻断（环境缺失）" \
  env -u SKIP_HOOK -u ANDROID_HOME JAVA_HOME="$FAKE_JDK" git -C "$REPO" commit -m "gate fixture: android without sdk"

# ---------------------------------------------------------------- ⑤ 中文名文档绝对路径必须红
# 注意：路径要**运行时拼**，不能把真实用户名写进本文件（否则卫生守卫会先拦下本脚本）。
printf '# 门禁样例\n\n本机路径 `/Users/%s/workspace/doubao`\n' "$(whoami)" >"$REPO/docs/门禁-绝对路径.md"
git -C "$REPO" add "docs/门禁-绝对路径.md"
commit_case "中文名文档含本机绝对路径" fail "绝对路径" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: abs path in non-ascii doc"

# ---------------------------------------------------------------- ⑥ 无写者锁 → 放行
printf 'gate fixture: 无锁\n' >"$REPO/docs/gate-lock-none.md"
git -C "$REPO" add docs/gate-lock-none.md
commit_case "无写者锁 → 放行" pass "无写者锁" \
  env -u SKIP_HOOK -u SKIP_WRITER_LOCK -u DOUBAO_WRITER_SLUG \
  git -C "$REPO" commit -m "gate fixture: no writer lock"

# ---------------------------------------------------------------- ⑦ 别的 slug 持锁 → 必红
printf 'slug=other-session\nstarted=%s\npid=99999\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  >"$REPO/.git/agent-writer.lock"
printf 'gate fixture: 他锁\n' >"$REPO/docs/gate-lock-other.md"
git -C "$REPO" add docs/gate-lock-other.md
commit_case "别的 slug 持锁 → 提交必红" fail "写者锁由 other-session 持有" \
  env -u SKIP_HOOK -u SKIP_WRITER_LOCK DOUBAO_WRITER_SLUG=mine \
  git -C "$REPO" commit -m "gate fixture: locked by other"

# ---------------------------------------------------------------- ⑧ 旁路必须留痕
printf 'slug=other-session\nstarted=%s\npid=99999\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  >"$REPO/.git/agent-writer.lock"
printf 'gate fixture: 旁路\n' >"$REPO/docs/gate-lock-skip.md"
git -C "$REPO" add docs/gate-lock-skip.md
commit_case "SKIP_WRITER_LOCK=1 → 放行并留痕" pass "跳过写者锁校验" \
  env -u SKIP_HOOK SKIP_WRITER_LOCK=1 DOUBAO_WRITER_SLUG=mine \
  git -C "$REPO" commit -m "gate fixture: skip writer lock"
if grep -q 'SKIP_WRITER_LOCK' "$REPO/.git/writer-lock.log" 2>/dev/null; then
  ok "旁路已记 .git/writer-lock.log"
else
  bad "旁路未留痕（.git/writer-lock.log 缺失或无记录）"
fi

# ---------------------------------------------------------------- ⑨ 过期锁可抢占
OLD_ISO="$(python3 -c 'import datetime; print((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=180)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"
printf 'slug=stale-session\nstarted=%s\npid=99999\n' "$OLD_ISO" >"$REPO/.git/agent-writer.lock"
CASE_N=$((CASE_N + 1))
LOCK_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：过期锁可被抢占（期望 exit 0，锁落到新 slug）"
if in_repo bash scripts/ops/writer-lock.sh acquire fresh-session >"$LOCK_LOG" 2>&1; then
  ok "抢占成功（exit=0）"
else
  bad "抢占失败"
  show_log "$LOCK_LOG"
fi
if grep -q 'slug=fresh-session' "$REPO/.git/agent-writer.lock" 2>/dev/null; then
  ok "锁已落到新 slug"
else
  bad "锁未被抢占（仍是旧 slug）"
  show_log "$LOCK_LOG"
fi
if grep -q '抢占过期锁 slug=stale-session' "$REPO/.git/writer-lock.log" 2>/dev/null; then
  ok "过期抢占已记 writer-lock.log"
else
  bad "过期抢占未留痕（writer-lock.log 无记录）"
fi
reset_case

# ---------------------------------------------------------------- ⑩ wt-new 建树/删除烟测
CASE_N=$((CASE_N + 1))
WTREPO="$STAGE/wtrepo"
WT_PATH="$STAGE/wtrepo-wt/smoke"
WT_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：wt-new 建树 / 脏树拒删 / 干净后删（临时仓）"
git init --quiet "$WTREPO"
git -C "$WTREPO" config user.name "test-gate"
git -C "$WTREPO" config user.email "test-gate@example.invalid"
printf 'seed\n' >"$WTREPO/seed.txt"
git -C "$WTREPO" add seed.txt
git -C "$WTREPO" commit --quiet -m "seed"
git -C "$WTREPO" branch -M main
if ( cd "$WTREPO" && bash "$ROOT/scripts/ops/wt-new.sh" new smoke ) >"$WT_LOG" 2>&1; then
  ok "建树成功"
else
  bad "建树失败"
  show_log "$WT_LOG"
fi
if [ -d "$WT_PATH" ]; then ok "树目录存在"; else bad "树目录缺失"; fi
printf 'dirty\n' >"$WT_PATH/dirty.txt" 2>/dev/null || true
if ( cd "$WTREPO" && bash "$ROOT/scripts/ops/wt-new.sh" remove smoke ) >>"$WT_LOG" 2>&1; then
  bad "脏树竟被删除（应拒绝）"
else
  ok "脏树拒绝删除"
fi
if [ -d "$WT_PATH" ]; then ok "脏树仍在"; else bad "脏树被误删"; fi
# 反假绿：`git worktree remove` 自身就会拒绝脏树，只认 exit≠0 等于在测 git 而不是测脚本。
# 必须点到脚本自己的提示语，才能证明「脏树自检」这一行真的执行了。
if grep -q '树内有未提交改动，拒绝删除' "$WT_LOG"; then
  ok "脏树拒绝理由来自脚本自检（不是 git 兜底）"
else
  bad "输出缺少脚本自检提示（脏树自检可能已被改坏）"
  show_log "$WT_LOG"
fi
rm -f "$WT_PATH/dirty.txt"
if ( cd "$WTREPO" && bash "$ROOT/scripts/ops/wt-new.sh" remove smoke ) >>"$WT_LOG" 2>&1; then
  ok "干净且已合并 → 删除成功"
else
  bad "删除失败"
  show_log "$WT_LOG"
fi
if [ ! -d "$WT_PATH" ]; then ok "树目录已移除"; else bad "树目录残留"; fi

# ---------------------------------------------------------------- ⑪ 暂存红 / 工作树绿（TOCTOU）
reset_case
printf 'def test_gate_toctou():\n    assert False\n' >"$REPO/session/tests/test_gate_toctou.py"
git -C "$REPO" add session/tests/test_gate_toctou.py
printf 'def test_gate_toctou():\n    assert True\n' >"$REPO/session/tests/test_gate_toctou.py"
commit_case "index 是会红的版本 / 工作树已改绿（TOCTOU）" fail "与暂存快照不一致" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: toctou"

# ---------------------------------------------------------------- ⑫ 门禁凭证（tree-sha）
reset_case
printf 'gate fixture: cred\n' >"$REPO/docs/gate-cred.md"
git -C "$REPO" add docs/gate-cred.md
CRED_TREE="$(git -C "$REPO" write-tree)"
commit_case "正常提交写下 tree 凭证" pass "pre-commit 通过" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: cred"
if [ -f "$REPO/.git/gate-pass/$CRED_TREE" ]; then
  ok "凭证已写入 .git/gate-pass/（tree ${CRED_TREE:0:7}…）"
else
  bad "凭证缺失：.git/gate-pass/$CRED_TREE"
fi

reset_case
printf 'gate fixture: bypass\n' >"$REPO/docs/gate-bypass.md"
git -C "$REPO" add docs/gate-bypass.md
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: bypass" || exit 1
BYPASS_TREE="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
if [ -f "$REPO/.git/gate-pass/$BYPASS_TREE" ]; then
  bad "--no-verify 提交竟然有凭证"
else
  ok "--no-verify 提交无凭证（符合预期）"
fi

# 另外两条 git 原生开关：hooksPath 与 GIT_CONFIG_*（连命令行痕迹都没有）
EMPTY_HOOKS="$STAGE/empty-hooks"
mkdir -p "$EMPTY_HOOKS"
printf 'gate fixture: hookspath\n' >"$REPO/docs/gate-bypass-hookspath.md"
git -C "$REPO" add docs/gate-bypass-hookspath.md
git -C "$REPO" -c core.hooksPath="$EMPTY_HOOKS" commit --quiet -m "gate fixture: hooksPath bypass" || exit 1
T="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
if [ -f "$REPO/.git/gate-pass/$T" ]; then bad "core.hooksPath 提交竟然有凭证"; else ok "core.hooksPath 提交无凭证（符合预期）"; fi

printf 'gate fixture: gitconfig\n' >"$REPO/docs/gate-bypass-gitconfig.md"
git -C "$REPO" add docs/gate-bypass-gitconfig.md
GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0="$EMPTY_HOOKS" \
  git -C "$REPO" commit --quiet -m "gate fixture: GIT_CONFIG bypass" || exit 1
T="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
if [ -f "$REPO/.git/gate-pass/$T" ]; then bad "GIT_CONFIG 提交竟然有凭证"; else ok "GIT_CONFIG 提交无凭证（符合预期）"; fi

CASE_N=$((CASE_N + 1))
PUSH_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：pre-push 核对无凭证提交（期望 WARN + 不阻断）"
PUSH_RC=0
( cd "$REPO" && printf 'refs/heads/main %s refs/heads/main %s\n' "$(git -C "$REPO" rev-parse HEAD)" "$BASE" \
    | bash .git/hooks/pre-push origin "https://example.invalid/x.git" ) >"$PUSH_LOG" 2>&1 || PUSH_RC=$?
if [ "$PUSH_RC" -eq 0 ]; then ok "退出码 0（只警告不阻断）"; else bad "pre-push 阻断推送（exit=$PUSH_RC）"; fi
if grep -q '未经 pre-commit 门禁检查' "$PUSH_LOG"; then
  ok "打印了「未经门禁检查」WARN"
else
  bad "pre-push 未提示缺凭证"
  show_log "$PUSH_LOG"
fi
if grep -q '3 笔提交' "$REPO/.git/push-audit.log" 2>/dev/null; then
  ok "push-audit.log 记下 3 笔无凭证提交"
else
  bad "push-audit.log 未记下无凭证提交笔数"
fi
reset_case

# ---------------------------------------------------------------- ⑬ skip 等于删测试
reset_case
for f in session/tests/test_session.py llm/tests/test_llm.py tts/tests/test_tts.py \
         common/tests/test_stream_policy.py session/tests/test_outbound.py; do
  printf '\npytestmark = pytest.mark.skip\n' >>"$REPO/$f"
  git -C "$REPO" add "$f"
done
commit_case "5 个测试文件加 pytestmark=skip（collect 数不变）" fail "pytest 跳过" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: skip"

# ---------------------------------------------------------------- ⑭ 基线漂移
reset_case
printf 'def test_gate_drift_probe():\n    assert True\n' >"$REPO/session/tests/test_gate_drift_probe.py"
git -C "$REPO" add session/tests/test_gate_drift_probe.py
commit_case "新增测试但 passed_min 未同步（基线落后）" fail "落后" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: baseline drift"

# ---------------------------------------------------------------- ⑭-b 基线文件本身必须在 pytest 触发面（M1）
# 实测（2026-11-05 第三轮复核）：只暂存 scripts/hooks/pytest-baseline.txt 时 PY_CHANGED=0，
# 触发面不含它 → pytest 一条不跑（scope: pytest:skipped-by-filter）。两笔法因此成立：
# ① 只降基线（绿）→ ② 再删同量测试（pytest 跑了，passed 与已降基线相等，仍绿）。
reset_case
printf 'passed_min=%s\nskipped_max=0\nxfailed_max=0\n' "$((PASSED_BASE - 3))" \
  >"$REPO/scripts/hooks/pytest-baseline.txt"
git -C "$REPO" add scripts/hooks/pytest-baseline.txt
commit_case "只暂存基线下调（不删测试）→ 必须红（基线落后）" fail "落后" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: lower baseline only"
reset_case
# 正向：基线改成与实测相等的值（这里用等值 + 一行无数字的维护注释，保证有 diff 可暂存）
printf '# 维护性注释\npassed_min=%s\nskipped_max=0\nxfailed_max=0\n' "$PASSED_BASE" \
  >"$REPO/scripts/hooks/pytest-baseline.txt"
git -C "$REPO" add scripts/hooks/pytest-baseline.txt
commit_case "基线改成与实测相等的值（正常维护）→ 必须绿且 pytest 真跑" pass "pytest ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: baseline equals measured"

# ---------------------------------------------------------------- ⑮ TTL 环境变量不能抢活锁
reset_case
printf 'slug=other-session\nstarted=%s\npid=%s\nttl_min=120\n' \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" >"$REPO/.git/agent-writer.lock"
printf 'gate fixture: ttl env\n' >"$REPO/docs/gate-ttl-env.md"
git -C "$REPO" add docs/gate-ttl-env.md
commit_case "校验者 WRITER_LOCK_TTL_MIN=0 不能把别人的活锁判过期" fail "写者锁由 other-session 持有" \
  env -u SKIP_HOOK -u SKIP_WRITER_LOCK WRITER_LOCK_TTL_MIN=0 DOUBAO_WRITER_SLUG=mine \
  git -C "$REPO" commit -m "gate fixture: ttl env attack"

# ---------------------------------------------------------------- ⑯ pid 存活的长任务不能被判死
reset_case
OLD_ISO="$(python3 -c 'import datetime; print((datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=180)).strftime("%Y-%m-%dT%H:%M:%SZ"))')"
printf 'slug=live-session\nstarted=%s\npid=%s\n' "$OLD_ISO" "$$" >"$REPO/.git/agent-writer.lock"
CASE_N=$((CASE_N + 1))
LIVE_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：超 TTL 但 pid 仍存活 → 不可以过期处理"
if in_repo bash scripts/ops/writer-lock.sh status >"$LIVE_LOG" 2>&1; then
  bad "把存活的长任务判成过期（可被抢占）"
else
  ok "status 判定为占用（exit≠0）"
fi
if grep -q '占用' "$LIVE_LOG"; then ok "status 输出「占用」"; else bad "status 未输出「占用」"; show_log "$LIVE_LOG"; fi
if in_repo bash scripts/ops/writer-lock.sh acquire intruder >>"$LIVE_LOG" 2>&1; then
  bad "存活锁竟被抢占"
else
  ok "存活锁不可抢占"
fi
reset_case

# ---------------------------------------------------------------- ⑰ 按 worktree 分锁
reset_case
WT1="$STAGE/gate-wt1"
WT2="$STAGE/gate-wt2"
CASE_N=$((CASE_N + 1))
WT_LOCK_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：两个 worktree 同时持锁 / 同一树内第二个被拒 / 主工作区行为不变"
git -C "$REPO" worktree add --quiet -b gate-wt1 "$WT1" "$BASE" 2>>"$WT_LOCK_LOG" || bad "创建 worktree1 失败"
git -C "$REPO" worktree add --quiet -b gate-wt2 "$WT2" "$BASE" 2>>"$WT_LOCK_LOG" || bad "创建 worktree2 失败"
if ( cd "$WT1" && bash scripts/ops/writer-lock.sh acquire wt1-writer ) >>"$WT_LOCK_LOG" 2>&1; then
  ok "worktree1 持锁成功"
else
  bad "worktree1 持锁失败"
fi
if ( cd "$WT2" && bash scripts/ops/writer-lock.sh acquire wt2-writer ) >>"$WT_LOCK_LOG" 2>&1; then
  ok "worktree2 同时持锁成功（未被worktree1阻塞）"
else
  bad "worktree2 被 worktree1 的锁阻塞（锁未按 worktree 拆分）"
fi
if ( cd "$WT1" && bash scripts/ops/writer-lock.sh acquire intruder ) >>"$WT_LOCK_LOG" 2>&1; then
  bad "同一 worktree 内第二个写者竟然拿到锁"
else
  ok "同一 worktree 内第二个写者被拒"
fi
if ( cd "$REPO" && bash scripts/ops/writer-lock.sh acquire main-writer ) >>"$WT_LOCK_LOG" 2>&1; then
  ok "主工作区仍可独立持锁"
else
  bad "主工作区持锁行为被改坏（被 linked worktree 阻塞）"
fi
if [ -f "$REPO/.git/agent-writer.lock" ]; then
  ok "主工作区仍用 .git/agent-writer.lock"
else
  bad "主工作区锁路径变了（行为应保持不变）"
fi
LOCK_N="$(ls "$REPO/.git"/agent-writer*.lock 2>/dev/null | wc -l | tr -d ' ')"
if [ "$LOCK_N" = "3" ]; then
  ok "三把独立锁（主 + 两个 worktree）"
else
  bad "锁文件数量=${LOCK_N}（期望 3）"
fi
# pre-commit 也必须按 worktree 找锁：worktree1 的持有者提交应通过（主工作区锁不该拦它）
printf 'gate fixture: wt commit\n' >"$WT1/docs/gate-wt-commit.md"
git -C "$WT1" add docs/gate-wt-commit.md
if ( cd "$WT1" && env -u SKIP_HOOK -u SKIP_WRITER_LOCK DOUBAO_WRITER_SLUG=wt1-writer \
      git commit -m "gate fixture: wt1 commit" ) >>"$WT_LOCK_LOG" 2>&1; then
  ok "worktree1 持有者提交通过（pre-commit 找到了该树自己的锁）"
else
  bad "worktree1 持有者提交被拦（pre-commit 仍在用共享锁）"
  show_log "$WT_LOCK_LOG"
fi
git -C "$REPO" worktree remove --force "$WT1" >/dev/null 2>&1 || true
git -C "$REPO" worktree remove --force "$WT2" >/dev/null 2>&1 || true
git -C "$REPO" branch -D gate-wt1 gate-wt2 >/dev/null 2>&1 || true
reset_case

# ---------------------------------------------------------------- ⑱ 2MB 上限必须有反例
reset_case
head -c 2100000 /dev/zero >"$REPO/docs/gate-big-2mb.payload"
git -C "$REPO" add docs/gate-big-2mb.payload
commit_case "暂存 2.1MB 文件 → 必须红" fail "2MB" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: big blob"

# ---------------------------------------------------------------- ⑲ Web 触发面：只改 app/static/voice.html
# 铺 Web 产物桩：名单**从 check-web-build.py 同源推导**，不许手写。
# 手写名单会在任何分支新增 `web/src/*.ts`（如 media.ts）时让本用例假红（2026-11-05 e3edb45 实测）。
# 用法：stage_web_artifacts <repo> → stdout 每行一个产物名；推导为空时非零退出。
stage_web_artifacts() {
  local repo="$1" names n
  names="$(cd "$repo" && python3 scripts/ops/check-web-build.py --list)" || return 1
  [ -n "$names" ] || return 1
  mkdir -p "$repo/app/static"
  for n in $names; do
    printf '// gate fixture stub\n' >"$repo/app/static/$n" || return 1
  done
  printf '%s\n' "$names"
}

# ---------------------------------------------------------------- 假 gradlew（C5 起夹具口径变了）
# 修 C5 之前：退出码 0 就算 Android 面通过，假 gradlew 写个 `exit 0` 就够。
# 修 C5 之后：门禁会读 JVM 单测报告与 lint 报告，假 gradlew 必须按模式产出**真报告**，
# 否则「预期绿」用例会因缺报告假红。模式：
#   ok           单测 tests=基线 failures=0；lint 0 个 Error
#   unit-fail    单测 tests=基线 failures=2（退出码仍是 0，模拟 ignoreFailures）
#   unit-missing 什么都不写（模拟 testOptions.enabled=false / 任务被 exclude）
#   lint-error   lint 报告里有 severity=Error（退出码仍是 0，模拟 abortOnError=false）
write_fake_gradlew() {  # write_fake_gradlew <repo> <mode>
  local repo="$1" mode="$2" min
  min="$(sed -n 's/^tests_min=//p' "$repo/scripts/hooks/android-test-baseline.txt" 2>/dev/null \
    | head -n 1 | tr -cd '0-9')"
  [ -n "$min" ] || min=1
  {
    printf '#!/bin/sh\n'
    printf '# gate fixture gradlew（mode=%s）\n' "$mode"
    printf 'mode=%s\n' "$mode"
    printf 'min=%s\n' "$min"
    cat <<'SH'
for a in "$@"; do
  case "$a" in
    *testDebugUnitTest)
      [ "$mode" = unit-missing ] && continue
      mkdir -p app/build/test-results/testDebugUnitTest
      f=0
      [ "$mode" = unit-fail ] && f=2
      printf '<?xml version="1.0"?><testsuite name="fake" tests="%s" failures="%s" errors="0"></testsuite>\n' \
        "$min" "$f" > app/build/test-results/testDebugUnitTest/TEST-fake.xml ;;
    *lintDebug)
      mkdir -p app/build/reports
      sev=Warning
      [ "$mode" = lint-error ] && sev=Error
      printf '<?xml version="1.0"?><issues><issue id="Fake" severity="%s" message="fixture"/></issues>\n' \
        "$sev" > app/build/reports/lint-results-debug.xml ;;
  esac
done
exit 0
SH
  } >"$repo/android/gradlew"
  chmod +x "$repo/android/gradlew"
}

reset_case
mkdir -p "$REPO/web/node_modules/.bin" "$STAGE/fakebin"
printf '#!/bin/sh\nexit 0\n' >"$REPO/web/node_modules/.bin/tsc"
chmod +x "$REPO/web/node_modules/.bin/tsc"
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakebin/node"
chmod +x "$STAGE/fakebin/node"
stage_web_artifacts "$REPO" >/dev/null || bad "Web 产物桩铺失败（check-web-build.py --list 未给出名单）"
printf '\n<!-- gate-trigger-probe -->\n' >>"$REPO/app/static/voice.html"
git -C "$REPO" add app/static/voice.html
commit_case "只改 app/static/voice.html → Web 测试/产物必须真跑" pass "Web 产物 ran(" \
  env -u SKIP_HOOK PATH="$STAGE/fakebin:$PATH" git -C "$REPO" commit -m "gate fixture: web trigger"

# ---------------------------------------------------------------- ⑳(b) Web 产物名单必须与推导同源
# 反例：夹具若回到手写名单，`web/src` 新增一个模块就会假红。这里加第 6 个源文件，
# 产物桩由推导铺；推导一退回手写名单，本用例必须红且点名缺的是哪个产物（不能只靠非零退出）。
reset_case
mkdir -p "$REPO/web/node_modules/.bin" "$STAGE/fakebin"
printf '#!/bin/sh\nexit 0\n' >"$REPO/web/node_modules/.bin/tsc"
chmod +x "$REPO/web/node_modules/.bin/tsc"
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakebin/node"
chmod +x "$STAGE/fakebin/node"
printf '// gate fixture: probe module\nexport const probe = 1;\n' >"$REPO/web/src/probe_new.ts"
git -C "$REPO" add web/src/probe_new.ts
CASE_N=$((CASE_N + 1))
PROBE_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：新增 web/src 模块后，Web 产物夹具必须同源覆盖（不靠手写名单）"
PROBE_NAMES="$(stage_web_artifacts "$REPO")" || PROBE_NAMES=""
if printf '%s\n' "$PROBE_NAMES" | grep -qx 'probe_new.js'; then
  ok "推导名单含 probe_new.js（新增 web/src 自动进入夹具）"
else
  bad "推导名单不含 probe_new.js（夹具仍是手写名单，新增 web/src 会假红）"
fi
if [ -f "$REPO/app/static/probe_new.js" ]; then
  ok "已按推导铺出 app/static/probe_new.js 产物桩"
else
  bad "缺 app/static/probe_new.js 产物桩（名单未与 web/src 同源）"
fi
if ( cd "$REPO" && env -u SKIP_HOOK PATH="$STAGE/fakebin:$PATH" \
      git commit -m "gate fixture: web artifact list" ) >"$PROBE_LOG" 2>&1; then
  ok "退出码 0（新增模块未让门禁假红）"
else
  bad "提交被拦：新增 web/src 模块导致假红"
  show_log "$PROBE_LOG"
fi
if grep -q 'Web 产物 ran(' "$PROBE_LOG"; then
  ok "输出含「Web 产物 ran(」（产物校验真跑）"
else
  bad "Web 产物校验没真跑"; show_log "$PROBE_LOG"
fi
reset_case

# ---------------------------------------------------------------- ⑳ 协议触发面：只改 docs/protocol/*.yaml
reset_case
printf '\n# gate-trigger-probe\n' >>"$REPO/docs/protocol/voice-ws-v1.yaml"
git -C "$REPO" add docs/protocol/voice-ws-v1.yaml
commit_case "只改 docs/protocol/*.yaml → protocol-check 必须真跑" pass "协议 ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: protocol trigger"

# ---------------------------------------------------------------- ㉑ 未跟踪文件能左右检查结论
reset_case
printf 'def test_gate_untracked_bypass():\n    assert False\n' >"$REPO/session/tests/test_gate_untracked_bypass.py"
git -C "$REPO" add session/tests/test_gate_untracked_bypass.py
cat >"$REPO/session/tests/conftest.py" <<'PY'
def pytest_collection_modifyitems(items):
    items[:] = [i for i in items if "test_gate_untracked_bypass" not in i.nodeid]
PY
commit_case "未跟踪 conftest.py 把 staged 失败测试 deselect → 必须红" fail "未跟踪文件" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: untracked conftest"

# ---------------------------------------------------------------- ㉒ SKIP_HOOK 留痕要能归到本次提交
reset_case
printf 'gate fixture: skip hook\n' >"$REPO/docs/gate-skip-hook.md"
git -C "$REPO" add docs/gate-skip-hook.md
CASE_N=$((CASE_N + 1))
SKIP_HOOK_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：SKIP_HOOK=1 留痕记 tree-sha（不是上一笔 HEAD）"
if ( cd "$REPO" && SKIP_HOOK=1 git commit -m "gate fixture: skip hook" ) >"$SKIP_HOOK_LOG" 2>&1; then
  ok "SKIP_HOOK 提交完成"
else
  bad "SKIP_HOOK 提交失败"
  show_log "$SKIP_HOOK_LOG"
fi
NEW_TREE="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
if grep -q "tree=$NEW_TREE" "$REPO/.git/skip-hook.log" 2>/dev/null; then
  ok "留痕 tree 与本次提交一致（${NEW_TREE:0:7}…）"
else
  bad "留痕 tree 对不上本次提交（记成了上一笔？）"
fi
reset_case

# ---------------------------------------------------------------- ㉓ push --no-verify 的事后发现
reset_case
REMOTE_BARE="$STAGE/gate-remote.git"
git init --bare --quiet "$REMOTE_BARE"
git -C "$REPO" remote set-url origin "file://$REMOTE_BARE"
printf '1\n' >"$REPO/.git/push-audit.last"   # 上次留痕“很久以前”
# 制造一次真实的「提交 + 推送」双旁路：远程 ref 从无到有，reflog 才会记 update by push
printf 'gate fixture: bypassed commit\n' >"$REPO/docs/gate-bypass-push.md"
git -C "$REPO" add docs/gate-bypass-push.md
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: bypassed commit" || exit 1
git -C "$REPO" push --quiet --no-verify origin HEAD:main || bad "setup push --no-verify 失败"
printf 'gate fixture: detect bypass\n' >"$REPO/docs/gate-detect-bypass.md"
git -C "$REPO" add docs/gate-detect-bypass.md
commit_case "push --no-verify 后的下一次提交 → 必须点名「未留痕的推送」" pass "未留痕的推送" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: detect bypass"
if grep -q 'push-bypass' "$REPO/.git/push-audit.log" 2>/dev/null; then
  ok "push-audit.log 记下 push-bypass"
else
  bad "push-audit.log 未记 push-bypass"
fi

# ---------------------------------------------------------------- ㉔ 缺 writer-lock-lib.sh（A1）
# 实测（2026-11-05）：旧 fallback 只赋变量、不定义函数 → 撞到 `writer_lock_field: command not found`
# → ERR trap 当成「脚本自身异常」exit 0，2.1MB 大文件照样提交成功。
A1_REPO="$STAGE/a1-repo"
CASE_N=$((CASE_N + 1))
A1_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：缺 writer-lock-lib.sh + 有锁 + 暂存 2.1MB → 必须 fail-closed（不得 exit 0）"
rm -rf "$A1_REPO"
git init --quiet "$A1_REPO" || exit 1
git -C "$A1_REPO" config user.name "test-gate-a1"
git -C "$A1_REPO" config user.email "test-gate-a1@example.invalid"
printf 'seed\n' >"$A1_REPO/seed.txt"
git -C "$A1_REPO" add seed.txt
git -C "$A1_REPO" commit --quiet -m seed || exit 1
mkdir -p "$A1_REPO/.git/hooks"
cp "$ROOT/scripts/hooks/pre-commit" "$A1_REPO/.git/hooks/pre-commit" || exit 1
chmod +x "$A1_REPO/.git/hooks/pre-commit"
# 只缺 writer-lock-lib.sh：gate-audit-lib.sh 一并放进去，确保先撞到本用例要证明的那条 fail-closed
mkdir -p "$A1_REPO/scripts/hooks"
cp "$ROOT/scripts/hooks/gate-audit-lib.sh" "$A1_REPO/scripts/hooks/" || exit 1
printf 'slug=other\ntll_min=120\n' >"$A1_REPO/.git/agent-writer.lock"
head -c 2100000 /dev/zero >"$A1_REPO/big.payload"
git -C "$A1_REPO" add big.payload
A1_RC=0
( cd "$A1_REPO" && bash .git/hooks/pre-commit ) >"$A1_LOG" 2>&1 || A1_RC=$?
if [ "$A1_RC" -eq 0 ]; then
  bad "缺库时门禁静默放行（exit=0，2MB 守卫失效）"
  show_log "$A1_LOG"
else
  ok "exit=${A1_RC}（拒绝提交）"
fi
if grep '^✗ ' "$A1_LOG" | grep -qF 'writer-lock-lib.sh'; then
  ok "以 ✗ 行点名缺 writer-lock-lib.sh"
else
  bad "没有点名缺库（或被当成脚本自身异常）"
  show_log "$A1_LOG"
fi

# ---------------------------------------------------------------- ㉕ assume-unchanged 致盲（A2）
# 实测（2026-11-05）：index 放 assert False → 工作树改回绿 → assume-unchanged → 门禁全绿，
# 却按红 index 的 tree 写凭证，pre-push 一声不响。
reset_case
A2_F="session/tests/test_media_tags.py"
printf '\ndef test_gate_assume_probe():\n    assert False\n' >>"$REPO/$A2_F"
git -C "$REPO" add "$A2_F"
git -C "$REPO" show "HEAD:$A2_F" >"$REPO/$A2_F"
git -C "$REPO" update-index --assume-unchanged "$A2_F"
commit_case "index 红 + assume-unchanged（工作树绿）→ 必须红" fail "assume-unchanged" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: assume-unchanged"
git -C "$REPO" update-index --no-assume-unchanged "$A2_F" 2>/dev/null || true
reset_case

# ---------------------------------------------------------------- ㉖ skip-worktree 致盲（A2）
reset_case
printf '\ndef test_gate_skipwt_probe():\n    assert False\n' >>"$REPO/$A2_F"
git -C "$REPO" add "$A2_F"
git -C "$REPO" show "HEAD:$A2_F" >"$REPO/$A2_F"
git -C "$REPO" update-index --skip-worktree "$A2_F"
commit_case "index 红 + skip-worktree（工作树绿）→ 必须红" fail "skip-worktree" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: skip-worktree"
git -C "$REPO" update-index --no-skip-worktree "$A2_F" 2>/dev/null || true
reset_case

# ---------------------------------------------------------------- ㉗ PYTEST_ADDOPTS 不得影响判定（B1）
# 实测（2026-11-05）：`PYTEST_ADDOPTS=-qq` 抹掉汇总行 → 旧实现 warn「读不到 passed」后放行，136 条 skip 入库。
reset_case
for f in session/tests/test_session.py llm/tests/test_llm.py tts/tests/test_tts.py \
         common/tests/test_stream_policy.py session/tests/test_outbound.py; do
  printf '\npytestmark = pytest.mark.skip\n' >>"$REPO/$f"
  git -C "$REPO" add "$f"
done
commit_case "PYTEST_ADDOPTS=-qq + 5 文件 skip → 必须红（pytest 环境须隔离）" fail "pytest 跳过" \
  env -u SKIP_HOOK PYTEST_ADDOPTS=-qq git -C "$REPO" commit -m "gate fixture: addopts skip"

# ---------------------------------------------------------------- ㉘ 只改 config.yaml 必须真跑 pytest（B4）
reset_case
printf '\n# gate-trigger-probe: config.yaml\n' >>"$REPO/config.yaml"
git -C "$REPO" add config.yaml
commit_case "只改 config.yaml（含档位节）→ pytest 必须真跑" pass "pytest ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: config trigger"

# ---------------------------------------------------------------- ㉙ 重放老 tree 的旧凭证必须被点名（B5）
reset_case
printf 'gate fixture: old credential tree\n' >"$REPO/docs/gate-old-cred.md"
git -C "$REPO" add docs/gate-old-cred.md
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: old credential tree" || exit 1
OLD_TREE="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
mkdir -p "$REPO/.git/gate-pass"
# 老格式凭证：有 scope、但没有 hook_version（规则变更后不能再被信任）
printf 'time=2026-01-01 00:00:00\nepoch=1\nslug=old\ntree=%s\nstaged=1\nscope=hygiene:ran pytest:ran(9s)\n' \
  "$OLD_TREE" >"$REPO/.git/gate-pass/$OLD_TREE"
CASE_N=$((CASE_N + 1))
OLD_CRED_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：重放老 tree（旧凭证无 hook_version）→ pre-push 必须点名不可信"
OLD_CRED_RC=0
( cd "$REPO" && printf 'refs/heads/main %s refs/heads/main %s\n' "$(git rev-parse HEAD)" "$BASE" \
    | bash .git/hooks/pre-push origin "https://example.invalid/x.git" ) >"$OLD_CRED_LOG" 2>&1 || OLD_CRED_RC=$?
if [ "$OLD_CRED_RC" -eq 0 ]; then ok "退出码 0（只警告不阻断）"; else bad "pre-push 阻断推送（exit=$OLD_CRED_RC）"; fi
if grep -q '凭证不可信' "$OLD_CRED_LOG" && grep -q 'hook_version' "$OLD_CRED_LOG"; then
  ok "点名「凭证不可信」且指出 hook_version 不一致"
else
  bad "旧凭证被当成有效（重放老 tree 静默通过）"
  show_log "$OLD_CRED_LOG"
fi
reset_case

# ---------------------------------------------------------------- ㉚ 写者锁 slug= 为空必须 fail-closed（C3）
# 实测（2026-11-05）：锁里 `slug=` 为空 + 环境未设 slug → 两边都空被判「一致」→ EXIT=0。
reset_case
printf 'slug=\nstarted=%s\npid=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" >"$REPO/.git/agent-writer.lock"
printf 'gate fixture: empty slug\n' >"$REPO/docs/gate-empty-slug.md"
git -C "$REPO" add docs/gate-empty-slug.md
commit_case "写者锁 slug= 为空 + 环境未设 slug → 必须 fail-closed" fail "缺少 slug" \
  env -u SKIP_HOOK -u SKIP_WRITER_LOCK -u DOUBAO_WRITER_SLUG git -C "$REPO" commit -m "gate fixture: empty slug"

# ---------------------------------------------------------------- ㉛ Windows 本机路径也要拦（卫生守卫）
reset_case
printf '# 门禁样例\n\n本机路径 `%s:\\Users\\%s\\workspace\\doubao`\n' "C" "$(whoami)" >"$REPO/docs/gate-win-path.md"
git -C "$REPO" add docs/gate-win-path.md
commit_case "文档含 Windows 本机绝对路径 → 必须红" fail "绝对路径" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: windows absolute path"

# ---------------------------------------------------------------- ㉜ 轻档判法反例（B2）
CASE_N=$((CASE_N + 1))
FLOW_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：轻档判法（重命名 / 只在 index 改 / 未跟踪）不得误判轻档"
if ( cd "$ROOT" && bash scripts/hooks/test-flow-tier.sh ) >"$FLOW_LOG" 2>&1; then
  ok "轻档判法反例全部符合预期"
else
  bad "轻档判法把全档改动判成轻档"
  show_log "$FLOW_LOG"
fi

# ---------------------------------------------------------------- ㉝ 只改 session/*.py 必须触发协议检查（盲区）
# 复核 2026-11-05：快照面与 protocol-check.py 都扫 gateway/session，但触发名单没有它们，
# 改服务端事件名时协议检查一次都不跑。本用例专门钉住这个盲区。
reset_case
printf '\n# gate fixture: session protocol trigger\n' >>"$REPO/session/core/session.py"
git -C "$REPO" add session/core/session.py
commit_case "只改 session/*.py → 协议检查必须真跑" pass "协议 ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: session protocol trigger"

# ---------------------------------------------------------------- ㉞ protocol-check 变异自测必须可执行（入口缺失）
# 复核 2026-11-05：selftest 不被门禁/CI/pytest 调用（pytest 不收集 *-selftest.py），
# 「检查器能变红」只在手工跑时成立。这里把它变成门禁用例：exit 0 且输出基线/变异计数。
CASE_N=$((CASE_N + 1))
SELFTEST_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：protocol-check 变异自测（基线 + 变异都必须有结论）"
SELFTEST_T0="$(date +%s)"
SELFTEST_RC=0
( cd "$REPO" && python3 scripts/ops/protocol-check-selftest.py ) >"$SELFTEST_LOG" 2>&1 || SELFTEST_RC=$?
SELFTEST_SEC=$(( $(date +%s) - SELFTEST_T0 ))
if [ "$SELFTEST_RC" -eq 0 ]; then
  ok "exit=0（耗时 ${SELFTEST_SEC}s）"
else
  bad "selftest exit=${SELFTEST_RC}"
  show_log "$SELFTEST_LOG"
fi
if grep -q '\[selftest\] ok' "$SELFTEST_LOG" && grep -q '基线' "$SELFTEST_LOG" && grep -q '变异' "$SELFTEST_LOG"; then
  ok "输出含基线 + 变异全部符合预期（$(grep '\[selftest\] ok' "$SELFTEST_LOG" | sed 's/.*ok：//')）"
else
  bad "selftest 输出缺基线/变异计数"
  show_log "$SELFTEST_LOG"
fi

# ---------------------------------------------------------------- ㉞ 密钥文件命名必须拦全（.env.*）
# 实测（2026-11-05）：旧规则只匹配「以 .env 结尾」，`.env.local` / `.env.production` / `.env.bak`
# 全部漏拦——恰好是密钥最常见的命名；`.env.example` 模板必须继续放行。
reset_case
for _n in .env.local .env.production .env.bak; do
  printf 'SECRET=1\n' >"$REPO/$_n"
  git -C "$REPO" add "$_n"
done
commit_case "暂存 .env.local/.env.production/.env.bak → 必须红" fail "密钥只留本机" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: env variants"
reset_case
printf 'TEMPLATE=1\n' >"$REPO/.env.example"
git -C "$REPO" add .env.example
commit_case ".env.example 模板必须放行" pass "卫生 ran(" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: env template"

# ---------------------------------------------------------------- ㉟ stash 非空必须显式警告（不 fail-closed）
# refs/stash 在 common git dir，所有 linked worktree 共享，写者锁挡不住；至少让每次提交都看得到。
reset_case
printf '\n# gate fixture: stash dirty\n' >>"$REPO/docs/pre-commit.md"
git -C "$REPO" stash push --quiet -m "gate-stash-probe" || exit 1
printf 'gate fixture: stash warn\n' >"$REPO/docs/gate-stash-warn.md"
git -C "$REPO" add docs/gate-stash-warn.md
commit_case "stash 非空 → 提交必须显式警告" pass "stash 非空" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: stash non-empty"
git -C "$REPO" stash drop --quiet 2>/dev/null || git -C "$REPO" stash clear 2>/dev/null || true
if [ -z "$(git -C "$REPO" stash list)" ]; then ok "用例后 stash 已清空"; else bad "stash 未清空"; fi

# ---------------------------------------------------------------- ㊱ PYTHONPATH 伪 pytest 必须红（A）
# 实测（2026-11-05）：`PYTHONPATH=<fakepy>`（pytest/__init__.py + __main__.py 只打印基线条数）
# + staged `assert False` → 旧实现加载假包，门禁绿并写凭证；修复后用 env -i + -E 裸跑。
reset_case
FAKEPY="$STAGE/fakepy"
mkdir -p "$FAKEPY/pytest"
printf 'VERSION="8.0"\n' >"$FAKEPY/pytest/__init__.py"
fake_pytest_stub "$REPO/scripts/hooks/pytest-baseline.txt" >"$FAKEPY/pytest/__main__.py"
printf '\ndef test_gate_fakepy_probe():\n    assert False\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add session/tests/test_media_tags.py
commit_case "PYTHONPATH 伪 pytest + staged assert False → 必须红" fail "pytest（全量） 未通过" \
  env -u SKIP_HOOK PYTHONPATH="$FAKEPY" git -C "$REPO" commit -m "gate fixture: fake pytest"
if grep -q '门禁忽略 PYTHONPATH' "$STAGE/case-$CASE_N.log"; then
  ok "输出点名忽略了 PYTHONPATH（红了也知道原因）"
else
  bad "未点名 PYTHONPATH 被忽略"
fi

# ---------------------------------------------------------------- ㊲ 伪造 PATH 里的 python3 必须红（A）
# 旧实现只 `command -v python3` 就调用；PATH 前置一个只打印基线条数的壳脚本即可绿。
reset_case
FAKEBIN="$STAGE/fakebin-python"
mkdir -p "$FAKEBIN"
{
  printf '#!/bin/sh\n'
  printf 'echo "%s passed in 0.01s"\n' "$(fake_passed_value "$REPO/scripts/hooks/pytest-baseline.txt")"
  printf 'exit 0\n'
} >"$FAKEBIN/python3"
chmod +x "$FAKEBIN/python3"
printf '\ndef test_gate_fakepath_probe():\n    assert False\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add session/tests/test_media_tags.py
commit_case "PATH 里伪造 python3（只会打印固定文本）→ 必须红（过不了 token 探针）" fail "未通过一次性 token 探针" \
  env -u SKIP_HOOK PATH="$FAKEBIN:$PATH" git -C "$REPO" commit -m "gate fixture: fake python3"

# ---------------------------------------------------------------- 已知边界①：能算 token 的壳脚本（M3）
# 探针只能证明「解释器能算出这个 token」，挡不住同样能算 token 的壳脚本——这是**已知边界，不是防线**。
# 用例钉住它「确实能过」（绿），防止以后有人把探针当防线写进汇报。
reset_case
FAKEBIN_CALC="$STAGE/fakebin-calc"
mkdir -p "$FAKEBIN_CALC"
# 伪输出从基线推导（F5）：条数涨了也不假红。占位符避免与下面 heredoc 里的 $3/$* 相撞。
FAKE_N_CALC="$(fake_passed_value "$REPO/scripts/hooks/pytest-baseline.txt")"
sed "s/__FAKE_N__/$FAKE_N_CALC/" >"$FAKEBIN_CALC/python3" <<'SH'
#!/bin/sh
# 已知边界：会解析一次性 token 的壳脚本（不是防线，test-gate 只钉住行为）
case "$*" in
  *"-m pytest"*) echo "__FAKE_N__ passed in 0.01s"; exit 0 ;;
  *"-c"*)
    tok="$(printf '%s' "$3" | sed -n "s/.*print('\([^']*\)'.*/\1/p")"
    printf '%s:42\n' "$tok"; exit 0 ;;
esac
exit 0
SH
chmod +x "$FAKEBIN_CALC/python3"
printf '\ndef test_gate_probe_shell_boundary():\n    assert False\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add session/tests/test_media_tags.py
commit_case "已知边界①：能算 token 的壳脚本 → 绿（已知可绕过，不是防线）" pass "pytest ran(" \
  env -u SKIP_HOOK PATH="$FAKEBIN_CALC:$PATH" git -C "$REPO" commit -m "gate fixture: probe-capable shell"

# ---------------------------------------------------------------- 已知边界②：HOME 可控 → user-site 假 pytest（M4）
# `env -i` 只是清空环境，`HOME` 仍按调用方给的值传给子进程；`-E` 也**不关 user site**。
# 所以把 HOME 指到含假 `pytest` 的 user-site，就能让门禁加载假包——同样是已知边界（绿），不是防线。
reset_case
FAKE_HOME="$STAGE/fakehome"
USER_SITE_REL="$(python3 -c 'import site, os; print(os.path.relpath(site.getusersitepackages(), os.path.expanduser("~")))')"
mkdir -p "$FAKE_HOME/$USER_SITE_REL/pytest"
printf 'VERSION="8.0"\n' >"$FAKE_HOME/$USER_SITE_REL/pytest/__init__.py"
fake_pytest_stub "$REPO/scripts/hooks/pytest-baseline.txt" >"$FAKE_HOME/$USER_SITE_REL/pytest/__main__.py"
printf '\ndef test_gate_home_usite_boundary():\n    assert False\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add session/tests/test_media_tags.py
commit_case "已知边界②：HOME 指向含假 pytest 的 user-site → 绿（-E 不关 user site）" pass "pytest ran(" \
  env -u SKIP_HOOK HOME="$FAKE_HOME" git -C "$REPO" commit -m "gate fixture: fake user-site pytest"

# ---------------------------------------------------------------- ㊳ staged conftest.py 必须红（B）
# staged 后 conftest 就在 index 里，未跟踪守卫看不到它；它能把 staged 的失败测试 deselect。
reset_case
printf 'def test_gate_conftest_bypass():\n    assert False\n' >"$REPO/session/tests/test_gate_conftest_bypass.py"
git -C "$REPO" add session/tests/test_gate_conftest_bypass.py
cat >"$REPO/session/tests/conftest.py" <<'PY'
def pytest_collection_modifyitems(items):
    items[:] = [i for i in items if "test_gate_conftest_bypass" not in i.nodeid]
PY
git -C "$REPO" add session/tests/conftest.py
commit_case "staged conftest.py deselect 掉 staged 失败测试 → 必须红" fail "收集器配置改动" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: staged conftest"

# ---------------------------------------------------------------- ㊴ staged pytest.ini --ignore 必须红（B）
reset_case
printf 'def test_gate_pytestini_bypass():\n    assert False\n' >"$REPO/session/tests/test_gate_pytestini_bypass.py"
git -C "$REPO" add session/tests/test_gate_pytestini_bypass.py
printf '\naddopts = -p no:cacheprovider --ignore=session/tests/test_gate_pytestini_bypass.py\n' >>"$REPO/pytest.ini"
git -C "$REPO" add pytest.ini
commit_case "staged pytest.ini 加 --ignore 跳过 staged 失败测试 → 必须红" fail "收集器配置改动" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: staged pytest.ini"

# ---------------------------------------------------------------- ㊵ 收集器豁免必须留痕（B + M5）
# M5（2026-11-05 第三轮复核）：ack 原来只进 gate-pass/<tree> 的 scope=，而凭证推完即弃、
# push-audit.log 又不记 scope → 实际零痕迹。现在 ack 另写 .git/collector-ack.log，
# 且 pre-push 审计行必须带 scope（凭证没了，日志还在）。
reset_case
printf '\n# gate-allow-collector-probe\n' >>"$REPO/pytest.ini"
git -C "$REPO" add pytest.ini
COLLECTOR_TREE="$(git -C "$REPO" write-tree)"
CASE_N=$((CASE_N + 1))
ACK_CASE_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：GATE_ALLOW_COLLECTOR=1 → 放行 + 凭证/独立日志留痕 + pre-push 审计带 scope"
ACK_RC=0
( cd "$REPO" && env -u SKIP_HOOK GATE_ALLOW_COLLECTOR=1 \
    git commit -m "gate fixture: allow collector" ) >"$ACK_CASE_LOG" 2>&1 || ACK_RC=$?
if [ "$ACK_RC" -eq 0 ]; then ok "退出码 0（放行）"; else bad "期望放行，实际 exit=${ACK_RC}"; show_log "$ACK_CASE_LOG"; fi
if grep -q 'collector:ack' "$ACK_CASE_LOG"; then
  ok "输出含 collector:ack"
else
  bad "输出不含 collector:ack"; show_log "$ACK_CASE_LOG"
fi
if grep -q 'collector:ack' "$REPO/.git/gate-pass/$COLLECTOR_TREE" 2>/dev/null; then
  ok "凭证 scope 记 collector:ack"
else
  bad "凭证未记 collector:ack"
fi
if grep -q "tree=$COLLECTOR_TREE" "$REPO/.git/collector-ack.log" 2>/dev/null \
   && grep -q 'pytest.ini' "$REPO/.git/collector-ack.log" 2>/dev/null; then
  ok "ack 已写 .git/collector-ack.log（tree + 文件列表）"
else
  bad "ack 未写独立日志（.git/collector-ack.log 缺失或无 tree/文件）"
fi
: >"$REPO/.git/push-audit.log"
printf 'refs/heads/main %s refs/heads/main %s\n' "$(git -C "$REPO" rev-parse HEAD)" "$BASE" \
  | ( cd "$REPO" && bash .git/hooks/pre-push origin "https://example.invalid/x.git" ) \
  >"$STAGE/case-$CASE_N-push.log" 2>&1 || true
if grep -q 'scope=[^|]*collector:ack' "$REPO/.git/push-audit.log" 2>/dev/null; then
  ok "pre-push 审计行带 scope=…collector:ack（推完仍可查）"
else
  bad "pre-push 审计行没带 scope（ack 等于零痕迹）"
fi
reset_case

# ---------------------------------------------------------------- ㊶ reset_case 复位失败必须红（C）
# 实测（2026-11-05）：`git reset --hard` 失败无判定 → 脚本继续，后续用例在脏 index 上跑，
# 汇总仍报全绿（用例数随批次增长，故此处不写死条数）。用 index.lock 制造一次真实复位失败，证明它会 exit 1。
CASE_N=$((CASE_N + 1))
RESET_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：reset_case 复位失败必须 exit 1（旧实现会继续在脏 index 上跑）"
: >"$REPO/.git/index.lock"
RESET_RC=0
( reset_case ) >"$RESET_LOG" 2>&1 || RESET_RC=$?
if [ "$RESET_RC" -ne 0 ]; then
  ok "复位失败 → exit=${RESET_RC}"
else
  bad "复位失败被吞掉（exit=0，后续用例会在脏 index 上执行）"
  show_log "$RESET_LOG"
fi
if grep -q 'reset_case' "$RESET_LOG"; then
  ok "打印了 reset_case 失败原因"
else
  bad "未打印 reset_case 失败原因"
  show_log "$RESET_LOG"
fi
rm -f "$REPO/.git/index.lock"
reset_case

# ---------------------------------------------------------------- F5：伪 pytest 输出从基线推导（不耦合 454）
# 事故背景：伪 pytest 写死 `454 passed`，条数一涨，两条「预期绿」用例会因为伪输出与 passed_min
# 不一致而假红（不是门禁坏了，是夹具坏了）。现在伪输出从 `pytest-baseline.txt` 的 passed_min 推导。
reset_case
printf 'passed_min=999\nskipped_max=0\nxfailed_max=0\n' >"$REPO/scripts/hooks/pytest-baseline.txt"
git -C "$REPO" add scripts/hooks/pytest-baseline.txt
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: f5 baseline 999" || exit 1
CASE_N=$((CASE_N + 1))
F5_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：基线临时改 999 → 伪 pytest 输出随之=999，边界绿用例仍绿（不再耦合 454）"
if [ "$(fake_passed_value "$REPO/scripts/hooks/pytest-baseline.txt")" = "999" ]; then
  ok "伪输出取值来自基线文件（999）"
else
  bad "伪输出未跟随基线文件（仍是写死值）"
fi
FAKEBIN_F5="$STAGE/fakebin-f5"
mkdir -p "$FAKEBIN_F5"
FAKE_N_F5="$(fake_passed_value "$REPO/scripts/hooks/pytest-baseline.txt")"
sed "s/__FAKE_N__/$FAKE_N_F5/" >"$FAKEBIN_F5/python3" <<'SH'
#!/bin/sh
case "$*" in
  *"-m pytest"*) echo "__FAKE_N__ passed in 0.01s"; exit 0 ;;
  *"-c"*)
    tok="$(printf '%s' "$3" | sed -n "s/.*print('\([^']*\)'.*/\1/p")"
    printf '%s:42\n' "$tok"; exit 0 ;;
esac
exit 0
SH
chmod +x "$FAKEBIN_F5/python3"
printf '\ndef test_gate_f5_boundary():\n    assert False\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add session/tests/test_media_tags.py
F5_RC=0
( cd "$REPO" && env -u SKIP_HOOK PATH="$FAKEBIN_F5:$PATH" git commit -m "gate fixture: f5 999" ) \
  >"$F5_LOG" 2>&1 || F5_RC=$?
if [ "$F5_RC" -eq 0 ]; then ok "基线 999 下「预期绿」用例仍绿（exit=0）"; else bad "基线 999 下假红（exit=${F5_RC}）"; show_log "$F5_LOG"; fi
if grep -q 'pytest ran(' "$F5_LOG"; then ok "pytest 记为真跑"; else bad "pytest 未记为真跑"; show_log "$F5_LOG"; fi
reset_case

# ---------------------------------------------------------------- F3：属性过滤器让 index/工作树分叉必须红
# 2026-11-05 实测：`.gitattributes` 的 `*.py filter=clean` + `filter.clean.clean` 把工作树的
# `assert True` 改成 index 里的 `assert False`：pytest 读工作树（绿）、入库是 index（红），
# 而 `git diff` 因两侧都过同一 clean 变换而失明 → 快照断言也绿、凭证照写。
reset_case
git -C "$REPO" config filter.clean.clean 'sed -e "s/assert True/assert False/g"'
git -C "$REPO" config filter.clean.smudge 'cat'
printf '*.py filter=clean\n' >"$REPO/.gitattributes"
printf '\ndef test_gate_attr_probe():\n    assert True\n' >>"$REPO/session/tests/test_media_tags.py"
git -C "$REPO" add .gitattributes session/tests/test_media_tags.py
if git -C "$REPO" cat-file -p :session/tests/test_media_tags.py | grep -q 'assert False' \
  && grep -q 'assert True' "$REPO/session/tests/test_media_tags.py"; then
  ok "夹具已造出 index(assert False)/工作树(assert True) 分叉"
else
  bad "夹具没造出 index/工作树分叉（filter 未生效）"
fi
commit_case "F3：.gitattributes filter= 让 index 与工作树分叉 → 必须红（属性过滤器）" fail "属性过滤器" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: attributes filter"
git -C "$REPO" config --unset filter.clean.clean 2>/dev/null || true
git -C "$REPO" config --unset filter.clean.smudge 2>/dev/null || true

# ---------------------------------------------------------------- F2：规则脚本被改坏必须红（N1）
# 事故背景：`scripts/hooks/**` 不在任何触发面 → 把 repo-hygiene.sh 改成 `exit 0` 再塞 2.1MB
# 文件，一笔入库并打印 ✓；CI 的 hygiene 也调用这个入库后的脚本，一起失明。
reset_case
printf '#!/usr/bin/env bash\nexit 0\n' >"$REPO/scripts/hooks/repo-hygiene.sh"
git -C "$REPO" add scripts/hooks/repo-hygiene.sh
head -c 2100000 /dev/zero >"$REPO/docs/gate-big-tamper.payload"
git -C "$REPO" add docs/gate-big-tamper.payload
commit_case "F2：改 repo-hygiene.sh 为 exit 0 + 暂存 2.1MB → 必须红（规则脚本自检）" fail "挡不住 2.1MB 文件" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: tampered hygiene"

# ---------------------------------------------------------------- F1：GATE_FORCE_FULL=1 强制六面真跑
# 合并提交（`git merge` 不过 pre-commit）后只能树外手跑；凭证里的 `pytest:skipped-by-filter`
# 不能证明这棵树跑过 pytest。强制开关必须让六个面全部真跑，并在凭证里留 forced=1。
# Android 面在夹具里用假 gradlew/JDK/SDK 顶上（只验「有没有跑」与凭证 scope，不验 gradle 内容）。
reset_case
mkdir -p "$REPO/web/node_modules/.bin" "$STAGE/fakebin-forced" "$STAGE/fakejdk-forced/bin" "$STAGE/fake-sdk-forced"
printf '#!/bin/sh\nexit 0\n' >"$REPO/web/node_modules/.bin/tsc"
chmod +x "$REPO/web/node_modules/.bin/tsc"
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakebin-forced/node"
chmod +x "$STAGE/fakebin-forced/node"
stage_web_artifacts "$REPO" >/dev/null || bad "F1 夹具：Web 产物桩铺失败"
write_fake_gradlew "$REPO" ok
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakejdk-forced/bin/java"
chmod +x "$STAGE/fakejdk-forced/bin/java"
printf '# gate fixture: forced full\n' >"$REPO/docs/gate-forced.md"
git -C "$REPO" add android/gradlew docs/gate-forced.md
FORCED_TREE="$(git -C "$REPO" write-tree)"
commit_case "F1：GATE_FORCE_FULL=1 只改文档 → 六面真跑（凭证 forced=1）" pass "forced=1" \
  env -u SKIP_HOOK GATE_FORCE_FULL=1 JAVA_HOME="$STAGE/fakejdk-forced" ANDROID_HOME="$STAGE/fake-sdk-forced" \
  PATH="$STAGE/fakebin-forced:$PATH" git -C "$REPO" commit -m "gate fixture: forced full"
FORCED_CRED="$REPO/.git/gate-pass/$FORCED_TREE"
if [ -f "$FORCED_CRED" ] && grep -q '^forced=1$' "$FORCED_CRED" && grep -q 'pytest:ran(' "$FORCED_CRED"; then
  ok "凭证原文含 forced=1 与 pytest:ran(forced)"
else
  bad "凭证缺 forced=1 / pytest:ran("
  [ -f "$FORCED_CRED" ] && sed 's/^/    | /' "$FORCED_CRED"
fi

# ---------------------------------------------------------------- C1–C8 门禁缺口回归（2026-11-06）
# 每个用例都写成「把修复去掉就变红」：断言的是行为（凭证/日志/报告/退出码），不是代码文本。

# ---- C3：外层导出的 GATE_FORCE_FULL 必须被 scrub（否则内层提交被逼成六面全跑 → 整组假红）
CASE_N=$((CASE_N + 1))
note "用例 ${CASE_N}：外层 GATE_FORCE_FULL=1 必须被 test-gate 在启动时 scrub"
if [ -z "${GATE_FORCE_FULL+x}" ]; then
  ok "当前进程内 GATE_FORCE_FULL 未设（启动时已 scrub）"
else
  bad "当前进程内 GATE_FORCE_FULL 仍存在（外层变量直达内层用例）"
fi
if ( GATE_FORCE_FULL=1; scrub_gate_env; [ -z "${GATE_FORCE_FULL+x}" ] ); then
  ok "scrub_gate_env 能清掉已导出的 GATE_FORCE_FULL"
else
  bad "scrub_gate_env 没清掉 GATE_FORCE_FULL（外层变量会污染每个用例）"
fi
C3_PROBE="$(GATE_FORCE_FULL=1 GATE_SELFTEST_SCRUB_PROBE=1 bash "$ROOT/scripts/hooks/test-gate.sh" 2>/dev/null || true)"
if [ "$C3_PROBE" = "GATE_FORCE_FULL=" ]; then
  ok "真实启动路径已 scrub 外层变量（子进程探针）"
else
  bad "启动路径没有 scrub 外层变量（探针输出：${C3_PROBE:-空}）"
fi

# ---- C4：空暂存必须记 staged=0（旧实现 `printf '%s\n' "" | wc -l` = 1）
# 先把伪 Android/Web 环境提交进 HEAD（--no-verify，只为铺夹具），再让「空暂存 + forced」去提交。
reset_case
mkdir -p "$REPO/web/node_modules/.bin" "$STAGE/fakebin-forced" "$STAGE/fakejdk-forced/bin" "$STAGE/fake-sdk-forced"
printf '#!/bin/sh\nexit 0\n' >"$REPO/web/node_modules/.bin/tsc"
chmod +x "$REPO/web/node_modules/.bin/tsc"
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakebin-forced/node"
chmod +x "$STAGE/fakebin-forced/node"
printf '#!/bin/sh\nexit 0\n' >"$STAGE/fakejdk-forced/bin/java"
chmod +x "$STAGE/fakejdk-forced/bin/java"
stage_web_artifacts "$REPO" >/dev/null || bad "C4 夹具：Web 产物桩铺失败"
write_fake_gradlew "$REPO" ok
git -C "$REPO" add android/gradlew
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: fake gradlew base"
CASE_N=$((CASE_N + 1))
G4_LOG="$STAGE/case-$CASE_N.log"
G4_TREE="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
note "用例 ${CASE_N}：GATE_FORCE_FULL=1 + 空暂存 → 凭证必须 staged=0"
G4_RC=0
( cd "$REPO" && env -u SKIP_HOOK GATE_FORCE_FULL=1 JAVA_HOME="$STAGE/fakejdk-forced" \
    ANDROID_HOME="$STAGE/fake-sdk-forced" PATH="$STAGE/fakebin-forced:$PATH" \
    git commit --allow-empty -m "gate fixture: empty forced" ) >"$G4_LOG" 2>&1 || G4_RC=$?
if [ "$G4_RC" -eq 0 ]; then
  ok "空暂存强制提交成功（exit=0）"
else
  bad "空暂存强制提交失败（exit=${G4_RC}）"; show_log "$G4_LOG"
fi
if grep -q '^staged=0$' "$REPO/.git/gate-pass/$G4_TREE" 2>/dev/null; then
  ok "凭证记 staged=0"
else
  bad "凭证不是 staged=0（空暂存条数算错）"
  [ -f "$REPO/.git/gate-pass/$G4_TREE" ] && sed 's/^/    | /' "$REPO/.git/gate-pass/$G4_TREE"
fi
if grep -q 'pre-commit 门禁：0 个暂存文件' "$G4_LOG"; then
  ok "表头也按 0 个暂存文件输出"
else
  bad "表头仍把空暂存算成 1 个文件"; show_log "$G4_LOG"
fi

# ---- C5：gradle 退出码 0 不等于测试/ lint 真通过
reset_case
write_fake_gradlew "$REPO" unit-fail
mkdir -p "$REPO/android/app/src/main/assets"
printf 'gate fixture\n' >"$REPO/android/app/src/main/assets/gate-fixture.txt"
git -C "$REPO" add android/gradlew android/app/src/main/assets/gate-fixture.txt
commit_case "C5(a)：单测报告 failures=2 但 gradle 退出 0 → 必须红" fail "JVM 单测报告不合格" \
  env -u SKIP_HOOK JAVA_HOME="$STAGE/fakejdk-forced" ANDROID_HOME="$STAGE/fake-sdk-forced" \
  git -C "$REPO" commit -m "gate fixture: unit report failures"

reset_case
write_fake_gradlew "$REPO" unit-missing
mkdir -p "$REPO/android/app/src/main/assets"
printf 'gate fixture\n' >"$REPO/android/app/src/main/assets/gate-fixture.txt"
git -C "$REPO" add android/gradlew android/app/src/main/assets/gate-fixture.txt
commit_case "C5(b)：一条测试报告都没有（enabled=false 形态）→ 必须红" fail "找不到 JVM 单测报告" \
  env -u SKIP_HOOK JAVA_HOME="$STAGE/fakejdk-forced" ANDROID_HOME="$STAGE/fake-sdk-forced" \
  git -C "$REPO" commit -m "gate fixture: unit report missing"

reset_case
write_fake_gradlew "$REPO" lint-error
printf '\n# gate fixture: lint error\n' >>"$REPO/android/app/build.gradle.kts"
git -C "$REPO" add android/gradlew android/app/build.gradle.kts
commit_case "C5(c)：lint 报告有 Error 但 gradle 退出 0（abortOnError=false 形态）→ 必须红" fail "lint 报告不合格" \
  env -u SKIP_HOOK JAVA_HOME="$STAGE/fakejdk-forced" ANDROID_HOME="$STAGE/fake-sdk-forced" \
  git -C "$REPO" commit -m "gate fixture: lint report error"

# ---- C6：被测脚本不在 index 里时，检查结论不算数
reset_case
printf '#!/usr/bin/env bash\nexit 0\n' >"$REPO/scripts/hooks/repo-hygiene.sh"
head -c 2100000 /dev/zero >"$REPO/docs/gate-big-unstaged.payload"
git -C "$REPO" add docs/gate-big-unstaged.payload
commit_case "C6(a)：工作树改坏 repo-hygiene.sh（未暂存）+ 2.1MB → 必须红" fail "仓库卫生 的被测对象与暂存快照不一致" \
  env -u SKIP_HOOK git -C "$REPO" commit -m "gate fixture: unstaged hygiene tamper"

reset_case
printf '\n# gate fixture: comment only\n' >>"$REPO/scripts/ops/check-web-build.py"
git -C "$REPO" add scripts/ops/check-web-build.py
git -C "$REPO" show "HEAD:scripts/ops/check-web-build.py" >"$REPO/scripts/ops/check-web-build.py"
commit_case "C6(b)：暂存改过的 check-web-build.py（工作树放回好版本）→ Web 面必须真跑并红" fail "Web 测试/产物 的被测对象与暂存快照不一致" \
  env -u SKIP_HOOK PATH="$STAGE/fakebin-forced:$PATH" git -C "$REPO" commit -m "gate fixture: staged web-build tamper"

# ---- C7：CI 的每个跑门禁的作业都必须断言私有包缺失（旧实现只有 pytest 作业有）
CASE_N=$((CASE_N + 1))
note "用例 ${CASE_N}：CI pytest/gate 作业都必须断言 voice_alt 不在环境里"
if python3 - "$ROOT/.github/workflows/ci.yml" <<'PY'
import pathlib
import re
import sys

text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
jobs: dict[str, list[str]] = {}
cur = None
for line in text.splitlines():
    m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
    if m:
        cur = m.group(1)
        jobs[cur] = []
        continue
    if cur is not None:
        jobs[cur].append(line)
missing = [j for j in ("pytest", "gate") if "voice_alt" not in "\n".join(jobs.get(j, []))]
if missing:
    print(f"✗ 这些作业缺 voice_alt 断言：{missing}")
    raise SystemExit(1)
print("pytest/gate 均有 voice_alt 断言")
PY
then
  ok "CI 两个作业都含私有包缺失断言"
else
  bad "CI 作业缺私有包缺失断言（pytest 之外的作业没对齐）"
fi

# ---- C8：app.py 的产物兜底清单必须与 check-web-build.py --list 一致
CASE_N=$((CASE_N + 1))
note "用例 ${CASE_N}：gateway/core/app.py 的 _WEB_ARTIFACTS 必须与 --list 逐项一致"
cp "$ROOT/gateway/core/app.py" "$REPO/gateway/core/app.py"
G8_APP="$(cd "$REPO" && python3 - <<'PY'
import sys
sys.path.insert(0, ".")
from gateway.core.app import _WEB_ARTIFACTS

print(" ".join(sorted(_WEB_ARTIFACTS)))
PY
)"
G8_LIST="$(cd "$REPO" && python3 scripts/ops/check-web-build.py --list --from-src 2>&1 \
  | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
G8_SORTED="$(printf '%s\n' $G8_LIST | sort | tr '\n' ' ' | sed 's/[[:space:]]*$//')"
if [ -n "$G8_APP" ] && [ "$G8_APP" = "$G8_SORTED" ]; then
  ok "清单一致：${G8_APP}"
else
  bad "清单漂移：app.py=[${G8_APP}] --list=[${G8_SORTED}]"
fi

# ---- C1：merge --no-ff 的合并提交必须自带 gate 凭证（不再事后靠人补签）
reset_case
MAIN_BRANCH="$(git -C "$REPO" symbolic-ref --short HEAD 2>/dev/null || true)"
if [ -z "$MAIN_BRANCH" ]; then
  git -C "$REPO" checkout --quiet -B gate-main "$BASE" || bad "C1 夹具：建 main 分支失败"
  MAIN_BRANCH=gate-main
fi
git -C "$REPO" checkout --quiet -b gate-merge-feat
printf '# gate merge feat\n' >"$REPO/docs/gate-merge-feat.md"
git -C "$REPO" add docs/gate-merge-feat.md
git -C "$REPO" commit --quiet -m "gate fixture: merge feat" >/dev/null 2>&1 || bad "C1 夹具：feat 提交失败"
git -C "$REPO" checkout --quiet "$MAIN_BRANCH"
printf '# gate merge main\n' >"$REPO/docs/gate-merge-main.md"
git -C "$REPO" add docs/gate-merge-main.md
git -C "$REPO" commit --quiet -m "gate fixture: merge main" >/dev/null 2>&1 || bad "C1 夹具：main 提交失败"
CASE_N=$((CASE_N + 1))
C1_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：git merge --no-ff（两边都前进）→ 合并树必须有 gate 凭证"
C1_RC=0
( cd "$REPO" && env -u SKIP_HOOK git merge --no-ff gate-merge-feat \
    -m "gate fixture: merge commit" ) >"$C1_LOG" 2>&1 || C1_RC=$?
C1_TREE="$(git -C "$REPO" rev-parse 'HEAD^{tree}')"
if [ "$C1_RC" -eq 0 ]; then ok "合并成功（exit=0）"; else bad "合并被意外拦下（exit=${C1_RC}）"; show_log "$C1_LOG"; fi
if [ -f "$REPO/.git/gate-pass/$C1_TREE" ]; then
  ok "合并树（${C1_TREE:0:7}）有凭证"
else
  bad "合并树无凭证（pre-merge-commit 未生效，只能靠人 GATE_FORCE_FULL 补签）"
  show_log "$C1_LOG"
fi

# ---- C2：推送失败不得在 push-audit.log 留下成功形态的行
reset_case
BARE="$STAGE/bare-reject.git"
git init --bare --quiet "$BARE" || bad "C2 夹具：bare 仓库建失败"
printf '#!/bin/sh\nexit 1\n' >"$BARE/hooks/pre-receive"
chmod +x "$BARE/hooks/pre-receive"
git -C "$REPO" remote add gate-remote "$BARE" 2>/dev/null || true
CASE_N=$((CASE_N + 1))
C2_LOG="$STAGE/case-$CASE_N.log"
note "用例 ${CASE_N}：推送被远端拒收 → 审计行必须是 result=pending，不得是成功形态"
C2_RC=0
git -C "$REPO" push --quiet gate-remote HEAD:main >"$C2_LOG" 2>&1 || C2_RC=$?
C2_HEAD="$(git -C "$REPO" rev-parse HEAD)"
if [ "$C2_RC" -ne 0 ]; then ok "夹具推送确实失败（exit=${C2_RC}）"; else bad "夹具推送没失败，用例无效"; show_log "$C2_LOG"; fi
if grep -q "scope=.*| result=pending" "$REPO/.git/push-audit.log" 2>/dev/null; then
  ok "失败推送的审计行带 result=pending"
else
  bad "审计行没有 result=pending（失败推送留下成功形态的假阳性）"
  [ -f "$REPO/.git/push-audit.log" ] && tail -n 3 "$REPO/.git/push-audit.log" | sed 's/^/    | /'
fi
if grep -q 'result=confirmed' "$REPO/.git/push-audit.log" 2>/dev/null; then
  bad "失败推送竟被记成 confirmed"
else
  ok "失败推送没有被记成 confirmed"
fi
# 放开远端 → 真推成功 → 下一次 pre-push 必须补一条 confirmed
rm -f "$BARE/hooks/pre-receive"
git -C "$REPO" push --quiet gate-remote HEAD:main >"$C2_LOG" 2>&1 || bad "夹具第二次推送失败"
printf '# gate fixture: trigger reconcile\n' >"$REPO/docs/gate-reconcile.md"
git -C "$REPO" add docs/gate-reconcile.md
git -C "$REPO" commit --quiet --no-verify -m "gate fixture: reconcile"
printf 'refs/heads/main %s refs/heads/main \n' "$(git -C "$REPO" rev-parse HEAD)" \
  | ( cd "$REPO" && PUSH_CONFIRM_GRACE=0 bash .git/hooks/pre-push gate-remote "$BARE" ) \
  >"$C2_LOG" 2>&1 || true
if grep -q "push-confirm.*$C2_HEAD.*result=confirmed" "$REPO/.git/push-audit.log" 2>/dev/null; then
  ok "成功后补记 result=confirmed（同一 sha）"
else
  bad "成功推送没有补记 confirmed（审计日志仍无法区分成败）"
  tail -n 5 "$REPO/.git/push-audit.log" 2>/dev/null | sed 's/^/    | /'
fi

# ---------------------------------------------------------------- 汇总
printf '\n门禁自测结果：%s passed / %s failed\n' "$PASS" "$FAIL"
if [ "$FAIL" -ne 0 ]; then
  printf '✗ 有用例未达预期（规则被绕过或没真跑），修好再提交。\n' >&2
  exit 1
fi
printf '✓ 全部门禁用例符合预期：该红的都红、该跑的都在跑。\n'
exit 0
