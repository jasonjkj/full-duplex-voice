"""流式能力协商：把「provider 有没有流式实现」与「配置想不想用流式」彻底拆开。

## 为什么必须拆

早期版本只有一个 `can_stream() -> bool`，provider 内部把 `cfg["stream"]` 直接返回。
于是同一个 bool 同时承载两个语义，结果是：

- 想「有流式就自动用、没有就整句」表达不出来（只能二选一写死）；
- 「配置要求流式、但 provider 压根没实现」和「配置关掉了流式」无法区分，
  日志里都是 False，排查时分不清是没能力还是没允许；
- 新增 provider 必须改引擎的 `TYPE_MODULES` 硬编码表才认得上。

拆成三个独立概念后，框架才成立：

| 概念 | 谁提供 | 含义 |
|---|---|---|
| **能力** `capability` | provider 自己（类属性 / 方法） | 我**能不能**流式（有没有实现的客观事实） |
| **策略** `policy` | config `stream: auto/on/off` | 我**要不要**用流式（主观意图，可热切换） |
| **裁决** `resolution` | 本模块 | 两者结合后**实际走哪条路**，并给出人话理由 |

## 三档策略

| `stream:` | 语义 | 能力=真 | 能力=假 |
|---|---|---|---|
| `auto`（缺省） | **支持就流式，优先流式** | 流式 | 整句（静默降级，只记一次 info） |
| `on` / `true` | 强制要求流式 | 流式 | 整句 + **显式告警**（配置与能力不符） |
| `off` / `false` | 强制整句 | 整句（只记 info） | 整句 |

`auto` 是**默认值**——这正是「支持就流式优先」的直译，用户不需要为便宜档专门关开关。

## 向后兼容

老配置写 `stream: true` / `stream: false` 继续有效，分别等价 `on` / `off`。
不破坏任何既有部署。

## 红线：只认 active 环

裁决**只针对 active provider 自己的能力**，绝不遍历兜底链"借"能力。
否则 A 档（active=edge-direct，无流式）会偷偷走链上 B 档环的流式：
「挂免费档配置、烧付费额度、出付费档的音」，A/B 对比彻底失真（pits 第 19 条）。

兜底链是**容错**机制（active 失败了才顺链走），能力是 **active 环自有属性**。
两者混为一谈是设计错误，不是配置错误。

## 用法（引擎侧）

```python
r = resolve_stream(cfg, provider)          # provider 可为 None（未装配时只看策略）
if r.use_stream:
    ...流式路径...
else:
    ...整句路径...
log(r.reason)                              # 人话理由，排查不用猜
```

`resolve_stream` 零依赖、无副作用、可单测——不 import 任何域，也不装 provider。
"""
from __future__ import annotations

import enum

# 策略取值（config 里 `stream:` 的直接映射，含老写法）
POLICY_AUTO = "auto"      # 支持就流式（默认）
POLICY_ON = "on"          # 强制流式
POLICY_OFF = "off"        # 强制整句

_TRUE_WORDS = {"true", "yes", "1", "on", "force", "always"}
_FALSE_WORDS = {"false", "no", "0", "off", "never", "disabled"}


class Capability(enum.Enum):
    """provider 的客观能力（不是意图）。"""

    STREAM = "stream"        # 实现了流式
    WHOLE = "whole"          # 只有整句实现
    UNKNOWN = "unknown"      # 未声明（按 WHOLE 处理，且提示补声明）

    @property
    def can_stream(self) -> bool:
        return self is Capability.STREAM


class Policy(enum.Enum):
    """配置的主观意图。"""

    AUTO = POLICY_AUTO
    ON = POLICY_ON
    OFF = POLICY_OFF


def parse_policy(value) -> Policy:
    """config 值 → Policy。缺省 / 无法识别 → AUTO（宽松且安全：支持就用）。

    兼容老写法：`true`/`1`/`yes` → ON，`false`/`0`/`no` → OFF。
    """
    if value is None:
        return Policy.AUTO
    if isinstance(value, bool):
        return Policy.ON if value else Policy.OFF
    if isinstance(value, (int, float)):
        return Policy.ON if value else Policy.OFF
    s = str(value).strip().lower()
    if not s:
        return Policy.AUTO
    if s in _TRUE_WORDS:
        return Policy.ON
    if s in _FALSE_WORDS:
        return Policy.OFF
    if s == POLICY_AUTO:
        return Policy.AUTO
    # 无法识别：按 AUTO 且留痕（不静默拒绝启动）
    return Policy.AUTO


