plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    // 视觉审查（本机无真机/模拟器时离线出图）；只新增测试任务，不动出包链路。
    id("app.cash.paparazzi")
}

// release 签名材料**不入库**（2026-11-27 拍板改口径，取代「keystore 与口令一并入库」）。
// 口令与 keystore 路径一律从环境变量读，本机兜底 `../.local/signing.env`（KEY=VALUE，整目录 gitignore）：
//   ZHIQIU_KEYSTORE_FILE / ZHIQIU_KEYSTORE_PASSWORD / ZHIQIU_KEY_ALIAS / ZHIQIU_KEY_PASSWORD
// debug 包**不要求**这些值（签名只影响 assembleRelease / bundleRelease）；
// release 包缺任何一项 → 配置期失败，绝不静默产出「各机 debug key 签的」包（那是覆盖安装失败的根因）。
val signingEnvFile = rootProject.file("../.local/signing.env")
fun signingValue(key: String): String? {
    val fromEnv = System.getenv(key)?.trim()
    if (!fromEnv.isNullOrEmpty()) return fromEnv
    if (!signingEnvFile.isFile) return null
    return signingEnvFile.readLines()
        .map { it.substringBefore('#').trim() }
        .firstOrNull { it.startsWith("$key=") }
        ?.substringAfter('=')
        ?.trim()?.trim('"', '\'')
        ?.takeIf { it.isNotEmpty() }
}

val signingKeys = listOf(
    "ZHIQIU_KEYSTORE_FILE", "ZHIQIU_KEYSTORE_PASSWORD",
    "ZHIQIU_KEY_ALIAS", "ZHIQIU_KEY_PASSWORD",
)
val signingValues: Map<String, String?> = signingKeys.associateWith { signingValue(it) }
val signingMissing: List<String> = signingKeys.filter { signingValues[it] == null }

// ---- 客户端内置默认值：不再写死在 Prefs.kt ----
// 两层：android/config.yaml（骨架，入库）+ android/config.local.yaml（本机真值，不入库）。
// 合并口径 **逐键覆盖**：local 里没写的键仍取骨架值 —— 与 build.sh 出包后的 dex 校验
// （`expected = dict(skel); expected.update(local)`）严格一致。
// 2026-11-27 修：旧实现是「local 存在就整份取代骨架」，local 只写 host 时 token/nickname
// 会掉到本文件的硬编码 fallback，而不是骨架里的值 → 与 build.sh 的期望值不一致（自检误报）。
// 极简行解析，只认 `client:` 下一层扁平键；不引 yaml 库（三个键不值得多一个构建期依赖）。
fun parseClient(file: java.io.File): Map<String, String> {
    val parsed = linkedMapOf<String, String>()
    var inClient = false
    file.readLines().forEach { raw ->
        val line = raw.substringBefore('#').trimEnd()
        if (line.isBlank()) return@forEach
        // 顶层键（无缩进）：只关心 client:
        if (!line.first().isWhitespace()) {
            inClient = line.trim() == "client:"
            return@forEach
        }
        if (!inClient) return@forEach
        val sep = line.indexOf(':')
        if (sep <= 0) return@forEach
        val key = line.substring(0, sep).trim()
        val value = line.substring(sep + 1).trim().trim('"', '\'')
        if (value.isNotBlank()) parsed[key] = value
    }
    return parsed
}

val skeletonFile = rootProject.file("config.yaml")
val localFile = rootProject.file("config.local.yaml")
if (!skeletonFile.isFile) {
    error("缺少 ${skeletonFile.path}：客户端默认值无来源。骨架应入库；本机真值放 config.local.yaml。")
}
val clientDefaults: Map<String, String> =
    parseClient(skeletonFile) + (if (localFile.isFile) parseClient(localFile) else emptyMap())

/** 构建期常量转 Kotlin 字面量：转义反斜杠与双引号，避免地址里带引号打挂编译。 */
fun clientLiteral(value: String): String =
    "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

fun clientDefault(key: String, fallback: String): String =
    clientDefaults[key]?.takeIf { it.isNotBlank() } ?: fallback

