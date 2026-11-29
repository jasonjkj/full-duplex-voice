#!/usr/bin/env bash
# 一键出包：注入工具链环境 → clean + assembleDebug + 单测
#          → 复制为带版本号的 APK 名 → 覆盖拷到 dist/（已 gitignore，不入库）
#          → 打印大小/SHA-256/版本 → 可选回写 BUILD.md §0 → 可选 adb 安装。
#
# 用法（在任意目录执行均可，脚本自己 cd 到 android/）：
#   ./build.sh                   # 日常出包：debug 包 + 版本号不动 + 全量构建 + 跑单测
#   ./build.sh --release         # 出 release 包（assembleRelease，需 .local/signing.env 或 env 提供签名值）
#   ./build.sh --bump            # 正式发版：versionCode +1、versionName 补丁位 +1
#   ./build.sh --no-test         # 跳过单测
#   ./build.sh --install         # 出包后 adb install -r 到已连接设备
#   ./build.sh --write-baseline  # 只回写 BUILD.md §0：校验磁盘现存产物（存在/版本号/SHA-256），不构建
#   ./build.sh --public          # 出「不带本机真值」的包（内置值取 config.yaml 骨架，禁含内网地址/token）
#   ./build.sh --build --write-baseline    # 显式「构建（debug）+ 回写」
#   ./build.sh --release --write-baseline  # ✗ 已禁用（会重建并覆盖已报哈希，直接 exit 1）：
#                                          #   先 --release 出包，再单独 --write-baseline 回写
#   ./build.sh --publish         # 隐含 --bump + --write-baseline：提交并 push（WSL 侧 pull 即拿到）
#
# debug 与 release 两种产物**并存**：清 dist 时只删同类（debug 不碰 *-release.apk，
# release 只清 *-release.apk），别把另一种一起删掉。
#
# 版本号口径：**版本号是人的决定，不由出包次数驱动**。默认出包只构建、不改版本；
#            真要涨版本时显式 --bump（涨完记得把 app/build.gradle.kts 一起提交）。
#            --no-bump 保留为旧习惯别名，等同默认行为。
#
# 约定：工具链由 setup-toolchain.sh 装到 ~/toolchain（JDK17 / SDK34 / Gradle8.7）。
# 交付文件：android/dist/voice-app-{versionName}-vc{versionCode}.apk            （debug）
#           android/dist/voice-app-{versionName}-release-vc{versionCode}.apk    （release）
#           （dist/ 每种只留最新一份，已 gitignore；构建缓存仍在 app/build/，不入库）。

set -euo pipefail

cd "$(dirname "$0")"

# ---------------------------------------------------------------- 提交隔离
# 出包会改 build.gradle.kts（版本号）与 BUILD.md（§0 基线）。这两处若混进别的未提交改动，
# --publish 会把不相干的修改一起打包进「发布」提交。所以发布前只放行「本次必然变化」的行，
# 并在产物信息里写明这次包对应哪个提交（避免版本号与实际代码对不上）。
BUILD_MD="BUILD.md"
HEAD_SHA="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
DIRTY=""
[ -n "$(git status --porcelain 2>/dev/null)" ] && DIRTY="（工作区有未提交改动，包对应 HEAD+工作区）"

