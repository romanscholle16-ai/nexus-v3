"""Consistent backups (SQLite online backup API + specs) and restore."""
from __future__ import annotations
import datetime as dt, shutil, sqlite3, zipfile
from pathlib import Path
from ..core.config import BACKUP_DIR, DATABASE_URL, VAR, CODE_ROOT


def _db_path() -> Path | None:
    return Path(DATABASE_URL.replace("sqlite:///", "")) if DATABASE_URL.startswith("sqlite") else None


def backup(keep: int = 14, prefix: str = "nexus_backup") -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    out = BACKUP_DIR / f"{prefix}_{stamp}.zip"
    tmp = BACKUP_DIR / f".tmp_{stamp}.db"
    dbp = _db_path()
    if dbp is None:
        raise RuntimeError("non-SQLite database: use pg_dump for PostgreSQL backups")
    src = sqlite3.connect(str(dbp)); dst = sqlite3.connect(str(tmp))
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(tmp, "nexus.db")
        z.write(CODE_ROOT / "nexus" / "specs" / "btcc_specs.json", "btcc_specs.json")
    tmp.unlink()
    olds = sorted(BACKUP_DIR.glob(f"{prefix}_*.zip"))
    for o in olds[:-keep]:
        o.unlink()
    return str(out)


def restore(path: str) -> str:
    """Restore DB from a backup zip. The worker and API must be stopped first (enforced by CLI)."""
    p = Path(path) if path != "latest" else sorted(BACKUP_DIR.glob("nexus_backup_*.zip"))[-1]
    dbp = _db_path()
    with zipfile.ZipFile(p) as z:          # validate before touching anything
        if "nexus.db" not in z.namelist():
            raise ValueError(f"{p} is not a NEXUS backup")
    safety = backup(keep=20, prefix="pre_restore")   # never lose current state (separate name space)
    with zipfile.ZipFile(p) as z:
        z.extract("nexus.db", VAR / ".restore")
    for ext in ("-wal", "-shm"):
        f = Path(str(dbp) + ext)
        if f.exists():
            f.unlink()
    shutil.move(str(VAR / ".restore" / "nexus.db"), str(dbp))
    return f"restored {p.name} (pre-restore safety backup: {Path(safety).name})"
