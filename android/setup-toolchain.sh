#!/bin/sh
# 一次性工具链准备：JDK17 + Android SDK(34) + Gradle 8.7
#
# 产物全部装在 ~/toolchain，不污染系统目录、不需要 sudo。
# 已经用 Homebrew 装过 openjdk@17 / gradle 的会直接复用。
set -e
TOOLS="$HOME/toolchain"
mkdir -p "$TOOLS"

# ---------------------------------------------------------------- 1) JDK 17
# 优先级：已有 JAVA_HOME > brew openjdk@17 > ~/toolchain 里的 tarball
if [ -x "$JAVA_HOME/bin/java" ]; then
  echo "JDK: 复用 JAVA_HOME=$JAVA_HOME"
elif [ -x /opt/homebrew/opt/openjdk@17/bin/java ]; then
  JAVA_HOME=/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home
  [ -x "$JAVA_HOME/bin/java" ] || JAVA_HOME=/opt/homebrew/opt/openjdk@17
  export JAVA_HOME
  echo "JDK: 复用 Homebrew openjdk@17 -> $JAVA_HOME"
else
  cd "$TOOLS"
  if [ ! -x jdk17/Contents/Home/bin/java ]; then
    if [ ! -f jdk17.tar.gz ] || [ "$(wc -c < jdk17.tar.gz)" -lt 100000000 ]; then
      echo "下载 Temurin JDK17（约 190MB，慢）…"
      curl -fL --retry 5 --retry-all-errors -o jdk17.tar.gz \
        "https://api.adoptium.net/v3/binary/latest/17/ga/mac/aarch64/jdk/hotspot/normal/eclipse"
    fi
    rm -rf jdk17 jdk-17*
    tar xzf jdk17.tar.gz
    mv jdk-17*jdk jdk17 2>/dev/null || mv jdk-17* jdk17
  fi
  JAVA_HOME="$TOOLS/jdk17/Contents/Home"
  export JAVA_HOME
fi
PATH="$JAVA_HOME/bin:$PATH"
export PATH
java -version

# ---------------------------------------------------------------- 2) Android SDK
SDK="$TOOLS/android-sdk"
mkdir -p "$SDK"
# cmdline-tools 必须是 .../cmdline-tools/latest/bin/sdkmanager 这个布局
if [ -d "$SDK/cmdline-tools/cmdline-tools" ] && [ ! -d "$SDK/cmdline-tools/latest" ]; then
  mv "$SDK/cmdline-tools/cmdline-tools" "$SDK/cmdline-tools/latest"
fi
if [ ! -x "$SDK/cmdline-tools/latest/bin/sdkmanager" ]; then
  echo "缺少 cmdline-tools。请从 https://developer.android.com/studio#command-line-tools-only 下载"
  echo "commandlinetools-mac-*.zip 并解压到 $SDK/cmdline-tools/latest/"
  exit 1
fi
yes | "$SDK/cmdline-tools/latest/bin/sdkmanager" --sdk_root="$SDK" --licenses >/dev/null 2>&1 || true
"$SDK/cmdline-tools/latest/bin/sdkmanager" --sdk_root="$SDK" \
  "platform-tools" "platforms;android-34" "build-tools;34.0.0"

# ---------------------------------------------------------------- 3) Gradle 8.7
if command -v gradle >/dev/null 2>&1 && gradle --version 2>/dev/null | grep -q "Gradle 8"; then
  GRADLE_BIN="$(command -v gradle)"
  echo "Gradle: 复用 $GRADLE_BIN"
else
  cd "$TOOLS"
  if [ ! -x gradle-8.7/bin/gradle ]; then
    if [ ! -f gradle-8.7-bin.zip ] || [ "$(wc -c < gradle-8.7-bin.zip)" -lt 100000000 ]; then
      echo "下载 Gradle 8.7（约 130MB，慢）…"
      curl -fL --retry 5 --retry-all-errors -o gradle-8.7-bin.zip \
        https://services.gradle.org/distributions/gradle-8.7-bin.zip
    fi
    rm -rf gradle-8.7
    unzip -q -o gradle-8.7-bin.zip
  fi
  ln -sfn "$TOOLS/gradle-8.7" "$TOOLS/gradle"
  GRADLE_BIN="$TOOLS/gradle/bin/gradle"
fi
"$GRADLE_BIN" --version | head -5

# ---------------------------------------------------------------- 4) local.properties
cd "$(dirname "$0")"
echo "sdk.dir=$SDK" > local.properties
echo "local.properties: sdk.dir=$SDK"

echo TOOLCHAIN_DONE
