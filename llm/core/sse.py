"""SSE 增量解析（OpenAI chat/completions 流式协议）。

喂任意字节块（可半行/多行），吐出 data 载荷文本；遇 [DONE] 置 finished。
心跳行（":" 开头）、空行、非 data 行一律忽略。
"""
from __future__ import annotations


class SseParser:
    def __init__(self):
        self._buf = ""
        self.finished = False

    def feed(self, chunk: str) -> list[str]:
        out: list[str] = []
        self._buf += chunk
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            data = self._handle_line(line.rstrip("\r"))
            if data is not None:
                out.append(data)
        return out

    def flush(self) -> list[str]:
        line, self._buf = self._buf, ""
        data = self._handle_line(line.rstrip("\r"))
        return [data] if data is not None else []

    def _handle_line(self, line: str) -> str | None:
        if self.finished:
            return None
        line = line.strip()
        if not line or line.startswith(":"):   # 空行 / 心跳注释行
            return None
        if not line.startswith("data:"):
            return None
        data = line[5:].strip()
        if data == "[DONE]":
            self.finished = True
            return None
        return data
