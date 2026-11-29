"""三个槽菜单的来源约束（参数 / 显示名 / 分类）。

音色挂在**各自的 tts provider** 下（`menu.tts.params.<provider>`），
上下文轮数挂在 llm provider 下（`menu.llm.params.<provider>`）；
已禁用 / fake 的 provider 不出现在可选列表里 —— 摆了也到不了现役那一环。
语气（mood）是内部能力，**永远不进菜单**。
"""
from __future__ import annotations

from pathlib import Path

import yaml

from gateway.core.wiring import _speaker_table, build_override_menu

ROOT = Path(__file__).resolve().parents[2]


def _cfg(**providers):
    return {"provider": next(iter(providers)), "providers": providers}


def _menu(tts_cfg, llm_cfg=None):
    return build_override_menu(
        llm_cfg or {"provider": "fake", "providers": {"fake": {}}},
        {"provider": "fake", "providers": {"fake": {}}},
        tts_cfg)


def test_disabled_provider_is_not_offered():
    """已禁用的火山不出现在「读」的可选列表里，它的音色表也不下发。"""
    cfg = _cfg(**{
        "edge-direct": {"type": "edge_tts", "voice": "zh-CN-XiaoxiaoNeural"},
        "volc-plan-tts": {
            "type": "volc_plan_tts", "enabled": False,
            "speakers": {"kefu": "zh_female_kefunvsheng_uranus_bigtts"},
        },
    })
    assert _speaker_table(cfg, "edge-direct") == {}
    menu = _menu(cfg)
    assert menu["tts"]["options"] == ["edge-direct"]
    assert menu["tts"]["params"] == {"edge-direct": []}


def test_active_provider_speakers_still_feed_the_menu():
    """现役 provider 自己的表照常下发（选项顺序 = 服务端顺序，默认 = 第一项）。"""
    cfg = _cfg(**{
        "volc-plan-tts": {
            "type": "volc_plan_tts",
            "speakers": {"kefu": "zh_female_kefunvsheng_uranus_bigtts",
                         "vv": "zh_female_vv_uranus_bigtts"},
            "speaker_labels": {"kefu": "客服女声 · 默认", "vv": "VV 女声"},
        },
    })
    assert _speaker_table(cfg, "volc-plan-tts") == {
        "kefu": "zh_female_kefunvsheng_uranus_bigtts",
        "vv": "zh_female_vv_uranus_bigtts",
    }
    specs = {p["key"]: p for p in _menu(cfg)["tts"]["params"]["volc-plan-tts"]}
    assert specs["speaker"]["options"] == ["kefu", "vv"]
    assert specs["speaker"]["default"] == "kefu"
    # 音色显示名也来自服务端，客户端不存音色文案表
    assert specs["speaker"]["labels"] == {"kefu": "客服女声 · 默认", "vv": "VV 女声"}


def test_fake_provider_is_never_offered():
    """fake 是 e2e 专用，永远不进菜单（三槽都一样）。"""
    cfg = _cfg(fake={"type": "fake"})
    menu = _menu(cfg)
    assert menu["tts"]["options"] == []
    assert menu["llm"]["options"] == []
    assert menu["asr"]["options"] == []


def test_mood_is_never_exposed_even_when_emotion_maps_exist():
    """语气是内部能力：有 emotion maps 也不声明 mood 参数（用户不可选）。"""
    cfg = _cfg(edge={"type": "edge_tts"})
    cfg["emotion"] = {"enabled": "auto", "base_mood": "tender",
                      "maps": {"edge": {"tender": "温柔", "fierce": "凌厉"}}}
    assert _menu(cfg)["tts"]["params"]["edge"] == []


def test_default_provider_is_first_option():
    """「默认 = options[0]」：config 选中的 provider 被提到列表第一位。"""
    cfg = _cfg(**{
        "voice-alt": {"type": "voice_alt"},
        "edge-direct": {"type": "edge_tts"},
        "volc-plan-tts": {"type": "volc_plan_tts"},
    })
    cfg["provider"] = "volc-plan-tts"
    menu = _menu(cfg)
    assert menu["tts"]["default"] == "volc-plan-tts"
    assert menu["tts"]["options"][0] == "volc-plan-tts"


