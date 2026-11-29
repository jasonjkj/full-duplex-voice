"""按连接覆盖（hello.overrides）：客户端握手时可改**自己这一路**的少数开关。

## 为什么不是「把 config.yaml 全量开放」

139 个配置项分四桶，只有 C 桶能上来：

| 桶 | 内容 | 能不能按连接覆盖 |
|---|---|---|
| A 密钥/端点/路径 | api_key、base_url、*_endpoint、home | **永不**。客户端拿到 = 密钥泄露 |
| B 进程级全局 | bind、port、warmup、concurrency、audio.in.* | 改了要重启 / 影响所有连接 |
| C 会话级 | 大脑 / 听 / 说 / 打断 + 各槽参数 | **就是本模块** |
| D 备用 provider 参数 | faster-whisper、edge-direct、fake… | 切到那档才生效，不用配 |

## 三个槽 + 通用参数

`llm`（大脑）/ `asr`（听）/ `tts`（读）各选一个 provider；`barge` 是自动打断方式。
音色不是独立槽，而是 `params.tts` 下的参数（属于当前「读」引擎）；上下文轮数同理，
是 `params.llm` 下的参数。语气（mood）是内部能力，不向用户暴露、不进菜单。
参数区的「有没有」由服务端菜单 `menu.<slot>.params.<provider>` 声明，
客户端只认 `kind`（enum），**不认识任何 provider 名字**。

## 四条纪律

1. **不接受 yaml 路径**。客户端只传语义键与参数值，服务端映射回配置。
   客户端**永远没有「写任意配置树」的能力**。
2. 值必须落在服务端下发的菜单里，越界即丢弃；**畸形数据不让握手失败**。
3. 未知键/未声明的参数静默丢弃。
4. **缺省行为零变化**：不带 overrides = 完全走 config.yaml。
"""
from __future__ import annotations

# 打断方式：与 config `barge.mode` 同源。auto=关键词 或（持续人声+实义转写）才停；
# keyword=只认关键词；off=只关自动检测，手动打断永远在。
# `energy`（任何持续人声即停）已于 2026-11-08 废止：它是物理量，咳嗽/回声都会误停。
BARGE_MODES = ("auto", "keyword", "off")

# 槽键（各有 `options/default/params`）；`barge` 是独立列表
SLOT_KEYS = ("llm", "asr", "tts")
KEYS = SLOT_KEYS + ("barge",)


def _slot_options(menu: dict, key: str) -> list:
    """菜单里某槽的可选值：新契约是 dict（options），barge 仍是 list。"""
    spec = menu.get(key)
    if isinstance(spec, dict):
        opts = spec.get("options")
        return opts if isinstance(opts, list) else []
    if isinstance(spec, list):
        return spec
    return []


def _slot_default(menu: dict, key: str) -> str:
    spec = menu.get(key)
    return str(spec.get("default") or "") if isinstance(spec, dict) else ""


def _param_specs(menu: dict, slot: str, provider: str) -> dict[str, dict]:
    """某槽某 provider 声明的参数：`{key: spec}`；没声明 = 空表。"""
    spec = menu.get(slot)
    if not isinstance(spec, dict):
        return {}
    table = (spec.get("params") or {}).get(provider) or []
    return {str(p.get("key")): p for p in table if isinstance(p, dict) and p.get("key")}


def _clean_param(p: dict, raw) -> tuple[str | None, bool]:
    """校验单个参数值；返回 `(生效值, 是否合法)`。"""
    if not isinstance(raw, str):
        return None, False
    val = raw.strip()
    kind = str(p.get("kind") or "enum")
    if kind == "bool":
        return (val, True) if val in ("true", "false") else (None, False)
    return (val, True) if val in (p.get("options") or []) else (None, False)


def sanitize(raw, menu: dict | None = None) -> tuple[dict, list[str]]:
    """`hello.overrides` → `(生效值, 被丢弃的键)`。

    menu 由服务端装配期算好（`services.override_menu`），形如
    `{"llm": {"options": [...], "default": "gateway", "params": {}},
      "tts": {"options": [...], "default": "...", "params": {provider: [param]}},
      "barge": ["keyword", "energy"]}`。

    纪律：非 dict / 非 str 值 / 空串 / 越界值 —— 全部丢弃，不抛异常。
    参数按**该槽最终生效的 provider** 声明校验（没选 provider 时用菜单默认项）。
    """
    out: dict[str, str] = {}
    dropped: list[str] = []
    if not isinstance(raw, dict) or not isinstance(menu, dict):
        return out, dropped
    for k in KEYS:
        if k not in raw:
            continue
        v = raw.get(k)
        allowed = _slot_options(menu, k)
        if not isinstance(v, str) or not allowed:
            dropped.append(k)
            continue
        v = v.strip()
        if v in allowed:
            out[k] = v
        else:
            dropped.append(k)

    params = raw.get("params")
    if params is not None and not isinstance(params, dict):
        dropped.append("params")
        params = None
    picked: dict[str, dict] = {}
    for slot, values in (params or {}).items():
        if slot not in SLOT_KEYS or not isinstance(values, dict):
            dropped.append(f"params.{slot}")
            continue
        provider = out.get(slot) or _slot_default(menu, slot)
        specs = _param_specs(menu, slot, provider)
        if not specs:
            dropped.append(f"params.{slot}")
            continue
        ok: dict[str, str] = {}
        for key, value in values.items():
            spec = specs.get(key)
            if spec is None:
                dropped.append(f"params.{slot}.{key}")
                continue
            clean, valid = _clean_param(spec, value)
            if valid:
                ok[key] = clean
            else:
                dropped.append(f"params.{slot}.{key}")
        if ok:
            picked[slot] = ok
    if picked:
        out["params"] = picked
    return out, dropped
