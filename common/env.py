"""env 引导 + config 装配（全仓唯一入口）。

> 2026-11-06 由 `gateway/core/env.py` 迁入 `common/`：它是无域归属的叶子
> （被 asr/llm/tts 的 bff 引用，原先造成三条下层→上层的反向 import，违反铁律 1；
> 守卫测试 `common/tests/test_domain_direction.py`）。行为零变更，仅模块位置与 ROOT 层级。

- 两个来源、优先级写死：**进程环境 > .local/gateway.env > 仓根 .env**（就近原则：
  仓根 `.env` 是默认/主源，`.local/gateway.env` 是机器私有覆盖层）。
- 注入语义保持 `setdefault`：已有值不被覆盖；同名冲突**且值不同**才汇总打一条 `WARN`
  （点名冲突键与谁赢）；同名且值全等不报（真实部署全等项就是纯噪音）。
- 启动报账只报来源与数量，绝不打印任何值。
- config.yaml 的 ${VAR} / ${VAR:-默认} 插值；现役 provider 缺失变量 → fail-closed。
- 运行态根：env DOUBAO_VOICE_HOME，缺省 ~/.doubao/voice（expanduser）。
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import yaml

from common import ConfigError
from common import runlog

ROOT = Path(__file__).resolve().parent.parent
#: 机器私有覆盖层（线上现役来源，保留不删）。
ENV_PATH = ROOT / ".local" / "gateway.env"
#: 默认/主源（就近原则；`.gitignore` 已忽略，且 repo-hygiene 禁止入库）。
ROOT_ENV_PATH = ROOT / ".env"
CONFIG_PATH = ROOT / "config.yaml"
#: 本机手动覆盖层：**不入库**（.gitignore）。存在即最后叠加，优先级高于 config.yaml 与 profiles。
#: 只写要改的键（深合并），用于「临时改端口/阈值调试，又不想在 config.yaml 里留 diff」。
LOCAL_OVERRIDE_PATH = ROOT / "config.local.yaml"
#: 档位覆盖节的键名：`profiles.<name>` 深合并到顶层后即被摘除，不进入生效配置。
PROFILES_KEY = "profiles"
#: 环境变量形式的档位选择（与 `--profile` 等价，命令行优先）。
PROFILE_ENV = "DOUBAO_PROFILE"

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")

#: 层名（WARN/报账共用）；顺序即优先级，从左到右由高到低。
_LAYER_PROC = "进程环境"
_LAYER_LOCAL = ".local/gateway.env"
_LAYER_ROOT = "仓根 .env"

#: 默认路径下的启动报账/冲突告警每进程只发一次（多处 bff 都会调 load_env，避免重复刷屏）；
#: 显式传路径（测试/诊断）不受此限，每次调用照常输出。
_EMITTED = {"report": False, "warned": False}


def _parse_env_file(path: Path) -> dict[str, str]:
    """解析 .env 风格文件；缺文件/无内容返回空 dict（不报错）。"""
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        key, value = k.strip(), v.strip().strip('"').strip("'")
        if key:
            data[key] = value
    return data


def load_env(env_path: Path | None = None, root_env_path: Path | None = None,
             *, report: bool = True) -> dict:
    """按固定优先级注入 `os.environ`，返回合并后的键值（setdefault，不覆盖既有值）。

    `env_path` / `root_env_path` 仅供测试或显式指向；缺省用 `.local/gateway.env` 与仓根 `.env`。
    """
    local = _parse_env_file(Path(env_path) if env_path else ENV_PATH)
    root = _parse_env_file(Path(root_env_path) if root_env_path else ROOT_ENV_PATH)
    proc = dict(os.environ)
    use_defaults = env_path is None and root_env_path is None

    resolved: dict[str, str] = {}
    conflicts: list[tuple[str, list[str]]] = []
    for key in sorted(set(local) | set(root)):
        # 按优先级收集「谁提供了这个变量」；第一项就是赢家。
        sources = []
        values = []
        if key in proc:
            sources.append(_LAYER_PROC)
            values.append(proc[key])
        if key in local:
            sources.append(_LAYER_LOCAL)
            values.append(local[key])
        if key in root:
            sources.append(_LAYER_ROOT)
            values.append(root[key])
        value = proc[key] if key in proc else (local[key] if key in local else root[key])
        os.environ.setdefault(key, value)
        resolved[key] = value
        # 同名但值全等 = 无信息量的噪音（真实部署里 59 条全等），不报；
        # 只有真的值冲突才计入，最后汇总成一条（点名键与赢家，不打印值）。
        if len(values) > 1 and len(set(values)) > 1:
            conflicts.append((key, sources))

    if conflicts and (not use_defaults or not _EMITTED["warned"]):
        if use_defaults:
            _EMITTED["warned"] = True
        detail = "；".join(
            f"{key} 同时出现在 {'、'.join(sources)}；"
            f"采用 {sources[0]}（高优先级），忽略 {'、'.join(sources[1:])}"
            for key, sources in conflicts)
        runlog.warn(f"WARN env: {detail}")

    if report and (not use_defaults or not _EMITTED["report"]):
        if use_defaults:
            _EMITTED["report"] = True
        # 进程环境只统计「文件里也声明过的变量」，避免把整台机器的环境变量都算进来。
        runlog.log(f"env: .env({len(root)}) .local/gateway.env({len(local)}) "
                   f"进程环境({sum(1 for k in set(local) | set(root) if k in proc)})")
    return resolved


def _interpolate(node, path: str = "$", strict_path: str | None = None):
    """递归插值。strict 路径下缺变量且无默认值 → ConfigError（指明变量名）。"""
    if isinstance(node, str):
        def sub(m):
            var, default = m.group(1), m.group(2)
            val = os.environ.get(var)
            if val is None:
                if default is not None:
                    return default
                raise ConfigError(f"{path}: 环境变量 {var} 未设置且无默认值")
            return val
        return _ENV_RE.sub(sub, node)
    if isinstance(node, dict):
        return {k: _interpolate(v, f"{path}.{k}", strict_path) for k, v in node.items()}
    if isinstance(node, list):
        return [_interpolate(v, f"{path}[{i}]", strict_path) for i, v in enumerate(node)]
    return node


def _deep_merge(base: dict, override: dict) -> dict:
    """override 递归覆盖 base：dict 逐键合并，其余（含 list）整体替换。返回新对象，不改入参。"""
    out = dict(base)
    for key, val in override.items():
        cur = out.get(key)
        if isinstance(val, dict) and isinstance(cur, dict):
            out[key] = _deep_merge(cur, val)
        else:
            out[key] = val
    return out


def _leaf_paths(node, prefix: str = ""):
    """列出配置树的叶子路径（list 视为叶子：深合并时整体替换，不逐项合并）。"""
    if isinstance(node, dict):
        for key, val in node.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            yield from _leaf_paths(val, child)
    else:
        yield prefix


def _is_default_config_path(path: Path) -> bool:
    """是否就是仓根 `config.yaml`。

    用 **resolve 后比较**，不用 `Path(...) == CONFIG_PATH`：显式传 `--config config.yaml`
    （相对路径）时两者不相等 → 本机覆盖层会**静默**失效，同一份文件出现两种行为。
    """
    try:
        return path.resolve() == CONFIG_PATH.resolve()
    except OSError:
        return False


def _load_local_override() -> dict | None:
    """读本机覆盖层；不存在返回 None。顶层必须是 mapping，profiles 节忽略（档位只在主档定义）。"""
    if not LOCAL_OVERRIDE_PATH.is_file():
        return None
    data = yaml.safe_load(LOCAL_OVERRIDE_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ConfigError(f"{LOCAL_OVERRIDE_PATH.name}: 顶层不是 mapping")
    if data.pop(PROFILES_KEY, None) is not None:
        runlog.warn(
            f"WARN config: {LOCAL_OVERRIDE_PATH.name} 里的 {PROFILES_KEY} 被忽略"
            f"（档位只在 {CONFIG_PATH.name} 定义，覆盖层只做最终覆写）"
        )
    return data


def load_config(path: Path | None = None, *, profile: str | None = None,
                _raw: bool = False) -> dict:
    """safe_load + 档位覆盖 + 本机覆盖层（均深合并）+ provider 指针完整性（fail-closed）+ ${ENV} 插值。

    优先级（低 → 高）：`config.yaml` 顶层默认值 → `profiles.<name>` → `config.local.yaml` 覆盖层。

    - 档位：`profile` 参数 > `DOUBAO_PROFILE` 环境变量 > 不选（用顶层默认值）。
      覆盖节写在 config.yaml 的 `profiles.<name>` 下，只写与默认值不同的部分；
    - 本机覆盖层：`config.local.yaml`（不入库），只写要改的键。**仅在使用默认路径时生效**——
      显式传 `--config <其他文件>` 是隔离场景（e2e / 测试），不会被本机覆盖污染；
    - 合并后 `profiles` 节从生效配置里摘除，下游永远看不到它。

    未启用（enabled: false）的预留 provider 跳过插值，允许其 ${ENV} 不存在。
    """
    path = Path(path) if path is not None else CONFIG_PATH
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ConfigError(f"{path.name}: 顶层不是 mapping")
    profiles = raw.pop(PROFILES_KEY, None) or {}
    if not isinstance(profiles, dict):
        raise ConfigError(f"{path.name}: {PROFILES_KEY} 不是 mapping")
    chosen = profile or os.environ.get(PROFILE_ENV) or None
    overlay: dict | None = None
    if chosen:
        overlay = profiles.get(chosen)
        if overlay is None:
            raise ConfigError(
                f"{path.name}: 没有档位 {chosen!r}（可选：{sorted(profiles) or '无'}）"
            )
        if not isinstance(overlay, dict):
            raise ConfigError(f"{path.name}: {PROFILES_KEY}.{chosen} 不是 mapping")
        raw = _deep_merge(raw, overlay)
    if _is_default_config_path(path):
        local = _load_local_override()
        if local:
            # 覆盖层在档位之后合并 = 优先级最高。若它压到档位声明过的键，
            # 用户显式选的 `--profile` 会**静默失效**（正是 2026-11-27 旧全量
            # config.local.yaml 把三档都压成 fake 的那次事故）。这里点名告警。
            if overlay:
                hit = sorted(set(_leaf_paths(local)) & set(_leaf_paths(overlay)))
                if hit:
                    runlog.warn(
                        f"WARN config: {LOCAL_OVERRIDE_PATH.name} 压掉了档位 {chosen!r} 的 "
                        f"{len(hit)} 个键（{', '.join(hit[:6])}{'…' if len(hit) > 6 else ''}）；"
                        f"档位选择被本机覆盖层覆盖，确认这是本意"
                    )
            raw = _deep_merge(raw, local)
    for sec in ("vad", "asr", "llm", "tts"):
        sec_cfg = raw.get(sec) or {}
        ptr = sec_cfg.get("provider")
        table = sec_cfg.get("providers") or {}
        if not ptr:
            raise ConfigError(f"{sec}.provider 缺失")
        if ptr not in table:
            raise ConfigError(f"{sec}.provider 指向 {ptr!r}，providers 中没有该项")
        if not isinstance(table.get(ptr), dict):
            raise ConfigError(f"{sec}.providers.{ptr} 不是 mapping")
        if (table[ptr] or {}).get("enabled", True) is False:
            raise ConfigError(f"{sec}.provider 指向的 {ptr!r} 未启用（enabled: false）")
    if _raw:
        return raw
    # 预留位摘出，避免对未启用项强制插值
    skipped: dict[str, dict] = {}
    work = dict(raw)
    for sec in ("vad", "asr", "llm", "tts"):
        sec_cfg = dict(work.get(sec) or {})
        table = dict(sec_cfg.get("providers") or {})
        for name, entry in table.items():
            if name != sec_cfg.get("provider") and isinstance(entry, dict) \
                    and entry.get("enabled", True) is False:
                skipped[f"{sec}.{name}"] = entry
                table[name] = {}
        sec_cfg["providers"] = table
        work[sec] = sec_cfg
    out = _interpolate(work)
    for key, entry in skipped.items():
        sec, name = key.split(".", 1)
        out[sec]["providers"][name] = entry
    return out


def service_home(cfg: dict | None = None) -> Path:
    """运行态根（logs/cache/sessions），一律 expanduser，不在仓内。"""
    env_home = os.environ.get("DOUBAO_VOICE_HOME")
    if env_home:
        return Path(env_home).expanduser()
    home = (cfg or {}).get("service", {}).get("home") or "~/.doubao/voice"
    return Path(home).expanduser()
