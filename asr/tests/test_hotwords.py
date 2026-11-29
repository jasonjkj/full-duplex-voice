"""热词表模块：词源可插拔（目录文件）+ 手填合并 + 两种投喂格式。

原则（2026-11-16 拍板）：可插拔 = 插 .txt 即生效；可开关 = 总闸 + 词表子开关；
坏文件/缺目录不许影响识别（运行期 fail-open）。
"""
from __future__ import annotations

import json

from asr.core import hotwords as hw


def test_load_dir_parses_comments_and_skips_blank(tmp_path):
    (tmp_path / "a.txt").write_text("# 注释\nGateway\n\n  知秋  \n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("Trae\n", encoding="utf-8")
    assert hw.load_dir(tmp_path) == ["Gateway", "知秋", "Trae"]      # 按文件名排序、稳定


def test_load_dir_missing_is_empty_not_error():
    from pathlib import Path
    assert hw.load_dir(Path("不存在的目录")) == []


def test_load_dir_reloads_on_mtime(tmp_path):
    hw.clear_cache()
    f = tmp_path / "x.txt"
    f.write_text("Gateway\n", encoding="utf-8")
    assert hw.load_dir(tmp_path) == ["Gateway"]
    f.write_text("Gateway\n知秋\n", encoding="utf-8")
    assert hw.load_dir(tmp_path) == ["Gateway", "知秋"]            # 改文件即生效（缓存认 mtime）


def test_load_dir_strips_utf8_bom(tmp_path):
    """Windows 工具默认写 BOM：不剥掉，第一个词会带零宽字符、热词静默失效。"""
    (tmp_path / "bom.txt").write_bytes("\ufeff霞鹜文楷\nGateway\n".encode("utf-8"))
    assert hw.load_dir(tmp_path) == ["霞鹜文楷", "Gateway"]


def test_load_dir_bad_file_is_skipped(tmp_path):
    (tmp_path / "ok.txt").write_text("Gateway\n", encoding="utf-8")
    (tmp_path / "bad.txt").write_bytes(b"\xff\xfe\x00bad")        # 非 UTF-8
    assert hw.load_dir(tmp_path) == ["Gateway"]                     # 坏文件不炸、不拖累好文件


def test_merge_priority_and_dedup():
    assert hw.merge(["Gateway", "知秋"], ["知秋", "Trae"]) == ["Gateway", "知秋", "Trae"]


def test_trim_drops_from_tail_only():
    assert hw.trim(["Gateway", "知秋", "call-zhiqiu"], 9) == ["Gateway"]
    assert hw.trim(["Gateway"], 1) == []


def test_to_volc_context_is_json_string(tmp_path):
    ctx = hw.to_volc_context(["Gateway", "知秋"], 100)
    assert isinstance(ctx, str)
    assert json.loads(ctx) == {"hotwords": [{"word": "Gateway"}, {"word": "知秋"}]}
    assert hw.to_volc_context([], 100) is None                     # 没词 → 不发该字段


def test_to_prompt_words_is_plain_text():
    assert hw.to_prompt_words(["Gateway", "知秋"], 100) == "Gateway、知秋"