verify_commit_scope() {
  python3 - "$MODULE/build.gradle.kts" "$BUILD_MD" <<'PY'
import re, subprocess, sys
allowed = {
    'app/build.gradle.kts': re.compile(r'(versionCode = |versionName = ")'),
    'BUILD.md': re.compile(r'(\| 产物路径 \||\| 大小 \||\| SHA-256 \||\| versionCode / Name \|)'),
}
bad = []
for path in sys.argv[1:]:
    out = subprocess.run(['git', 'diff', '-U0', '--', path],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        if line.startswith(('+++', '---')):
            continue
        if line.startswith(('+', '-') ) and not allowed[path].search(line[1:]):
            bad.append(f'{path}: {line}')
if bad:
    print('✗ 这些改动不属于「版本号 / BUILD.md §0 基线」，拒绝发布：')
    print('\n'.join(bad[:8]))
    print('  先提交或还原它们，再跑 --publish。')
    sys.exit(1)
PY
}

TOOLS="$HOME/toolchain"
JDK_VERSION="17"
GRADLE_VERSION="8.7"
MODULE="app"
BUMP=0
RUN_TEST=1
INSTALL=0
PUBLISH=0
BASELINE=0
BUMP_SET=0
BASELINE_SET=0
RELEASE=0
BUILD=0
PUBLIC=0
BACKUP=""

while [ $# -gt 0 ]; do
  case "$1" in
    --release) RELEASE=1; shift ;;
    --build) BUILD=1; shift ;;
    --public) PUBLIC=1; shift ;;
    --bump) BUMP=1; BUMP_SET=1; shift ;;
    --no-bump) BUMP=0; BUMP_SET=1; shift ;;
    --no-test) RUN_TEST=0; shift ;;
    --install) INSTALL=1; shift ;;
    --write-baseline) BASELINE=1; BASELINE_SET=1; shift ;;
    --publish) PUBLISH=1; shift ;;
    -h|--help) sed -n '2,25p' "$0"; exit 0 ;;
    *) printf '未知参数：%s\n' "$1" >&2; exit 2 ;;
  esac
done

# --publish = 「发一版」的完整动作：没被显式关掉就默认涨版本 + 回写基线，
# 免得老习惯直接 --publish，结果发了同版本号的包
if [ "$PUBLISH" = 1 ]; then
  if [ "$BUMP_SET" = 0 ]; then BUMP=1; fi
  if [ "$BASELINE_SET" = 0 ]; then BASELINE=1; fi
fi

# --release 与 --write-baseline 同给 = 走「重建 + 回写」，会把刚报出去的哈希悄悄换掉
# （2026-11-07 第二次栽：同一版本号两个哈希 cfd691da / 3523cc3a、cd5f83cd / c3b6d202）。
# 两个开关必须分两步给；这里直接拒绝，且在执行任何构建、动 dist/ 与 BUILD.md 之前退出。
if [ "$RELEASE" = 1 ] && [ "$BASELINE" = 1 ]; then
  printf '✗ --release 与 --write-baseline 不能同时给\n' >&2
  printf '  先单独跑 ./build.sh --release 出包（把包发给用户），再单独跑 ./build.sh --write-baseline 回写基线。\n' >&2
  printf '  两个开关一起给会重建产物（同大小不同哈希），把已经报出去的 SHA-256 覆盖掉。\n' >&2
  exit 1
fi

# --write-baseline 单独给 = **只回写，不构建**：核磁盘上已存在的产物（存在 / 版本号 / SHA-256），
# 再写进 BUILD.md §0。要「重建 + 回写」必须显式带构建开关（--release 或 --build）。
# 为什么这么拆：旧实现里 --write-baseline 隐含重建，刚报出去的 SHA-256 会在几分钟后被另一个
# 同大小不同哈希的包悄悄替换（2026-11-06 真栽过一次：报出去的哈希和磁盘上的不是同一个）。
BASELINE_ONLY=0
if [ "$BASELINE" = 1 ] && [ "$RELEASE" = 0 ] && [ "$BUILD" = 0 ] && [ "$PUBLISH" = 0 ]; then
  BASELINE_ONLY=1
  if [ "$BUMP" = 1 ]; then
    printf '✗ --write-baseline 只回写模式不能与 --bump 同用（不构建就不会产生新版本号）\n' >&2
    exit 2
  fi
fi

