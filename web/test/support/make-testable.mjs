/**
 * 测试基建：把编译产物 voice.js 复制成带导出表的 voice.testable.js。
 *
 * 为什么需要这一层：`src/voice.ts` 至今没有把音频 IO 导出（它是单文件客户端，
 * 所有函数都是模块内私有）。测试要在**不改源码**的前提下触达这些函数，
 * 只能在编译产物末尾追加一条 export 语句 —— 源码一行不动。
 *
 * 这一层是临时的：等 voice.ts 的音频 IO 真正抽成 `src/audio.ts` 之后，
 * 测试应当直接 import 新模块，届时删掉本脚本与 tsconfig.audio-test.json。
 *
 * 失败即显式报错：若某个函数被改名/删除，本脚本立刻失败（而不是静默少测几条）。
 */
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, "..", "..");
const built = join(root, ".test-build-audio", "voice.js");
const out = join(root, ".test-build-audio", "voice.testable.js");

/** 本测试覆盖的模块内私有函数（与 voice.ts 当前实现一一对应） */
const EXPORTS = [
  // 逐句字幕（P1-2）
  "appendAiText",
  "markSentenceText",
  "setSpeakingSentence",
  // 下行播放
  "scheduleBuffer",
  "stopPlayback",
  "cancelPlaybackDone",
  "schedulePlaybackDone",
  "playPcmPiece",
  "decodeAndPlay",
  "concatChunks",
  "parsePcmMime",
  "handleAudioFrame",
  // 提示音 / 思考滴答
  "ensurePlayCtx",
  "cueTone",
  "playCue",
  "thinkTickOnce",
  "startThinkingTicks",
  "stopThinkingTicks",
  // 上行采集
  "startCapture",
  "stopCapture",
  "toggleMic",
  "onPcmFrame",
];

if (!existsSync(built)) {
  throw new Error(`缺少编译产物：${built}（先跑 tsc -p tsconfig.audio-test.json）`);
}

const src = readFileSync(built, "utf8");
const missing = EXPORTS.filter(
  (name) => !new RegExp(`(^|\\n)((async\\s+)?function|class|const|let|var)\\s+${name}\\b`).test(src),
);
if (missing.length) {
  throw new Error(
    `voice.js 里找不到这些声明：${missing.join(", ")}。` +
      `源码可能已改名或已抽走 —— 请同步更新 test/support/make-testable.mjs 的 EXPORTS。`,
  );
}

writeFileSync(out, `${src}\nexport { ${EXPORTS.join(", ")} };\n`);
console.log(`[audio-fixture] ${EXPORTS.length} 个函数已导出 → ${out}`);
