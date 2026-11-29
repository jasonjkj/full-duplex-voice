# 豆包全双工语音服务（自建）

自建的全双工语音对话服务：WebSocket 接入、能量 VAD 切句、可插拔 ASR / LLM / TTS、
打断与代播仲裁，附 Android 客户端与网页前端。

## 快速开始

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
mkdir -p .local && cp .env.example .local/gateway.env
# 按 .local/gateway.env 注释填值
python3 -m gateway.bff serve
```

浏览器打开 `http://127.0.0.1:8320`。

### LLM

默认 `provider: openai`，可接任意 OpenAI 兼容端点。在 `.local/gateway.env` 填：

```
LLM_BASE_URL=https://your-endpoint/v1/chat/completions
LLM_API_KEY=...
LLM_MODEL=...
```

`python3 -m gateway.bff check-config` 可做配置体检；也可在 `config.yaml` 切到 `ark`
或 `fake`。

### ASR / TTS

- TTS 默认 `edge-direct`，依赖 `edge-tts`（LGPL-3.0，需联网）。
- ASR 默认 `volc-plan-asr`，需要 `ARK_AGENTPLAN_API_KEY`；没有密钥时可在 `config.yaml`
  切到 A 档 `sensevoice`（需自行安装可选依赖与模型）。

### Android

```bash
cd android && ./gradlew :app:assembleDebug
```

在 App 设置页填服务地址与 token。公开版 manifest 关闭了明文 ws；局域网调试请改用 TLS
反向代理，或在本地构建中开启 `usesCleartextTraffic`。

## 架构

`gateway`（接入）/ `session`（编排）/ `vad` / `asr` / `llm` / `tts` / `audio` /
`common`（叶子）。provider 目录扫描即注册，能力与策略分离。

## 安全边界

只暴露对话面，不暴露工具/终端。token 走环境变量，`.local/` 不入库。

## 许可

MIT。第三方组件许可见 `THIRD_PARTY_NOTICES.md`，LGPL 文本在 `LICENSES/`。