# ---------------------------------------------------------------- 发布纪律（2026-11-14 拍板）
# 事故形态：源码改了但 versionCode 没涨 → 手机「检查更新」永远显示已是最新
# （`/api/update` 只认更大的 versionCode），新版本等于没发出去。
# 真源 = BUILD.md §0 的 `versionCode / Name` 基线行（该行本就由 --write-baseline 维护）。
# 「源码是否变了」由 git 提供：与最近一笔「发布」提交比 app/src 树，或 app/src 有未提交改动。
# 只拦 --publish；日常出包不受影响。
verify_version_bumped() {
  python3 - "$MODULE/build.gradle.kts" "$BUILD_MD" <<'PY'
import re, subprocess, sys

gradle, md = sys.argv[1], sys.argv[2]
src = open(gradle, encoding='utf-8').read()
vc = int(re.search(r'versionCode\s*=\s*(\d+)', src).group(1))
vn = re.search(r'versionName\s*=\s*"([^"]+)"', src).group(1)
base_md = open(md, encoding='utf-8').read()
m = re.search(r'versionCode\s*/\s*Name\s*\|\s*`?(\d+)`?', base_md)
if not m:
    sys.exit('✗ BUILD.md §0 读不到 `versionCode / Name` 基线行，无法校验发布纪律'
             '（先跑一次 --write-baseline 补上）')
base_vc = int(m.group(1))

def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True).stdout.strip()

last = git('log', '-1', '--format=%H', '--fixed-strings', '--grep=build(android): 发布 ')
if not last:
    print('· 发布纪律：历史里找不到上一笔发布提交，跳过「源码变了要涨号」校验')
    sys.exit(0)
prev = git('rev-parse', f'{last}:app/src')
cur = git('rev-parse', 'HEAD:app/src')
dirty = git('status', '--porcelain', '--', 'app/src')
changed = bool(dirty) or bool(prev) and prev != cur
if not changed:
    print(f'· 发布纪律：源码自上次发布（vc{base_vc}）未变')
    sys.exit(0)
if vc <= base_vc:
    sys.exit(
        f'✗ 发布纪律：源码有改动，但 versionCode 仍是 {vc}（基线 vc{base_vc}，{vn}）。\n'
        '  手机端 /api/update 只认更大的 versionCode，同号发布等于没发。\n'
        '  改法：用 ./build.sh --bump 自动涨号；确实不涨号请显式给 --no-bump。')
print(f'· 发布纪律：源码有改动，versionCode {base_vc} → {vc} ✓')
PY
}

# ---------------------------------------------------------------- 内置默认值自检（2026-11-27）
# 事故形态：客户端内置的地址 / token / 称呼已从源码挪进构建期配置（config.yaml 骨架入库、
# config.local.yaml 本机真值不入库 → BuildConfig.CLIENT_*）。
# 出包机上缺 config.local.yaml 时（换机器，或出公开包挪走后忘了挪回），包里会**静默**变成
# `ws://127.0.0.1:8320/ws` + 空 token：能装、能升级、签名正常、versionCode 正常，
# 既有检查全绿，装到手机上才发现连不上（空 token 还会被服务端 bind 闸拒掉）。
# 所以：出包后直接读 dex 验内置值，不符就地失败——绝不让一个连不上的包被报出 SHA-256。
verify_builtin_client_config() {
  python3 - "$APK" "$PUBLIC" <<'PY'
import re, sys, zipfile

apk, public = sys.argv[1], sys.argv[2] == '1'

def parse(path):
    """按 gradle 侧同一口径解析 client 块：只认顶层 client: 下的 key: value，去引号去注释。"""
    out = {}
    try:
        lines = open(path, encoding='utf-8').read().splitlines()
    except OSError:
        return out
    in_client = False
    for raw in lines:
        line = raw.split('#', 1)[0].rstrip()
        if not line.strip():
            continue
        if not line[0].isspace():
            in_client = line.strip() == 'client:'
            continue
        if not in_client or ':' not in line:
            continue
        k, v = line.split(':', 1)
        v = v.strip().strip('"\'')
        if v:
            out[k.strip()] = v
    return out

skel = parse('config.yaml')
local = parse('config.local.yaml')
expected = dict(skel)
expected.update(local)          # 与 gradle 一致：本机真值覆盖骨架

blob = b''
with zipfile.ZipFile(apk) as z:
    for n in z.namelist():
        if re.fullmatch(r'classes\d*\.dex', n):
            blob += z.read(n)

host, tok = expected.get('host', ''), expected.get('token', '')
lan = sorted({m.decode('utf-8', 'replace') for m in
              re.findall(rb'ws://(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+:\d+/ws', blob)})

print(f'· 内置默认值（来源 {"config.local.yaml" if local else "config.yaml 骨架"}）')
print(f'  host  {host or "<空>"}')
print(f'  token {"<已设置>" if tok else "<空>"}')
print(f'  包内内网地址 {len(lan)} 处')

fail = []
if host and host.encode('utf-8') not in blob:
    fail.append(f'包内找不到预期 host（{host}）：构建期注入没生效，或 BuildConfig 被缓存')
if tok and tok.encode('utf-8') not in blob:
    fail.append('包内找不到预期 token')
if public:
    if lan:
        fail.append('公开包内仍含内网地址：' + ', '.join(lan))
    if tok:
        fail.append('公开包不该带 token —— 出包前先 mv 走 config.local.yaml')
elif not local:
    fail.append('缺 config.local.yaml，包用的是骨架默认值（127.0.0.1 + 空 token），'
                '现场设备升级后会连不上。确实要出这种包请显式加 --public')
for f in fail:
    print(f'✗ {f}', file=sys.stderr)
sys.exit(1 if fail else 0)
PY
}

