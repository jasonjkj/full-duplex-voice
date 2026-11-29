"""common/stream_policy.py 单测：能力 × 策略 → 裁决。

这套断言就是「流式/非流式可切换、支持就优先流式」的合同条文。
任何改动只要破坏下面任一条，都说明把框架又做回死开关了。
"""
from __future__ import annotations

import pytest

from common.stream_policy import (
    Capability, Policy, Resolution, describe_capability, detect_capability,
    parse_policy, resolve_stream,
)


# ---------------------------------------------------------------- 策略解析

@pytest.mark.parametrize("raw,expect", [
    (None, Policy.AUTO),          # 缺省 = auto（支持就用）
    ("", Policy.AUTO),
    ("auto", Policy.AUTO),
    ("AUTO", Policy.AUTO),
    ("on", Policy.ON),
    ("off", Policy.OFF),
    (True, Policy.ON),            # 老写法 true → on
    (False, Policy.OFF),          # 老写法 false → off
    ("true", Policy.ON),
    ("false", Policy.OFF),
    (1, Policy.ON),
    (0, Policy.OFF),
    ("yes", Policy.ON),
    ("no", Policy.OFF),
    ("想不出来的值", Policy.AUTO),  # 无法识别 → 宽松 AUTO，不阻断启动
])
def test_parse_policy_table(raw, expect):
    assert parse_policy(raw) is expect


def test_default_policy_is_auto_so_streaming_is_opt_out_not_opt_in():
    """缺省必须是 AUTO：用户不该为了用流式专门去开开关（支持就用）。"""
    assert parse_policy(None) is Policy.AUTO
    assert parse_policy({}.get("stream")) is Policy.AUTO


# ---------------------------------------------------------------- 能力探测

class _ByAttr:
    STREAMING = True


class _ByAttrFalse:
    STREAMING = False


class _ByMethod:
    def streaming_capable(self) -> bool:
        return True


class _ByLegacy:
    def can_stream(self) -> bool:
        return True


class _Nothing:
    pass


class _Broken:
    def streaming_capable(self):
        raise RuntimeError("boom")


def test_detect_capability_prefers_declarative_attribute():
    assert detect_capability(_ByAttr()) is Capability.STREAM
    assert detect_capability(_ByAttrFalse()) is Capability.WHOLE


def test_detect_capability_supports_three_declaration_styles():
    """三种写法都要认：类属性（推荐）/ streaming_capable() / 老 can_stream()。"""
    assert detect_capability(_ByMethod()) is Capability.STREAM
    assert detect_capability(_ByLegacy()) is Capability.STREAM


def test_detect_capability_unknown_and_broken_are_safe():
    """没声明 / 声明时抛错 → 都按「无流式」处理，绝不崩。"""
    assert detect_capability(_Nothing()) is Capability.UNKNOWN
    assert detect_capability(_Broken()) is Capability.WHOLE
    assert detect_capability(None) is Capability.UNKNOWN


class _Dynamic:
    """能力依赖配置的标准写法：STREAMING = None + streaming_capable()。"""

    STREAMING = None

    def __init__(self, on: bool):
        self._on = on

    def streaming_capable(self) -> bool:
        return self._on


def test_STREAMING_none_means_ask_the_method_not_absent():
    """**三种状态必须区分清楚**（这里曾踩过坑）：

    - STREAMING = True/False → 确定的答案，**不再往下问方法**
    - STREAMING = None       → 「看配置」，转问 streaming_capable()
    - 属性不存在             → 完全没声明，也会尝试方法，最后算 UNKNOWN

    第一版把 None 当「没有」，导致 `STREAMING = False` 的类属性
    把 `streaming_capable()` 整条路堵死，「能力随配置变化」表达不出来。
    """
    assert detect_capability(_Dynamic(True)) is Capability.STREAM
    assert detect_capability(_Dynamic(False)) is Capability.WHOLE
    # False 是硬声明，挡住方法
    assert detect_capability(_ByAttrFalse()) is Capability.WHOLE


