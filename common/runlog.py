"""运行期日志的唯一落点：控制台 + 滚动文件（`.local/logs/voice.log`）。

为什么要有它（2026-11-14）：
 - 现场排障全靠这些行（口径见 `docs/2026-11-08-日志与观测-事件表.md`）；
 - 以前只有 stdout，启动脚本用 `Start-Process -RedirectStandardOutput` **覆盖写**，
   每次重启就把上一轮现场清零（2026-11-13 已为此丢过一次会话日志）；
 - 这里把输出同时写进 `.local/logs/voice.log`（append + 按大小滚动），
   重启只会在文件里多一条启动边界，不再覆盖历史。

纪律：
 - 叶子模块：只用标准库，不 import 任何域；调用方把日志目录传进来。
 - 一行一条、时间戳在这里统一加；各域原有的 `_log` 变成薄别名，
   文本前缀（`[vad]` / `[session]` / `[tts]` …）仍是唯一分组方式，格式零变化。
 - 本模块只负责「写到哪」，不脱敏；key/token 不进日志仍由各调用点保证。
"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

#: 文件名固定：看日志的人不用猜本次是哪个端口/哪次构建。
FILENAME = "voice.log"
#: 单文件上限 10MB、保留 5 份（≈ 60MB 封顶），够排一次完整故障又不撑爆磁盘。
MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 5

_LOGGER_NAME = "zhiqiu_voice"
_FMT = logging.Formatter("%(asctime)s.%(msecs)03d %(message)s", "%H:%M:%S")

_logger = logging.getLogger(_LOGGER_NAME)
#: 警告专用：控制台保持既有 stderr 裸行，同时写进日志文件（不进 stdout 副本）。
_warn_logger = logging.getLogger(_LOGGER_NAME + ".warn")
_file_path: Path | None = None


class _StdoutHandler(logging.StreamHandler):
    """始终写**当前** `sys.stdout`（不在创建时绑死）。

    这样启动脚本重定向、pytest `capsys` 都还能抓到控制台输出；日志文件另走
    RotatingFileHandler，两者互不影响。
    """

    @property
    def stream(self):
        return sys.stdout

    @stream.setter
    def stream(self, _value):   # StreamHandler.__init__ 会赋值，忽略即可
        pass


def _ensure_console() -> None:
    """控制台 handler 只装一次（保留脚本重定向到 .log 的既有用法）。"""
    if _logger.handlers:
        return
    _logger.setLevel(logging.INFO)
    _logger.propagate = False
    sh = _StdoutHandler()
    sh.setFormatter(_FMT)
    _logger.addHandler(sh)


def setup(log_dir: Path | str | None = None, *,
          max_bytes: int = MAX_BYTES, backups: int = BACKUPS) -> Path | None:
    """装好日志落点（幂等）。`log_dir=None` = 只控制台（单测/脚本场景）。

    同一目录重复调用不重复挂 handler，也不会清空文件 —— 这正是「重启不丢现场」。
    返回实际日志文件路径（只落控制台时为 None）。
    """
    _ensure_console()
    if log_dir is None:
        return None

    path = Path(log_dir) / FILENAME
    if _file_path == path and any(isinstance(h, RotatingFileHandler)
                                  for h in _logger.handlers):
        return path

    # 换目录（或首次）：摘掉旧的文件 handler，避免一份日志写两处。
    for h in list(_logger.handlers):
        if isinstance(h, RotatingFileHandler):
            _logger.removeHandler(h)
            h.close()
    for h in list(_warn_logger.handlers):
        _warn_logger.removeHandler(h)
        h.close()

    path.parent.mkdir(parents=True, exist_ok=True)
    fh = RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups,
                             encoding="utf-8")
    fh.setFormatter(_FMT)
    _logger.addHandler(fh)
    # 警告同一份文件（同一 handler 实例可挂多个 logger），控制台仍走 stderr。
    _warn_logger.setLevel(logging.INFO)
    _warn_logger.propagate = False
    _warn_logger.addHandler(fh)
    globals()["_file_path"] = path

    # 重启边界：这条每进程一条，读日志的人据此知道上下文从哪开始。
    _logger.info("=== 进程启动 pid=%d  日志 %s（上限 %dMB × %d 份，追加写）===",
                 os.getpid(), path, max_bytes // (1024 * 1024), backups)
    return path


def log(*a) -> None:
    """写一行运行期日志（各域 `_log` 的统一实现）。"""
    _ensure_console()
    _logger.info("%s", " ".join(str(x) for x in a))


def warn(*a) -> None:
    """警告一行：控制台保持既有 `stderr` 裸行，同时写进日志文件。

    `setup()` 之前（还没定落点）只打 stderr，不炸。
    """
    msg = " ".join(str(x) for x in a)
    print(msg, file=sys.stderr, flush=True)
    if _file_path is not None:
        _warn_logger.warning("%s", msg)