# ------------------------------------------------------------------ 发布纪律
if [ "$PUBLISH" = 1 ]; then
  verify_version_bumped
fi

# ------------------------------------------------------------------ 工具链环境
JH="${JAVA_HOME:-}"
if [ -z "$JH" ] || [ ! -x "$JH/bin/java" ]; then
  JH=""
  for c in "$TOOLS/jdk${JDK_VERSION}/Contents/Home" "$TOOLS/jdk${JDK_VERSION}"; do
    [ -x "$c/bin/java" ] && JH="$c" && break
  done
fi
[ -n "$JH" ] && [ -x "$JH/bin/java" ] \
  || { printf '✗ 找不到 JDK %s，先跑 ./setup-toolchain.sh\n' "$JDK_VERSION" >&2; exit 1; }

SDK="$TOOLS/android-sdk"
[ -f local.properties ] && SDK="$(sed -n 's/^sdk\.dir=//p' local.properties | head -1)"
[ -d "$SDK/platforms/android-34" ] \
  || { printf '✗ SDK 缺 platforms/android-34（%s）\n' "$SDK" >&2; exit 1; }
[ -f local.properties ] || printf 'sdk.dir=%s\n' "$SDK" > local.properties

export JAVA_HOME="$JH"
export ANDROID_HOME="$SDK"
export ANDROID_SDK_ROOT="$SDK"
export PATH="$JAVA_HOME/bin:$TOOLS/gradle-${GRADLE_VERSION}/bin:$PATH"

printf 'JAVA_HOME=%s\nANDROID_HOME=%s\n' "$JAVA_HOME" "$ANDROID_HOME"

# ------------------------------------------------------------ 回写 §0 基线（唯一入口）
# 只接受「已经确定的事实」：产物文件名、字节数、实测 SHA-256、版本号。
write_baseline() {  # $1=size $2=sha $3=vc $4=vn $5=产物文件名
python3 - "$@" <<'PY'
import re, sys
size, sha, vc, vn, named = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5]
p = 'BUILD.md'
s = open(p, encoding='utf-8').read()
before = s
s = re.sub(r'^\| 产物路径 \|.*$',
           f'| 产物路径 | `android/dist/{named}` |',
           s, count=1, flags=re.MULTILINE)
s = re.sub(r'^\| 大小 \|.*$',
           f'| 大小 | {int(size):,} B |', s, count=1, flags=re.MULTILINE)
s = re.sub(r'^\| SHA-256 \|.*$', f'| SHA-256 | `{sha}` |', s, count=1, flags=re.MULTILINE)
s = re.sub(r'^\| versionCode / Name \|.*$', f'| versionCode / Name | `{vc}` / `{vn}` |',
           s, count=1, flags=re.MULTILINE)
if s != before:
    open(p, 'w', encoding='utf-8').write(s)
    print('BUILD.md §0 基线已回写（产物路径 / 大小 / SHA-256 / versionCode-Name）')
