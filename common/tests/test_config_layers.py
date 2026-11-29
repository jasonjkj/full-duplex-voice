"""配置三层合并的契约测试：默认值 → profiles 档位 → 本机覆盖层。

把「档位切换」和「本机手动覆盖」两条最容易悄悄坏掉的路径钉死：

1. `profiles.<name>` 只写差异，深合并到顶层；合并后 `profiles` 必须从生效配置里摘除
   （下游任何 `cfg["profiles"]` 取值都应该是 KeyError，而不是拿到半截配置）。
2. 档位名写错必须 **fail-closed**（列可选值），不许静默落到默认档——
   静默回落等于「用户以为切了 A 档，其实还在烧付费额度」。
3. `config.local.yaml` 覆盖层只在**默认路径**下叠加；显式 `--config <别的文件>`
   是隔离场景（e2e / 测试），不许被本机改动污染。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from common import env

BASE = """
service:
  name: t
  bind: 127.0.0.1
  port: 8320
  token: ""
  home: ~/x
gateway:
  static_dir: app/static
  heartbeat_s: 25
  max_msg_bytes: 4194304
  protocol_version: 1
audio:
  in: {format: pcm16, sample_rate: 16000, channels: 1, frame_ms: 20}
  out: {format: mp3}
vad:
  provider: energy
  providers:
    energy: {enabled: true}
asr:
  provider: sensevoice
  providers:
    sensevoice: {enabled: true}
    fake: {enabled: true}
llm:
  provider: gateway
  providers:
    gateway: {enabled: true}
    ark: {enabled: true}
tts:
  provider: edge-direct
  providers:
    edge-direct: {enabled: true}
    fake: {enabled: true}
profiles:
  a:
    service: {port: 8321, home: ~/x-a}
    asr: {provider: fake}
    llm:
      provider: ark
      providers:
        gateway: {enabled: false}
"""


def _write(tmp_path, name: str, text: str):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_default_profile_keeps_top_values(tmp_path):
    cfg = _write(tmp_path, "config.yaml", BASE)
    out = env.load_config(cfg)
    assert out["service"]["port"] == 8320
    assert out["asr"]["provider"] == "sensevoice"
    assert "profiles" not in out, "profiles 节必须从生效配置里摘除"


def test_profile_overlays_only_its_own_keys(tmp_path):
    cfg = _write(tmp_path, "config.yaml", BASE)
    out = env.load_config(cfg, profile="a")
    assert out["service"]["port"] == 8321
    assert out["service"]["home"] == "~/x-a"
    assert out["asr"]["provider"] == "fake"
    assert out["llm"]["provider"] == "ark"
    # 没被覆盖的项必须还是顶层默认值（不是整段替换）
    assert out["service"]["bind"] == "127.0.0.1"
    assert out["asr"]["providers"]["sensevoice"]["enabled"] is True
    assert out["llm"]["providers"]["gateway"]["enabled"] is False
    assert "profiles" not in out


def test_unknown_profile_fails_closed(tmp_path):
    cfg = _write(tmp_path, "config.yaml", BASE)
    with pytest.raises(env.ConfigError) as ei:
        env.load_config(cfg, profile="nope")
    msg = str(ei.value)
    assert "nope" in msg and "a" in msg, f"报错要列可选档位，实际：{msg}"


def test_profile_from_env_var(tmp_path, monkeypatch):
    cfg = _write(tmp_path, "config.yaml", BASE)
    monkeypatch.setenv(env.PROFILE_ENV, "a")
    out = env.load_config(cfg)
    assert out["service"]["port"] == 8321


def test_local_override_wins_over_profile(tmp_path, monkeypatch):
    """三层里本机覆盖层优先级最高：调端口调试时盖得住档位里的端口。"""
    cfg = _write(tmp_path, "config.yaml", BASE)
    override = _write(tmp_path, "config.local.yaml", "service:\n  port: 9999\n")
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", override)

    out = env.load_config(profile="a")
    assert out["service"]["port"] == 9999, "覆盖层没盖住档位端口"
    assert out["service"]["home"] == "~/x-a", "没写的键仍要继承档位"
    assert out["asr"]["provider"] == "fake"


def test_local_override_skipped_for_explicit_config(tmp_path, monkeypatch):
    """显式 --config 是隔离场景（e2e / 测试），不许被本机覆盖污染。"""
    cfg = _write(tmp_path, "config.yaml", BASE)
    other = _write(tmp_path, "other.yaml", BASE)
    override = _write(tmp_path, "config.local.yaml", "service:\n  port: 9999\n")
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", override)

    out = env.load_config(other)          # 显式路径 ≠ CONFIG_PATH
    assert out["service"]["port"] == 8320, "显式 --config 不该叠加本机覆盖层"


def test_local_override_missing_is_fine(tmp_path, monkeypatch):
    cfg = _write(tmp_path, "config.yaml", BASE)
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", tmp_path / "not-there.yaml")
    assert env.load_config()["service"]["port"] == 8320


def test_local_override_profiles_key_is_ignored(tmp_path, monkeypatch):
    """覆盖层里写 profiles 不生效（档位只在主档定义），但不能炸。"""
    cfg = _write(tmp_path, "config.yaml", BASE)
    override = _write(
        tmp_path, "config.local.yaml",
        "profiles:\n  zzz:\n    service: {port: 7000}\nservice:\n  port: 9500\n",
    )
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", override)

    out = env.load_config()
    assert out["service"]["port"] == 9500
    assert "profiles" not in out


def test_local_override_applies_for_relative_default_path(tmp_path, monkeypatch):
    """显式传相对路径 `config.yaml` 与默认路径**行为必须一致**。

    旧实现用 `Path(...) == CONFIG_PATH` 全等比较：`--config config.yaml`（相对路径）
    解析出来不等于仓根绝对路径 → 覆盖层静默失效。同一份文件两种行为，排查时看不出。
    """
    cfg = _write(tmp_path, "config.yaml", BASE)
    override = _write(tmp_path, "config.local.yaml", "service:\n  port: 9999\n")
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", override)
    monkeypatch.chdir(tmp_path)

    out = env.load_config(Path("config.yaml"))   # 相对路径，指向同一份文件
    assert out["service"]["port"] == 9999


def test_local_override_overriding_profile_keys_warns(tmp_path, monkeypatch):
    """覆盖层压掉档位声明过的键 → 必须点名告警（静默压掉 = 用户以为切了档其实没切）。"""
    cfg = _write(tmp_path, "config.yaml", BASE)
    override = _write(tmp_path, "config.local.yaml", "service:\n  port: 9999\n")
    monkeypatch.setattr(env, "CONFIG_PATH", cfg)
    monkeypatch.setattr(env, "LOCAL_OVERRIDE_PATH", override)
    warnings: list[str] = []
    monkeypatch.setattr(env.runlog, "warn", lambda msg: warnings.append(msg))

    env.load_config(profile="a")
    hit = [w for w in warnings if "压掉了档位" in w]
    assert hit, f"覆盖层压档位没有告警，实际：{warnings}"
    assert "service.port" in hit[0]
