pluginManagement {
    repositories {
        google()
        mavenCentral()
        gradlePluginPortal()
    }
}

dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        // 阿里云代理放前面：本机直连 Google Maven / Maven Central 实测只有 55KB/s
        // 且偶发 HTTP/2 PROTOCOL_ERROR，material 这类 aar 拖不动。
        // 两个 cnode/google 代理都由阿里云同步官方产物，命中失败会自动落到下面的官方源。
        maven { url = uri("https://maven.aliyun.com/repository/google") }
        maven { url = uri("https://maven.aliyun.com/repository/public") }
        google()
        mavenCentral()
    }
}

rootProject.name = "ZhiqiuVoice"
include(":app")
