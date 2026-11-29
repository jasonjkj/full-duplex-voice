// 根构建脚本：只声明插件版本，不承载业务逻辑（AGP 8.5.2 + Kotlin 1.9.24 + Gradle 8.7）
plugins {
    id("com.android.application") version "8.5.2" apply false
    id("org.jetbrains.kotlin.android") version "1.9.24" apply false
    // 视觉审查：Paparazzi（layoutlib 离线渲染 XML 布局 → PNG）。
    // 只挂测试侧，不参与 assembleRelease 的产物与签名。
    id("app.cash.paparazzi") version "1.3.5" apply false
}