else:
    print('BUILD.md §0 与实测一致，无需改动')
PY
}

# ------------------------------------------------------------------ 只回写基线（不构建）
# 这一支绝不调用 Gradle：只核磁盘上**已存在**的产物，任何一项对不上就报错退出，
# 不许自己再造一个包（避免「文档里的哈希」和「你手里那个包」不是同一个东西）。
if [ "$BASELINE_ONLY" = 1 ]; then
  read -r VC VN <<<"$(python3 - <<'PY'
import re
s = open('app/build.gradle.kts', encoding='utf-8').read()
print(re.search(r'versionCode = (\d+)', s).group(1),
      re.search(r'versionName = "([^"]+)"', s).group(1))
PY
)"
  REL_NAME="voice-app-${VN}-release-vc${VC}.apk"
  DBG_NAME="voice-app-${VN}-vc${VC}.apk"
  APK=""
  for c in "dist/$REL_NAME" "dist/$DBG_NAME"; do
    if [ -f "$c" ]; then APK="$c"; break; fi
  done
  if [ -z "$APK" ]; then
    printf '✗ 没有可回写的产物：dist/ 下既没有 %s 也没有 %s\n' "$REL_NAME" "$DBG_NAME" >&2
    printf '  先出包，再单独跑 --write-baseline 回写（--release 与 --write-baseline 不能同给）\n' >&2
    exit 1
  fi
  AAPT2="$(ls "$SDK"/build-tools/*/aapt2 2>/dev/null | sort -V | tail -1)" || AAPT2=""
  if [ -z "$AAPT2" ]; then
    printf '✗ 找不到 aapt2（%s/build-tools/*/aapt2）\n' "$SDK" >&2
    exit 1
  fi
  # 别写成 `| head -1`：本脚本开了 pipefail，aapt2 被 SIGPIPE 掐掉会返回 141，
  # 于是「读不到版本号」变成假失败。整体收下再取首行。
  BADGING="$("$AAPT2" dump badging "$APK" 2>/dev/null || true)"
  BADGING="${BADGING%%$'\n'*}"
  APK_VC="$(printf '%s' "$BADGING" | sed -n "s/.*versionCode='\([^']*\)'.*/\1/p")"
  APK_VN="$(printf '%s' "$BADGING" | sed -n "s/.*versionName='\([^']*\)'.*/\1/p")"
  if [ -z "$APK_VC" ] || [ -z "$APK_VN" ]; then
    printf '✗ 读不到 %s 的 versionCode/versionName，拒绝回写\n' "$APK" >&2
    exit 1
  fi
  if [ "$APK_VC" != "$VC" ] || [ "$APK_VN" != "$VN" ]; then
    printf '✗ 产物版本（vc%s / %s）与 app/build.gradle.kts（vc%s / %s）不一致，拒绝回写\n' \
      "$APK_VC" "$APK_VN" "$VC" "$VN" >&2
    exit 1
  fi
  verify_builtin_client_config
  SIZE="$(wc -c < "$APK" | tr -d ' ')"
  SHA="$(shasum -a 256 "$APK" | cut -d' ' -f1)"
  case "$APK" in
    *-release-vc*.apk) APK_KIND="release" ;;
    *)                 APK_KIND="debug" ;;
  esac
  printf '\n=== 产物（未构建，读磁盘现存文件）===\n'
  printf '提交    %s%s\n' "$HEAD_SHA" "$DIRTY"
  printf '类型    %s\n' "$APK_KIND"
  printf '交付    %s\n' "$(pwd)/$APK"
  printf '大小    %s B\n' "$SIZE"
  printf 'SHA-256 %s\n' "$SHA"
  printf '版本    versionCode %s / %s\n' "$VC" "$VN"
  write_baseline "$SIZE" "$SHA" "$VC" "$VN" "$(basename "$APK")"
  printf '权威 SHA-256 %s（BUILD.md §0 已写此值）\n' "$SHA"
  exit 0
fi