def test_false_attribute_wins_over_method():
    """类属性写死 False 时，即使有 streaming_capable() 也按 False（显式优先）。"""
    class Both:
        STREAMING = False

        def streaming_capable(self):
            return True

    assert detect_capability(Both()) is Capability.WHOLE


def test_dynamic_capability_switchable_without_touching_code():
    """同一实现，只改配置就能让「能力」本身变化——这就是可插拔的真实含义。"""
    assert resolve_stream({"stream": "auto"}, _Dynamic(True)).use_stream is True
    assert resolve_stream({"stream": "auto"}, _Dynamic(False)).use_stream is False


def test_describe_capability_reports_how_it_was_declared():
    d = describe_capability(_ByAttr())
    assert d["streaming"] is True and d["declared_by"] == "STREAMING"
    d = describe_capability(_ByMethod())
    assert d["declared_by"] == "streaming_capable()"
    d = describe_capability(_ByLegacy())
    assert d["declared_by"] == "can_stream() (legacy)"


# ---------------------------------------------------------------- 裁决矩阵（核心）

def test_auto_uses_streaming_when_capable():
    """AUTO + 有能力 = 流式（这就是「支持就优先流式」）。"""
    r = resolve_stream({"stream": "auto"}, _ByAttr())
    assert r.use_stream is True
    assert r.policy is Policy.AUTO and r.capability is Capability.STREAM
    assert r.mismatch is False


def test_auto_falls_back_silently_when_incapable():
    """AUTO + 无能力 = 整句，且不算配置错误（静默降级是正常路径）。"""
    r = resolve_stream({"stream": "auto"}, _ByAttrFalse())
    assert r.use_stream is False
    assert r.mismatch is False
    assert "无流式能力" in r.reason


def test_missing_stream_key_behaves_like_auto():
    """老配置完全不写 stream 键 → 等同 auto：能流式就流式。"""
    assert resolve_stream({}, _ByAttr()).use_stream is True
    assert resolve_stream(None, _ByAttr()).use_stream is True


def test_off_forces_whole_even_when_capable():
    """OFF = 强制整句（保留给「流式出问题要立刻退回」的应急开关）。"""
    r = resolve_stream({"stream": "off"}, _ByAttr())
    assert r.use_stream is False
    assert r.policy is Policy.OFF
    assert "off" in r.reason


def test_on_with_capable_uses_streaming():
    r = resolve_stream({"stream": "on"}, _ByAttr())
    assert r.use_stream is True and r.mismatch is False


def test_on_without_capability_degrades_and_flags_mismatch():
    """要流式但 provider 没实现 → 不能崩（保可用性），但要标 mismatch 让人看见。"""
    r = resolve_stream({"stream": "on"}, _ByAttrFalse())
    assert r.use_stream is False
    assert r.mismatch is True          # 配置与能力不符，必须可观测
    assert "未实现流式" in r.reason


def test_legacy_true_false_still_work():
    """向后兼容：老配置 stream: true/false 语义不变。"""
    assert resolve_stream({"stream": True}, _ByAttr()).use_stream is True
    r = resolve_stream({"stream": False}, _ByAttr())
    assert r.use_stream is False and r.mismatch is False


# ---------------------------------------------------------------- 红线：只认 active

def test_policy_and_capability_are_independent_concepts():
    """同一个 provider：策略能单独决定走不走流式，不用改 provider 代码。"""
    prov = _ByAttr()
    assert resolve_stream({"stream": "auto"}, prov).use_stream is True
    assert resolve_stream({"stream": "off"}, prov).use_stream is False   # 同一 provider，两结果
    assert resolve_stream({"stream": "on"}, prov).use_stream is True


def test_resolution_is_serializable_for_health():
    """裁决必须能直接进 health/日志（无 key、纯标量）。"""
    r = resolve_stream({"stream": "on"}, _ByAttrFalse())
    d = r.as_dict()
    assert set(d) == {"use_stream", "capability", "policy", "reason", "mismatch"}
    assert isinstance(d["use_stream"], bool)
    assert isinstance(d["reason"], str)
    assert "api_key" not in str(d).lower()