// 出包自检（Windows 也生效）：缺 config.local.yaml 时包里是 127.0.0.1 + 空 token，
// 能装、能升级、签名正常，装上才发现连不上。build.sh 有出包后 dex 校验，但它是 bash，
// Windows 走 gradlew.bat 时那条保护是空的 —— 所以把同一道闸放在 gradle 侧。
// 只拦 assemble*（不拦 IDE sync / test）；公开包用 -PrequireClientLocal=false 显式豁免。
//   自用包：./gradlew :app:assembleDebug                 （缺 local → 失败）
//   公开包：./gradlew :app:assembleRelease -PrequireClientLocal=false
val requireClientLocal = (project.findProperty("requireClientLocal") as String?)?.toBoolean() ?: true
// 提示信息一律 ASCII：Windows 控制台是 GBK，中文在这里会输出成乱码（实测）。
gradle.taskGraph.whenReady {
    if (requireClientLocal && !localFile.isFile && allTasks.any { it.name.startsWith("assemble") }) {
        throw GradleException(
            "Missing android/config.local.yaml -> the APK would ship with 127.0.0.1 + empty token " +
                "and cannot connect from a phone.\n" +
                "  Self-use build: create android/config.local.yaml (host / token / nickname), " +
                "see android/BUILD.md.\n" +
                "  Public build:  confirm no real values are wanted, then pass " +
                "-PrequireClientLocal=false to skip this check."
        )
    }
    // 签名材料已移出仓（只从 env / .local/signing.env 读）：debug 包不拦，出 release 包缺值就硬失败。
    val releaseTask = Regex("""^(assemble|bundle|package)[A-Za-z]*Release$""")
    if (signingMissing.isNotEmpty() && allTasks.any { releaseTask.matches(it.name) }) {
        throw GradleException(
            "Missing release signing material: " + signingMissing.joinToString(", ") + "\n" +
                "  Set them as environment variables, or write KEY=VALUE lines into .local/signing.env (gitignored).\n" +
                "  Required: ZHIQIU_KEYSTORE_FILE (path to .jks, keep it outside the repo), " +
                "ZHIQIU_KEYSTORE_PASSWORD, ZHIQIU_KEY_ALIAS, ZHIQIU_KEY_PASSWORD.\n" +
                "  Debug builds (assembleDebug) do not need these values."
        )
    }
}

// 把两个 yaml 声明成 GenerateBuildConfig 的输入。
// 不声明的话：改了 config.local.yaml 再出包，gradle 认为 BuildConfig 仍是 UP-TO-DATE，
// 打出来的包还是旧地址/旧 token —— 表现像「改了没生效」，比构建失败更难查。
tasks.withType<com.android.build.gradle.tasks.GenerateBuildConfig>().configureEach {
    inputs.files(
        listOf(rootProject.file("config.yaml"), rootProject.file("config.local.yaml"))
            .filter { it.isFile }
    ).withPropertyName("clientConfigFiles").optional()
}

