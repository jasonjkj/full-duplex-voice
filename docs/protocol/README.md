# WS 协议契约目录

契约唯一真源：[voice-ws-v1.yaml](voice-ws-v1.yaml)。
校验器：`python3 scripts/ops/protocol-check.py`（断言清单见脚本文件头，已挂 pre-commit）。

## 常量同步：没有单一更新入口，只有检查入口

`TARGET_RATE` / `FRAME_SAMPLES` 这类「两端必须逐字一致」的常量，**物理上有 4 份副本**，
没有任何「改一处自动同步」的机制。上行帧长在开麦那一刻就被 `AudioWorklet` / `AudioRecord`
的缓冲固定，`ready` 到达前已经定死，无法在运行时按下发值替换切包粒度。改帧长必须手工同步这 4 处：

| 位置 | 角色 |
|---|---|
| `docs/protocol/voice-ws-v1.yaml` → `constants:` | 契约声明（人与检查器共同的锚点） |
| `config.yaml` → `audio.in.sample_rate` / `frame_ms` | 服务端运行时真源 |
| `android/.../protocol/Wire.kt` → `TARGET_RATE` / `FRAME_SAMPLES` | 安卓运行时值 |
| `web/src/voice.ts` → `TARGET_RATE` / `FRAME_SAMPLES` | 网页运行时值 |

**唯一检查入口**（改完必须跑；pre-commit 的触发面已覆盖上述全部路径）：

```bash
python3 scripts/ops/protocol-check.py           # 绿 = 四份互相自洽
python3 scripts/ops/protocol-check-selftest.py  # 变异自测：证明改坏会红，而不是只证明现在绿
```

只会报两种错：

- `常量 X 不一致：契约=… android=… / web=…` —— 客户端与契约漂移；
- `上行帧长不一致：android|web FRAME_SAMPLES=… ≠ config.yaml audio.in AHz × Bms = …` —— 配置与两端漂移。

**不要**改成运行时读 `ready.client.frame_ms`：采集缓冲在握手前已固定，下发值改不了切包粒度；
也不要为单个常量引入代码生成。当前形态是「多副本 + fail-closed 检查器」，
代价是漏改会红（提交被拦），不会静默错位。

## 部署口径（Web）

Web 编译产物清单由 `python3 scripts/ops/check-web-build.py --list` 从 `web/src/*.ts` 推导
（不再手写模块名与个数）；页面入口是 `app/static/voice.js`，
[voice.html](../../app/static/voice.html) 的脚本标签是 `<script type="module" src="voice.js">`
（带加载失败兜底提示）。

**部署/换机器前必须 `cd web && npm run build`**，且要把 `--list` 列出的全部模块一起发布到
`app/static/` —— 只发 `voice.html` 或漏发任一模块会白屏（模块解析 404）。`app/static/*.js` 是编译产物、不入库；
`web/node_modules` 缺失时先 `npm ci`。

三道拦网（2026-11-05 加）：

- `scripts/ops/check-web-build.py`：产物清单从 `tsc --listEmittedFiles` 动态读取（不再手写模块名单），
  缺失/比 `web/src` 旧即失败，并打印修复命令；`--build` 自动先构建。
- `scripts/ops/serve-lan.py`：起服务前跑上面的检查，**fail-closed**（缺产物就不起，避免"能连但白屏"）。
- `scripts/ops/smoke-web.sh`：干净目录（无产物、无 node_modules 实体）→ 构建 → 起服务 →
  断言 `/` 与 `--list` 列出的每个模块产物全 200。

## 已知缺口（未修 / 已修记录）

| 缺口 | 现状 | 前置 |
|---|---|---|
| ~~`reset` 不轮换会话~~ | **已修**（`2dcc83d`）：reset 重签 `web:/android:uuid`，随 `state(v=idle)` 帧带 `session_id`（取协议既有字段，未新增事件）；客户端采纳该字段——Android `SessionKey.adopt` 早已具备，Web 于 2026-11-22 补 `adoptSessionId`（见 `web/src/voice.ts` 的 `session.state` 分支） | 无 |
| ~~客户端 `session_id` 未加命名空间~~ | **已修**（`dbb6b38`）：客户端只给叶子 token（`[A-Za-z0-9_-]{1,64}`），前缀由服务端按 `hello.client` 补 `web:` / `android:`（未知/缺失 → `srv:`）；跨端前缀拒收；非法 id 丢弃并新签发（不握手失败，沿用「畸形不炸」） | 无 |
| ~~`WEB_CHANGED` 未含 `app/static/voice.html`~~ | **已修**（`72e325f`）：实测 `scripts/hooks/pre-commit` 触发面含 `app/static/voice.html`（只改 script 标签也会强制 build/校验） | 无 |
| ~~会话恢复去重基准写反~~ | **已修**（`8a7cab5`）：`asr/core/filters.py` 是「完全相等即丢」，restore 不再把历史末句写进 `last_transcript`（原注释因果反了，会把重连后第一次复述吞掉）；基准只在本连接内逐轮推进 | 无 |