# ------------------------------------------------------------------ 版本号自增
if [ "$BUMP" = 1 ]; then
  BACKUP="$(mktemp -t build-gradle)"
  cp "$MODULE/build.gradle.kts" "$BACKUP"
  # 构建失败就还原版本号，避免「没出包却已经吃了版本号」
  trap '[ $? -eq 0 ] || { cp "$BACKUP" "$MODULE/build.gradle.kts"; printf "\n↩︎ 构建失败，已还原 versionCode/versionName\n"; }; rm -f "$BACKUP"' EXIT

  python3 - <<'PY'
import re
p = 'app/build.gradle.kts'
s = open(p, encoding='utf-8').read()
vc = int(re.search(r'versionCode = (\d+)', s).group(1)) + 1
name = re.search(r'versionName = "([^"]+)"', s).group(1)
parts = [int(x) for x in name.split('.')] + [0, 0, 0]
new_name = '.'.join(str(x) for x in parts[:2] + [parts[2] + 1])
s = re.sub(r'versionCode = \d+', f'versionCode = {vc}', s, count=1)
s = re.sub(r'versionName = "[^"]+"', f'versionName = "{new_name}"', s, count=1)
open(p, 'w', encoding='utf-8').write(s)
print(f'版本号 {name} → {new_name} / versionCode {vc}')
PY
  printf '（版本号已提升：记得把 %s/build.gradle.kts 一起提交，或用 --publish）\n' "$MODULE"
else
  printf '（版本号保持不变，要涨版本加 --bump）\n'
fi

# ------------------------------------------------------------------ 构建
if [ "$RELEASE" = 1 ]; then
  TASKS=":$MODULE:clean :$MODULE:assembleRelease"
else
  TASKS=":$MODULE:clean :$MODULE:assembleDebug"
fi
[ "$RUN_TEST" = 1 ] && TASKS="$TASKS :$MODULE:test"
# 公开包显式豁免 gradle 侧的「必须有 config.local.yaml」闸（包内不该带真值，走骨架默认值）。
GRADLE_ARGS=""
[ "$PUBLIC" = 1 ] && GRADLE_ARGS="-PrequireClientLocal=false"
printf '\n=== 构建 ===\n%s\n' "$TASKS"
./gradlew $TASKS $GRADLE_ARGS

# ------------------------------------------------------------------ 产物留痕
if [ "$RELEASE" = 1 ]; then
  APK_RAW="$MODULE/build/outputs/apk/release/app-release.apk"
  APK_DIR="$MODULE/build/outputs/apk/release"
else
  APK_RAW="$MODULE/build/outputs/apk/debug/app-debug.apk"
  APK_DIR="$MODULE/build/outputs/apk/debug"
fi
[ -f "$APK_RAW" ] || { printf '✗ 没找到 APK（%s）\n' "$APK_RAW" >&2; exit 1; }
VER="$(python3 - <<'PY'
import re
s = open('app/build.gradle.kts', encoding='utf-8').read()
print(re.search(r'versionCode = (\d+)', s).group(1),
      re.search(r'versionName = "([^"]+)"', s).group(1))
PY
)"
VC="${VER%% *}"
VN="${VER#* }"
# release 文件名带 `-release` 段：两种产物同 versionCode 时必须能区分（见 header）
APK_NAMED="voice-app-${VN}-vc${VC}.apk"
[ "$RELEASE" = 1 ] && APK_NAMED="voice-app-${VN}-release-vc${VC}.apk"
APK_BUILD="$APK_DIR/$APK_NAMED"
cp -f "$APK_RAW" "$APK_BUILD"

# 可提交交付目录：每种产物只留最新一份，且**只清同类**——
# 旧实现 `rm -f dist/*.apk` 会把另一种签名的包一起删掉（release 包被 debug 构建误伤）。
DIST_DIR="dist"
mkdir -p "$DIST_DIR"
if [ "$RELEASE" = 1 ]; then
  find "$DIST_DIR" -maxdepth 1 -type f -name '*-release-vc*.apk' -delete
else
  find "$DIST_DIR" -maxdepth 1 -type f -name '*.apk' ! -name '*-release-vc*.apk' -delete
