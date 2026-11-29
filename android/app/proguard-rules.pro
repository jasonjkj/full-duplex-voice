# 知秋语音客户端：无反射、无自定义 ClassLoader，规则保持最小化
-dontwarn okhttp3.**
-dontwarn okio.**
-keepattributes Signature
-keepclassmembers class com.zhiqiu.voice.** {
    public <init>(...);
}
