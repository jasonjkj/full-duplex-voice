"""热词表：词源可插拔（`asr/hotwords/*.txt`）+ 手填（config）+ 两种投喂格式。

**为什么要单独一个模块**：同一份"偏置素材"要被两种 ASR 用（火山 `corpus.context`
要转义 JSON、whisper 要 `initial_prompt` 纯文本），拼接/预算/去重只该有一份实现。
引擎只负责"选来源、调格式"，不再关心格式细节。

**插文件即注册**：`asr/hotwords/` 下任何 `.txt` 都会被加载（文件名=类别，仅用于日志）；
一行一个词，`#` 开头与空行忽略；读盘按 mtime 缓存，改词**不用重启**。
目录不存在 / 文件坏了 → 当空词表，**不抛错**（运行期 fail-open：识别不能因为词表挂掉）。

**预算**：火山双向流式 `corpus.context` 上限 100 tokens。超预算只丢**尾部**的词，
绝不产出半个 JSON（半个 JSON 会被服务端判为参数错误，整句识别直接失败）。
"""
from __future__ import annotations

import json
from pathlib import Path

#: 默认词表目录（相对仓库根）。缺目录 = 没有预制词，不是错误。
HOTWORD_DIR = Path(__file__).resolve().parents[1] / "hotwords"

#: mtime 缓存：path → (mtime_ns, words)。开流时只 stat，不重复读盘。
_CACHE: dict[str, tuple[int, list[str]]] = {}


def clear_cache() -> None:
    """测试用：丢掉 mtime 缓存（正常链路不需要）。"""
    _CACHE.clear()


def _parse(text: str) -> list[str]:
    """一行一词；`#` 注释与空行跳过；行内多余空白去掉。"""
    out: list[str] = []
    for raw in text.splitlines():
        word = raw.strip()
        if not word or word.startswith("#"):
            continue
        out.append(word)
    return out


def load_dir(path: Path | None = None) -> list[str]:
    """加载目录下所有 `.txt`（按文件名排序，保证顺序稳定）；坏文件跳过。"""
    base = Path(path) if path is not None else HOTWORD_DIR
    if not base.is_dir():
        return []
    words: list[str] = []
    for f in sorted(base.glob("*.txt")):
        try:
            mtime = f.stat().st_mtime_ns
            hit = _CACHE.get(str(f))
            if hit and hit[0] == mtime:
                words.extend(hit[1])
                continue
            # utf-8-sig：Windows 记事本/PowerShell 默认写 UTF-8 BOM，
            # 不剥掉会让第一个词变成"﻿霞鹜文楷"（带零宽字符），热词静默失效。
            parsed = _parse(f.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            continue                        # 读不了/编码坏：当没有，不给识别添新故障点
        _CACHE[str(f)] = (mtime, parsed)
        words.extend(parsed)
    return words


def merge(*groups: list[str] | None) -> list[str]:
    """多来源合并：前面的优先，去重保序（手填词永远排在预制词前面）。"""
    seen: set[str] = set()
    out: list[str] = []
    for group in groups:
        for word in group or []:
            w = str(word).strip()
            if not w or w in seen:
                continue
            seen.add(w)
            out.append(w)
    return out


def trim(words: list[str], budget: int) -> list[str]:
    """按预算从尾部截断（`len(w)+2` 近似引号与分隔开销）。"""
    out: list[str] = []
    used = 0
    for w in words:
        used += len(w) + 2
        if used > budget:
            break
        out.append(w)
    return out


def to_volc_context(words: list[str], budget: int) -> str | None:
    """火山 `request.corpus.context`：**转义 JSON 字符串**，没词 → None。

    实测（2026-11-16）：必须是 `{"hotwords":[{"word":"…"}]}` 这种字符串；
    传纯文本会被判参数错误（internal error），放顶层 `corpus` 则被静默忽略。
    """
    kept = trim(words, budget)
    if not kept:
        return None
    return json.dumps({"hotwords": [{"word": w} for w in kept]}, ensure_ascii=False)


def to_prompt_words(words: list[str], budget: int) -> str:
    """whisper `initial_prompt` 的专名段：顿号连接（不含历史，历史由调用方拼）。"""
    return "、".join(trim(words, budget))
