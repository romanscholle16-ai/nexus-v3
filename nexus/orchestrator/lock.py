"""Cross-platform single-instance PID locks."""
from __future__ import annotations
import os
from ..core.config import VAR


def _path(name):
    return VAR / f"{name}.pid"


def read_pid(name: str) -> int | None:
    p = _path(name)
    try:
        return int(p.read_text().strip())
    except Exception:
        return None


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    import psutil
    if not psutil.pid_exists(pid):
        return False
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def acquire_lock(name: str) -> bool:
    pid = read_pid(name)
    if pid and pid != os.getpid() and pid_alive(pid):
        return False
    _path(name).write_text(str(os.getpid()))
    return True


def release_lock(name: str):
    if read_pid(name) == os.getpid():
        try:
            _path(name).unlink()
        except FileNotFoundError:
            pass
