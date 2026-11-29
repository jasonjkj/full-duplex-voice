"""运行期日志落盘契约（2026-11-14：重启不丢现场）。

守三条：
 1. 调 `setup(dir)` 后，`log()` 同时进文件（`.local/logs/voice.log` 的同一实现）。
 2. **重启不清空**：同一目录再次 setup（模拟新进程）只追加，旧内容还在。
 3. 按大小滚动：超过 `max_bytes` 生成 `.1` 备份，不会无限长。
"""
import logging

from common import runlog


def _read(path):
    return path.read_text(encoding="utf-8")


def test_log_lands_in_file(tmp_path):
    path = runlog.setup(tmp_path)
    runlog.log("[test] hello", 42)
    text = _read(path)
    assert "[test] hello 42" in text
    assert path.name == "voice.log"


def test_restart_appends_not_truncates(tmp_path):
    """模拟进程重启：再次 setup 同一目录，上一轮的行必须还在。"""
    path = runlog.setup(tmp_path)
    runlog.log("[test] 第一轮")
    # 新进程 = 同一模块重新 setup 同一目录（不 reset、不清文件）
    assert runlog.setup(tmp_path) == path
    runlog.log("[test] 第二轮")
    text = _read(path)
    assert "第一轮" in text and "第二轮" in text


def test_setup_is_idempotent_no_duplicate_handlers(tmp_path):
    runlog.setup(tmp_path)
    runlog.setup(tmp_path)
    runlog.log("[test] once")
    assert _read(tmp_path / runlog.FILENAME).count("[test] once") == 1


def test_rotates_by_size(tmp_path):
    path = runlog.setup(tmp_path, max_bytes=256, backups=2)
    for i in range(40):
        runlog.log(f"[test] 滚动行 {i:03d}", "x" * 20)
    assert path.exists()
    assert (tmp_path / (runlog.FILENAME + ".1")).exists()


def test_startup_boundary_is_logged_once_per_setup(tmp_path):
    """每进程一条启动边界：读日志的人据此知道上下文从哪开始。"""
    path = runlog.setup(tmp_path)
    text = _read(path)
    assert "进程启动" in text
    assert text.count("进程启动") == 1


def test_warning_lands_in_file_too(tmp_path, capsys):
    """WARN 控制台仍走 stderr（既有格式），同时必须进文件。"""
    path = runlog.setup(tmp_path)
    runlog.warn("WARN env: 冲突示例")
    assert "WARN env: 冲突示例" in capsys.readouterr().err
    assert "WARN env: 冲突示例" in _read(path)


def test_console_only_without_dir():
    assert runlog.setup(None) is None
    runlog.log("[test] console only")     # 不炸、不抛
    assert isinstance(runlog._logger, logging.Logger)
