"""Size-based rotation for logs that are written by redirected child stdout (*.out.log) or opened
per write (supervisor.log). Rotation happens when the file is not held open (before a child is
spawned), which also works on Windows where open files cannot be renamed."""
from __future__ import annotations
from pathlib import Path

MAX_BYTES = 10_000_000
KEEP = 3


def rotate(path: Path, max_bytes: int = MAX_BYTES, keep: int = KEEP) -> bool:
    path = Path(path)
    try:
        if not path.exists() or path.stat().st_size < max_bytes:
            return False
        for i in range(keep - 1, 0, -1):
            src = path.with_name(f"{path.name}.{i}")
            if src.exists():
                dst = path.with_name(f"{path.name}.{i + 1}")
                dst.unlink(missing_ok=True); src.rename(dst)
        first = path.with_name(f"{path.name}.1")
        first.unlink(missing_ok=True); path.rename(first)
        return True
    except OSError:
        return False      # file in use (Windows): try again next time