fi
APK="$DIST_DIR/$APK_NAMED"
cp -f "$APK_BUILD" "$APK"

# 约定：dist 里每种只留最新一份（历史包留在 app/build/，不入库）
if [ "$RELEASE" = 1 ]; then
  APK_COUNT="$(find "$DIST_DIR" -maxdepth 1 -type f -name '*-release-vc*.apk' | wc -l | tr -d ' ')"
  APK_KIND="release"
else
  APK_COUNT="$(find "$DIST_DIR" -maxdepth 1 -type f -name '*.apk' ! -name '*-release-vc*.apk' | wc -l | tr -d ' ')"
  APK_KIND="debug"
fi
[ "$APK_COUNT" = 1 ] \
  || { printf '✗ dist 里有 %s 个 %s APK（约定每种只留最新一份）\n' "$APK_COUNT" "$APK_KIND" >&2; exit 1; }

verify_builtin_client_config

SIZE="$(wc -c < "$APK" | tr -d ' ')"
SHA="$(shasum -a 256 "$APK" | cut -d' ' -f1)"

TESTS=""
if [ "$RUN_TEST" = 1 ]; then
  TESTS="$(python3 - <<'PY'
import glob, xml.etree.ElementTree as ET
t = f = e = 0
for p in glob.glob('app/build/test-results/testDebugUnitTest/*.xml'):
    r = ET.parse(p).getroot()
    t += int(r.get('tests', 0)); f += int(r.get('failures', 0)); e += int(r.get('errors', 0))
print(f'{t} 条（失败 {f} / 错误 {e}）')
PY
)"
fi

printf '\n=== 产物 ===\n'
printf '提交    %s%s\n' "$HEAD_SHA" "$DIRTY"
printf '类型    %s\n' "$APK_KIND"
printf '交付    %s\n' "$(pwd)/$APK"
printf '（构建缓存：%s）\n' "$(pwd)/$APK_BUILD"
printf '大小    %s B\n' "$SIZE"
printf 'SHA-256 %s\n' "$SHA"
printf '版本    versionCode %s / %s\n' "$VC" "$VN"
[ -n "$TESTS" ] && printf '单测    %s\n' "$TESTS"

# ------------------------------------------------------------------ 回写 §0 基线
# 默认只打印、不落盘：构建不该顺手改一个已跟踪的文档（那会让工作树必然变脏）。
# 需要更新基线时显式给 --write-baseline（--publish 隐含）；这里已经是「构建 + 回写」路径，
# 所以回写后再打印一次权威 SHA-256，让「文档里的值」和「你手里这个包」一眼能对上。
if [ "$BASELINE" = 1 ]; then
  write_baseline "$SIZE" "$SHA" "$VC" "$VN" "$APK_NAMED"
  printf '权威 SHA-256 %s（BUILD.md §0 已写此值）\n' "$SHA"
else
  printf '（BUILD.md §0 未回写：加 --write-baseline 才更新基线；只回写不重建请单独用它）\n'
fi

# ------------------------------------------------------------------ 发布
# 只提交本次发版必然变化的两个文件（版本号 + 基线）；APK 在 dist/ 已被 gitignore，
# 留在本地磁盘交付，不进提交。不碰工作区其他改动。
if [ "$PUBLISH" = 1 ]; then
  printf '\n=== 发布 ===\n'
  # 只允许本次出包必然产生的改动进提交；别的改动先让人处理掉
  verify_commit_scope
  git add "$MODULE/build.gradle.kts" BUILD.md
  git commit -m "build(android): 发布 $(basename "$APK")"
  git push
  printf '已 push：%s\n' "$(git rev-parse --short HEAD)"
fi

# ------------------------------------------------------------------ 装包
if [ "$INSTALL" = 1 ]; then
  ADB="$SDK/platform-tools/adb"
  [ -x "$ADB" ] || { printf '✗ 缺 adb（%s）\n' "$ADB" >&2; exit 1; }
  printf '\n=== 装包 ===\n'
  "$ADB" install -r "$APK"
fi