android {
    namespace = "com.zhiqiu.voice"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.zhiqiu.voice"
        minSdk = 26
        targetSdk = 34
        versionCode = 53
        versionName = "1.4.37"

        // 客户端默认值（见文件头 clientDefaults）：只在这里注入，Prefs 里不再有字面量。
        // 正常值写在 android/config.yaml（入库、自解释）；这里的 fallback 只在**键缺失/写错**时生效，
        // 是防御不是真源 —— 改默认值请改 config.yaml，别改这里。
        // host 的兜底用 127.0.0.1 占位：合法 URL、连不上但不崩（okhttp 对空 url 直接抛异常）。
        buildConfigField("String", "CLIENT_HOST", clientLiteral(clientDefault("host", "ws://127.0.0.1:8320/ws")))
        buildConfigField("String", "CLIENT_TOKEN", clientLiteral(clientDefault("token", "")))
        buildConfigField("String", "CLIENT_NICKNAME", clientLiteral(clientDefault("nickname", "朋友")))
    }

    signingConfigs {
        create("release") {
            // 值缺失时留空，由下面的 taskGraph.whenReady 在真正出 release 包时硬失败。
            signingValues["ZHIQIU_KEYSTORE_FILE"]?.let { storeFile = rootProject.file(it) }
            storePassword = signingValues["ZHIQIU_KEYSTORE_PASSWORD"]
            keyAlias = signingValues["ZHIQIU_KEY_ALIAS"]
            keyPassword = signingValues["ZHIQIU_KEY_PASSWORD"]
        }
    }

    buildTypes {
        release {
            // 2026-11-14 开启（排序文档 #23）：此前 release 未混淆，5.35MB / multidex；
            // 分发物就是 release（dist/ 里 *-release-vcNN.apk），混淆 + 资源压缩直接决定用户下载体积。
            // 规则见 app/proguard-rules.pro（无反射、无自定义 ClassLoader，只 keep 构造与 okhttp 告警）。
            isMinifyEnabled = true
            isShrinkResources = true
            signingConfig = signingConfigs.getByName("release")
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }

    buildFeatures {
        viewBinding = true
        // 设置页要显示当前版本，靠 BuildConfig 打进去（AGP 8 起默认关闭）
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    lint {
        // 既有 error 已清零（MicCapture 权限 / themes NewApi / manifest dataSync 权限），
        // 恢复门禁：再冒出 error 就让构建失败；warning 仍只报告、不阻断。
        abortOnError = true
        // release 构建在 Mac 上出包频率低但耗时明显，日常 assembleDebug 不需要重复跑全量 lint，
        // 真要出包前单独执行 `./gradlew :app:lintRelease`。
        checkReleaseBuilds = false
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.recyclerview:recyclerview:1.3.2")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")

    // Material Components：现成 UI 框架，样式/形态/深色模式全部由 Material3 主题接管，
    // 不在本项目里手写色值与 shape（手写必然不一致且难维护）。
    // 1.12.0 要求 compileSdk 34 + androidx.appcompat 1.6+，与本项目配置匹配。
    implementation("com.google.android.material:material:1.12.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20231013")
}

// ---------------------------------------------------------------- 视觉审查出图
// 本机没有真机也没有模拟器：用 Paparazzi（layoutlib）把 XML 布局离线渲染成 PNG。
// 截图用例在 src/test/java/com/zhiqiu/voice/screenshot/，只走测试侧，不动产物与签名。
//
// 一条命令：./gradlew :app:renderScreenshots
//   → recordPaparazziDebug 按确定性文件名写 app/src/test/snapshots/images/
//   → 本任务改名搬到 仓根/docs/screenshots/（文件名 = 页面 + 视口 + 主题）
//
// 隔离（2026-11-07 实测）：layoutlib 有进程内静态状态，同一个 JVM 里先跑过别的截图类
// 会让开关拇指/下拉箭头的亚像素 AA 变化（设置页快照哈希 67162d… → 747b33…）。
// 所以 Paparazzi 任务 `forkEvery = 1`（每个测试类独立 JVM）。
// 注意：不要在 testDebugUnitTest 上 exclude 截图类 —— Paparazzi 的 record/verify 任务会
// 复制该任务的过滤条件，一排除就连出图任务也跑不到用例（表现为 NO-SOURCE 且不报错）。
tasks.withType<Test>().configureEach {
    if (name.startsWith("recordPaparazzi") || name.startsWith("verifyPaparazzi")) {
        forkEvery = 1
    }
}

val renderScreenshots = tasks.register<Copy>("renderScreenshots") {
    group = "verification"
    description = "把设置页/对话页/会话页渲染成 360dp PNG（docs/screenshots/）"
    dependsOn("recordPaparazziDebug")
    val snapshots = layout.projectDirectory.dir("src/test/snapshots/images")
    // include 用「以 _<快照名>.png 结尾」精确匹配：避免 font13 / advanced 等变体被宽 glob 串到同一张。
    // v3 名字带 `-v3-`：v1（旧设置页结构）与 v2（首版展平）的图留在 docs/screenshots/ 里做逐版对比，不覆盖。
    mapOf(
        "*_settings-v3-360dp-light.png" to "settings-v3-360dp-light.png",
        "*_settings-v3-360dp-dark.png" to "settings-v3-360dp-dark.png",
        "*_settings-v3-advanced-360dp-light.png" to "settings-v3-advanced-360dp-light.png",
        "*_settings-v3-360dp-light-font13.png" to "settings-v3-360dp-light-font13.png",
        "*_settings-v3-360dp-light-font13-advanced.png" to "settings-v3-360dp-light-font13-advanced.png",
        "*_chat-v3-360dp-light.png" to "chat-v3-360dp-light.png",
        "*_chat-v3-360dp-light-filled.png" to "chat-v3-360dp-light-filled.png",
        "*_chat-v3-360dp-light-call.png" to "chat-v3-360dp-light-call.png",
        "*_sessions-v3-360dp-light.png" to "sessions-v3-360dp-light.png",
    ).forEach { (pattern, target) ->
        from(snapshots) {
            include(pattern)
            rename { target }
        }
    }
    into(rootProject.layout.projectDirectory.dir("../docs/screenshots"))
}