def test_meta_carries_label_desc_and_tier():
    """显示名 / 描述 / 分类都是服务端声明，客户端只渲染。"""
    cfg = _cfg(edge={"type": "edge_tts", "label": "Edge 晓晓",
                     "desc": "整句非流式、免费", "tier": "free"})
    meta = _menu(cfg)["tts"]["meta"]["edge"]
    assert meta == {"label": "Edge 晓晓", "desc": "整句非流式、免费",
                    "tier": "free", "tier_label": "免费"}


def test_llm_history_param_only_when_provider_declares_it():
    """上下文轮数：provider 声明了 history_turns 才出现；没声明整块没有。"""
    llm = {"provider": "gateway", "history_turns": 20, "history_choices": [4, 10, 20],
           "providers": {
               "gateway": {"type": "openai_responses"},
               "ark": {"type": "openai_chat_sse", "history_turns": 10},
           }}
    menu = _menu(_cfg(edge={"type": "edge_tts"}), llm)
    assert menu["llm"]["params"]["gateway"] == []
    spec = menu["llm"]["params"]["ark"][0]
    assert spec["key"] == "history_turns"
    assert spec["options"] == ["4", "10", "20"]
    assert spec["default"] == "10"


def test_provider_labels_have_no_parenthetical_suffix():
    """下拉项文案 = **纯名称**（2026-11-07 主人收紧口径）。

    `Whisper` 就写 `Whisper`，不许再挂「（准确优先）」这种补充说明
    —— 档位与解释都不进 label（灰色小字只放 desc 原文）。
    挡的回退：有人图省事又把「（速度优先）」「（有记忆）」塞回 config 的 label。
    """
    found = 0
    for name in ("config.yaml",):
        cfg = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
        for slot in ("llm", "asr", "tts"):
            provs = ((cfg.get(slot) or {}).get("providers") or {})
            for prov, entry in provs.items():
                label = str((entry or {}).get("label") or "")
                if not label:
                    continue
                found += 1
                assert "（" not in label and "(" not in label, (
                    f"{name} {slot}.{prov} 的 label 带括注：{label}"
                )
                # 控件标签一律不带标点（与描述统一带句号相对）
                assert not label.endswith(("。", "，", "、", ".", ",")), (
                    f"{name} {slot}.{prov} 的 label 以标点结尾：{label}"
                )
    assert found > 0, "没读到任何 provider label（路径不对，别静默通过）"


def test_provider_descs_are_short_and_human():
    """灰色小字 = 用户能感知的代价与收益，**≤30 字**，不许出现实现细节。

    2026-11-07 主人看图后收紧：每槽 3 行、满是「agent / RTF / 包名 / 端口」的 desc
    在设置页里像内部文档。挡的回退：又有人把技术细节写回 `desc`。
    """
    banned = ("agent", "rtf", "包名", "端口", "voice_alt")
    found = 0
    for name in ("config.yaml",):
        cfg = yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))
        for slot in ("llm", "asr", "tts"):
            provs = ((cfg.get(slot) or {}).get("providers") or {})
            for prov, entry in provs.items():
                desc = str((entry or {}).get("desc") or "")
                if not desc:
                    continue
                found += 1
                assert len(desc) <= 30, (
                    f"{name} {slot}.{prov} 的 desc 有 {len(desc)} 字（上限 30）：{desc}"
                )
                low = desc.lower()
                for word in banned:
                    assert word not in low, (
                        f"{name} {slot}.{prov} 的 desc 含实现细节「{word}」：{desc}"
                    )
                # 描述一律以句号收尾（控件标签则相反，见上一条断言）
                assert desc.endswith("。"), (
                    f"{name} {slot}.{prov} 的 desc 不以句号结尾：{desc}"
                )
    assert found > 0, "没读到任何 provider desc（路径不对，别静默通过）"

