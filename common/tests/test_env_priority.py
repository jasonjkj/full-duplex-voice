"""env 引导的优先级契约（2026-11-05 拍板）。

口径：**进程环境 > .local/gateway.env > 仓根 .env**（就近原则把仓根 `.env` 当主源，
`.local/gateway.env` 降为机器私有覆盖层）。同名冲突必须 WARN 并说明谁赢、谁被忽略；
启动报账只报来源与数量，不打印任何值。
"""
from __future__ import annotations

import os
from pathlib import Path

from common import env

DUMMY = "sk-test-dummy"


def _write(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def _cleanup(*names: str) -> None:
    for n in names:
        os.environ.pop(n, None)


def test_root_dotenv_is_read(tmp_path, monkeypatch, capsys):
    """修前红：旧实现只读 .local/gateway.env，仓根 .env 里的变量读不到。"""
    name = "PRIORITY_ROOT_ONLY_VAR"
    _cleanup(name)
    root = _write(tmp_path / ".env", f"{name}={DUMMY}\n")
    local = tmp_path / "gateway.env"          # 不存在
    try:
        env.load_env(env_path=local, root_env_path=root, report=False)
        assert os.environ[name] == DUMMY
    finally:
        _cleanup(name)


def test_local_overrides_root_and_warns(tmp_path, capsys):
    """两层同名：采用 .local/gateway.env，WARN 说明忽略仓根 .env。"""
    name = "PRIORITY_LOCAL_WINS_VAR"
    _cleanup(name)
    local = _write(tmp_path / "gateway.env", f"{name}=local-{DUMMY}\n")
    root = _write(tmp_path / ".env", f"{name}=root-{DUMMY}\n")
    try:
        env.load_env(env_path=local, root_env_path=root, report=False)
        assert os.environ[name] == f"local-{DUMMY}"
        err = capsys.readouterr().err
        assert f"WARN env: {name}" in err
        assert "采用 .local/gateway.env" in err
        assert "忽略 仓根 .env" in err
    finally:
        _cleanup(name)


def test_process_env_wins_over_both_files(tmp_path, monkeypatch, capsys):
    """进程环境已有值 → 两层文件都不许覆盖，WARN 说明忽略两处文件。"""
    name = "PRIORITY_PROC_WINS_VAR"
    _cleanup(name)
    monkeypatch.setenv(name, f"proc-{DUMMY}")
    local = _write(tmp_path / "gateway.env", f"{name}=local-{DUMMY}\n")
    root = _write(tmp_path / ".env", f"{name}=root-{DUMMY}\n")
    env.load_env(env_path=local, root_env_path=root, report=False)
    assert os.environ[name] == f"proc-{DUMMY}"
    err = capsys.readouterr().err
    assert f"WARN env: {name}" in err
    assert "采用 进程环境" in err
    assert "忽略 .local/gateway.env、仓根 .env" in err


def test_startup_report_counts_sources_without_values(tmp_path, monkeypatch, capsys):
    """报账格式：env: .env(n) .local/gateway.env(n) 进程环境(n)，且不含任何值。"""
    f1, f2, f3 = "PRIORITY_REPORT_A", "PRIORITY_REPORT_B", "PRIORITY_REPORT_C"
    for n in (f1, f2, f3):
        _cleanup(n)
    monkeypatch.setenv(f1, DUMMY)            # 进程环境命中一个文件变量
    local = _write(tmp_path / "gateway.env", f"{f2}={DUMMY}\n")
    root = _write(tmp_path / ".env", f"{f1}={DUMMY}\n{f3}={DUMMY}\n")
    env.load_env(env_path=local, root_env_path=root)
    out = capsys.readouterr().out
    assert "env: .env(2) .local/gateway.env(1) 进程环境(1)" in out
    assert DUMMY not in out                  # 报账绝不打印值


# ---------------------------------------------------------------- WARN 去噪（2026-11-05）
def _warn_lines(err: str) -> list[str]:
    return [ln for ln in err.splitlines() if ln.startswith("WARN env:")]


def test_same_name_same_value_is_not_warned(tmp_path, capsys):
    """两层同名且值全等 → 零 WARN（真实部署 59 条全等的噪音来源）。"""
    name = "PRIORITY_EQUAL_VAR"
    _cleanup(name)
    local = _write(tmp_path / "gateway.env", f"{name}=same-value\n")
    root = _write(tmp_path / ".env", f"{name}=same-value\n")
    try:
        env.load_env(env_path=local, root_env_path=root, report=False)
        assert _warn_lines(capsys.readouterr().err) == []
    finally:
        _cleanup(name)


def test_only_differing_keys_are_warned_in_one_line(tmp_path, capsys):
    """只报值不同的键，且一次只报一条；键名点出，值不打印。"""
    same, diff, only_root = "PRIORITY_W_SAME", "PRIORITY_W_DIFF", "PRIORITY_W_ONLY_ROOT"
    for n in (same, diff, only_root):
        _cleanup(n)
    local = _write(tmp_path / "gateway.env",
                   f"{same}=same\n{diff}=local-secret-value\n")
    root = _write(tmp_path / ".env",
                  f"{same}=same\n{diff}=root-secret-value\n{only_root}=root-only\n")
    try:
        env.load_env(env_path=local, root_env_path=root, report=False)
        err = capsys.readouterr().err
        lines = _warn_lines(err)
        assert len(lines) == 1
        assert diff in lines[0] and same not in lines[0]
        assert "采用 .local/gateway.env" in lines[0]
        assert "local-secret-value" not in err and "root-secret-value" not in err
    finally:
        _cleanup(same, diff, only_root)


def test_warn_is_emitted_once_per_process_for_default_paths(tmp_path, monkeypatch, capsys):
    """同一进程内默认路径只报一次（保留 _EMITTED），避免多处 bff 刷屏。"""
    name = "PRIORITY_ONCE_VAR"
    _cleanup(name)
    local = _write(tmp_path / "gateway.env", f"{name}=local\n")
    root = _write(tmp_path / ".env", f"{name}=root\n")
    monkeypatch.setattr(env, "ENV_PATH", local)
    monkeypatch.setattr(env, "ROOT_ENV_PATH", root)
    monkeypatch.setattr(env, "_EMITTED", {"report": False, "warned": False})
    try:
        env.load_env(report=False)
        env.load_env(report=False)
        assert len(_warn_lines(capsys.readouterr().err)) == 1
    finally:
        _cleanup(name)
