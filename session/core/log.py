"""运行期日志入口（session 域内共用）。

2026-11-06 自 `turn.py` 抽出，保证 `session` / `turn` / `barge` / `playback` 共用一份实现；
2026-11-14 起统一委托 `common.runlog`：控制台 + `.local/logs/voice.log`（追加写 + 按大小
滚动），进程重启不再把上一轮现场清零。调用点与文本格式不变。
"""
from common.runlog import log as _log

__all__ = ["_log"]
