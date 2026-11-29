"""LLM 域私有异常。

放在 `core/` 而不是 `providers/`：providers 目录是「插文件即 type」的注册面，
错误类型不是 provider，放进去会被未来的契约扫描误当成实现。
"""
from __future__ import annotations


class LlmError(RuntimeError):
    """LLM 域错误。`status` = 上游 HTTP 状态码（有则填）：调用方按**字段**判定，
    不再对错误文案做 `"400" in msg` 这类子串匹配。"""

    def __init__(self, msg: str, status: int | None = None):
        super().__init__(msg)
        self.status = status


class ContextOverflowError(LlmError):
    """上游因「上下文/输入超限」拒绝（Ark 400 `exceed max message tokens` 一类）。

    与「会话链失效」是两件事：链坏了重开一条能好，超限重投只会把同一份（或更大的）
    内容再打一遍，必然再失败。所以本类型**不进 fail-open 重投路径**，直接上抛。
    """
