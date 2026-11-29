"""铁律 1（单向依赖）机器守卫：跨域 import 方向 + common 叶子纪律。

> 依据 `AGENTS.md` 仓库版图与 `docs/架构风格手册.md` §二.1：
> 跨域调用只许上层调下层（`gateway`/`session` → `llm`/`asr`/`tts`/`vad`/`audio` → `common` 叶子），
> 不许反向、不许环状；`common/` 只放无域归属的叶子，不许 import 任何域。
> 本测试把这条散文铁律变成机器判定：任何反向/同层穿越/common 翻墙 import 都必须红。

只扫生产代码（`*/tests/`、`test_*.py` 不算——测试文件允许跨域取 fixture）；
相对 import（`level > 0`）只可能是同域内部引用，不参与判定。
字符串式 importlib 动态加载不在 AST 里，由人工纪律 + 复核命令兜底（见本文件末尾复核命令）。
"""
from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

#: 域分层（数字越小越上层）。gateway↔session 同层，但只许 gateway→session（入口装配会话）。
LAYERS: dict[str, int] = {
    "gateway": 0,
    "session": 0,
    "llm": 1,
    "asr": 1,
    "tts": 1,
    "vad": 1,
    "audio": 1,
    "common": 2,
}
#: 同层白名单：gateway（接入壳）创建/装配 session（编排器），方向固定不许倒。
SAME_LAYER_ALLOWED = {("gateway", "session")}

DOMAINS = set(LAYERS)


def _production_files():
    for dom in sorted(DOMAINS):
        for p in (REPO_ROOT / dom).rglob("*.py"):
            parts = p.relative_to(REPO_ROOT).parts
            if "__pycache__" in parts or "tests" in parts or p.name.startswith("test_"):
                continue
            yield dom, p


def _domain_imports(path: Path) -> set[str]:
    """收集该文件 import 的**其他**顶层域（相对 import 不算跨域）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    targets: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0 or not node.module:  # 同域相对引用
                continue
            mods = [node.module]
        else:
            continue
        for m in mods:
            top = m.split(".")[0]
            if top in DOMAINS:
                targets.add(top)
    return targets


def test_common_imports_no_domain():
    """common 是叶子：只许标准库/第三方/同包，不许 import 任何域（含本守卫自己）。"""
    violations = []
    for p in (REPO_ROOT / "common").rglob("*.py"):
        rel = p.relative_to(REPO_ROOT)
        if "__pycache__" in rel.parts or "tests" in rel.parts or p.name.startswith("test_"):
            continue
        for target in _domain_imports(p):
            if target == "common":  # 同包引用（如 from common import ConfigError）合法
                continue
            violations.append(f"{rel} -> {target}")
    assert not violations, "common 翻墙 import（铁律 1 叶子纪律）:\n" + "\n".join(violations)


def test_cross_domain_imports_flow_downward():
    """跨域 import 只许上层调下层；下层调上层、能力域互串都必须红。"""
    violations = []
    for dom, p in _production_files():
        rel = p.relative_to(REPO_ROOT)
        for target in _domain_imports(p):
            if target == dom:
                continue
            if (dom, target) in SAME_LAYER_ALLOWED:
                continue
            if LAYERS[target] < LAYERS[dom]:
                violations.append(
                    f"{rel} -> {target}（{dom}(L{LAYERS[dom]}) 调上层 {target}(L{LAYERS[target]})）")
            elif LAYERS[target] == LAYERS[dom]:
                violations.append(
                    f"{rel} -> {target}（同层穿越 L{LAYERS[dom]}；如确需，先登记 DEPENDENCIES.md 并更新本测试白名单）")
    assert not violations, "跨域 import 方向违规（铁律 1）:\n" + "\n".join(violations)


# 复核命令（含字符串式动态加载的人工兜底）：
#   python3 -m pytest common/tests/test_domain_direction.py -q
#   grep -rnE "importlib|__import__" --include="*.py" <域>/ | grep -v test
