"""跨域共享的零依赖工具（叶子层：只 import 标准库，不 import 任何域）。

铁律 1「跨域共享只留真源在本域，其余域显式引用，不复制、不拆裂」的落点：
凡是 asr / tts / llm / session 都需要、且与业务无关的判定逻辑，真源放这里一份。
"""
from __future__ import annotations

import re


class ConfigError(RuntimeError):
    """装配期配置错误（形状/取值不合法）。

    真源放叶子层，gateway / tts 等各域都从这里取同一类，避免 provider 反向 import gateway。
    报错必须是「人话」：点出配置路径、期望形状与当前读到的值。
    """


#: 上游错误体里常见的密钥形态：OpenAI 系 `sk-...`、Bearer 头、`api_key: xxx` 键值。
_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{6,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]{6,}", re.IGNORECASE),
    re.compile(r"((?:api[_-]?key|token|secret)\s*[:=]\s*)[^\s,;}]+", re.IGNORECASE),
)


def redact_secrets(text: str, secrets=()) -> str:
    """抹掉文本里的密钥：先按调用方给的字面值替换，再按常见形态兜底。

    供应商的 4xx/5xx 响应体偶尔回显自己的 key，这段文本要进异常与日志，
    所以统一在这里脱敏，绝不原样拼出去。
    """
    out = str(text)
    for s in secrets:
        s = str(s or "")
        if len(s) >= 6:
            out = out.replace(s, "***")
    for pat in _SECRET_PATTERNS:
        out = pat.sub(lambda m: (m.group(1) + "***") if m.groups() else "***", out)
    return out
