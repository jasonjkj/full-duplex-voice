"""档位统一入口（SlotRegistry）契约测试。

守的是「一个入口、可插拔、失败不换档」三条：
 1. 未注册的槽位直接抛错（装配期 fail-closed，不许悄悄用默认）。
 2. 档名为空 → 默认实例；有档名 → 注册的解析器（默认不参与，不偷用）。
 3. 解析失败 → 失败桩 + 失败登记，且同会话内不重复解析（不刷日志、不重复花钱）。
 4. reset 后重新裁决（重连可能已改好配置）。
 5. 将来做「切换档 / 失败档兜底」只改 SlotRegistry.get()，本契约不变。
"""
import pytest

from session.core.slots import FailedAsr, FailedTts, SlotRegistry


class Svc:
    def __init__(self):
        self.calls = []
        self.default = type("Default", (), {"name": "default"})()
        self.tts_default = type("Default", (), {"name": "tts-default"})()

    def asr_for(self, name):
        self.calls.append(name)
        if name == "boom":
            raise RuntimeError("no such provider")
        return type("Eng", (), {"name": name})()


def _registry(svc=None):
    svc = svc or Svc()
    reg = SlotRegistry()
    reg.register("asr", default=lambda: svc.default,
                 resolve=lambda n: svc.asr_for(n), on_fail=FailedAsr)
    reg.register("tts", default=lambda: svc.tts_default,
                 resolve=lambda n: type("Tts", (), {"name": n})(),
                 on_fail=FailedTts)
    return reg, svc


def test_unknown_slot_is_fail_closed():
    reg, _ = _registry()
    with pytest.raises(KeyError):
        reg.get("llm", "gateway")


def test_empty_name_returns_default_without_resolving():
    reg, svc = _registry()
    assert reg.get("asr", None) is svc.default
    assert reg.get("asr", "") is svc.default
    assert svc.calls == []          # 没选档 = 不调解析器


def test_named_tier_goes_through_resolver():
    reg, svc = _registry()
    eng = reg.get("asr", "volc")
    assert eng.name == "volc"
    assert svc.calls == ["volc"]
    assert reg.failed("asr", "volc") is False


def test_resolver_failure_yields_stub_and_is_remembered():
    """失败 = 失败桩 + 一条登记；同一档再取不重复解析（不刷日志、不重复试）。"""
    reg, svc = _registry()
    stub = reg.get("asr", "boom")
    assert isinstance(stub, FailedAsr)
    assert stub.provider_name == "boom"
    assert stub.state() == "failed"
    assert reg.failed("asr", "boom") is True
    assert len(reg.failures) == 1
    assert reg.failures[0][:2] == ("asr", "boom")
    assert "no such provider" in reg.failures[0][2]

    assert reg.get("asr", "boom") is stub
    assert svc.calls == ["boom"]    # 只解析过一次


def test_reset_re_arbitrates_on_reconnect():
    """重连（新 hello）后重新裁决：配置改好了就能拿到真引擎。"""
    reg, svc = _registry()
    reg.get("asr", "boom")
    reg.reset()
    assert reg.failures == []
    assert reg.failed("asr", "boom") is False
    svc.asr_for = lambda name: type("Eng", (), {"name": name})()
    assert reg.get("asr", "boom").name == "boom"


def test_slots_are_independent():
    reg, _ = _registry()
    reg.get("asr", "boom")
    assert reg.get("tts", "edge").name == "edge"   # 别的槽位不受影响
    assert {f[0] for f in reg.failures} == {"asr"}