def detect_capability(provider) -> Capability:
    """读 provider 的能力声明。支持的三种写法（按优先级）：

    1. 类属性 `STREAMING = True/False` —— 推荐，声明式、一眼可见、装配期零开销
    2. 类属性 `STREAMING = None` + 方法 `streaming_capable() -> bool`
       —— **能力随配置变化时用**（None 表示「别看我，去问方法」）
    3. 方法 `can_stream()` —— **老接口，兼容保留**

    都没有 → UNKNOWN（按整句处理）。provider 为 None → UNKNOWN。

    注意 None 与「没这个属性」的区别：
    - `STREAMING = False` = 确定的「不会」（挡住方法，不再往下问）
    - `STREAMING = None`  = 「说不准，看配置」→ 转问 streaming_capable()
    - 属性不存在        = 完全没声明 → 尝试方法，再不行算 UNKNOWN
    """
    if provider is None:
        return Capability.UNKNOWN
    # 1) 声明式类属性：bool = 确定答案；None = 转问方法
    flag = getattr(provider, "STREAMING", "__absent__")
    if isinstance(flag, bool):
        return Capability.STREAM if flag else Capability.WHOLE
    # 2) 能力随配置变化 → 方法（STREAMING=None 或根本没声明都会走到这）
    fn = getattr(provider, "streaming_capable", None)
    if callable(fn):
        try:
            return Capability.STREAM if fn() else Capability.WHOLE
        except Exception:
            return Capability.WHOLE
    # 3) 老接口兼容
    fn = getattr(provider, "can_stream", None)
    if callable(fn):
        try:
            return Capability.STREAM if fn() else Capability.WHOLE
        except Exception:
            return Capability.WHOLE
    return Capability.UNKNOWN


class Resolution:
    """一次裁决的结果：走哪条路 + 为什么 + 是否配置与能力不符。"""

    __slots__ = ("use_stream", "capability", "policy", "reason", "mismatch")

    def __init__(self, use_stream: bool, capability: Capability,
                 policy: Policy, reason: str, mismatch: bool = False):
        self.use_stream = use_stream
        self.capability = capability
        self.policy = policy
        self.reason = reason
        self.mismatch = mismatch   # True = 用户要流式但 provider 没实现

    def as_dict(self) -> dict:
        return {
            "use_stream": self.use_stream,
            "capability": self.capability.value,
            "policy": self.policy.value,
            "reason": self.reason,
            "mismatch": self.mismatch,
        }

    def __repr__(self) -> str:
        return (f"Resolution(use_stream={self.use_stream}, "
                f"capability={self.capability.value}, policy={self.policy.value}, "
                f"mismatch={self.mismatch})")


def resolve_stream(cfg_entry: dict | None, provider=None, *,
                   label: str = "provider") -> Resolution:
    """裁决：这份配置 + 这个 provider，实际该走流式还是整句。

    cfg_entry = 该 provider 在 config 里的条目（读 `stream:` 键）。
    provider = **active provider 实例**（调用方负责只传 active 环，别传兜底环）。
    """
    entry = cfg_entry or {}
    policy = parse_policy(entry.get("stream"))
    cap = detect_capability(provider)

    if policy is Policy.OFF:
        reason = f"{label} 策略=off（配置强制整句）"
        if cap is Capability.STREAM:
            reason += "；provider 其实支持流式，想用就把 stream 改成 auto/on"
        return Resolution(False, cap, policy, reason)

    if policy is Policy.ON:
        if cap.can_stream:
            return Resolution(True, cap, policy, f"{label} 策略=on 且具备流式能力")
        # 要流式但没实现：不能崩（保住可用性），但要让人看见配置错了
        return Resolution(
            False, cap, policy,
            f"{label} 策略=on 但 provider 未实现流式 → 降级整句"
            f"（能力={cap.value}；检查该 provider 文档或把 stream 改成 auto）",
            mismatch=True)

    # AUTO：支持就流式（用户要的默认行为）
    if cap.can_stream:
        return Resolution(True, cap, policy, f"{label} 策略=auto 且具备流式能力 → 优先流式")
    if cap is Capability.UNKNOWN:
        return Resolution(False, cap, policy,
                          f"{label} 策略=auto，provider 未声明能力 → 整句"
                          f"（建议加类属性 STREAMING = True/False）")
    return Resolution(False, cap, policy, f"{label} 策略=auto 但无流式能力 → 整句")


def describe_capability(provider) -> dict:
    """health / bff 用：能力 + 声明方式（不含任何 key）。"""
    cap = detect_capability(provider)
    how = "none"
    flag = getattr(provider, "STREAMING", "__absent__")
    if isinstance(flag, bool):
        how = "STREAMING"
    elif callable(getattr(provider, "streaming_capable", None)):
        how = "streaming_capable()" + (" (STREAMING=None)" if flag is None else "")
    elif callable(getattr(provider, "can_stream", None)):
        how = "can_stream() (legacy)"
    return {"streaming": cap.can_stream, "capability": cap.value, "declared_by": how}
