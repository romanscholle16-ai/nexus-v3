"""Consistent backups (SQLite online backup API + specs) with an integrity manifest, verification and restore.

Each backup zip contains nexus.db, btcc_specs.json and MANIFEST.json (sha256 + size of every member,
PRAGMA integrity_check result and row counts of the research tables). RESTORE verifies the archive
completely (zip CRC, manifest hashes, SQLite integrity_check, required tables) BEFORE touching the
live database, and always writes a pre-restore safety backup first."""
from __future__ import annotations
import datetime as dt, hashlib, json, shutil, sqlite3, tempfile, zipfile
from pathlib import Path
from ..core.config import BACKUP_DIR, DATABASE_URL, VAR, CODE_ROOT

REQUIRED_TABLES = ("experiments", "strategies", "graveyard", "stage_reports", "datasets", "hypotheses", "audit_log")
COUNT_TABLES = ("experiments", "strategies", "graveyard", "stage_reports", "datasets", "paper_orders", "audit_log")


def _db_path() -> Path | None:
    return Path(DATABASE_URL.replace("sqlite:///", "")) if DATABASE_URL.startswith("sqlite") else None


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _db_facts(db: Path) -> dict:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        ic = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNT_TABLES if t in tables}
    finally:
        con.close()
    return {"integrity_check": ic, "tables": sorted(tables), "row_counts": counts}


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
    facts = _db_facts(tmp)
    if facts["integrity_check"] != "ok":
        tmp.unlink(); raise RuntimeError(f"live database failed integrity_check: {facts['integrity_check']}")
    specs = CODE_ROOT / "nexus" / "specs" / "btcc_specs.json"
    manifest = {"created_at": stamp, "format": 2,
                "members": {"nexus.db": {"sha256": _sha(tmp), "bytes": tmp.stat().st_size},
                            "btcc_specs.json": {"sha256": _sha(specs), "bytes": specs.stat().st_size}},
                "database": {"integrity_check": facts["integrity_check"], "row_counts": facts["row_counts"]}}
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(tmp, "nexus.db")
        z.write(specs, "btcc_specs.json")
        z.writestr("MANIFEST.json", json.dumps(manifest, indent=1))
    tmp.unlink()
    ok, why = verify(out)
    if not ok:
        out.unlink(); raise RuntimeError(f"backup failed self-verification: {why}")
    olds = sorted(BACKUP_DIR.glob(f"{prefix}_*.zip"))
    for o in olds[:-keep]:
        o.unlink()
    return str(out)


def verify(path: str | Path) -> tuple[bool, str]:
    """Full integrity verification of a backup zip without touching the live database."""
    p = Path(path)
    try:
        with zipfile.ZipFile(p) as z:
            bad = z.testzip()
            if bad:
                return False, f"zip CRC error in {bad}"
            names = z.namelist()
            if "nexus.db" not in names:
                return False, "not a NEXUS backup (nexus.db missing)"
            with tempfile.TemporaryDirectory(dir=str(VAR)) as td:
                z.extract("nexus.db", td); db = Path(td) / "nexus.db"
                if "MANIFEST.json" in names:
                    man = json.loads(z.read("MANIFEST.json"))
                    if _sha(db) != man["members"]["nexus.db"]["sha256"]:
                        return False, "nexus.db sha256 does not match manifest"
                    if "btcc_specs.json" in names and \
                            hashlib.sha256(z.read("btcc_specs.json")).hexdigest() != man["members"]["btcc_specs.json"]["sha256"]:
                        return False, "btcc_specs.json sha256 does not match manifest"
                facts = _db_facts(db)
        if facts["integrity_check"] != "ok":
            return False, f"SQLite integrity_check: {facts['integrity_check']}"
        missing = [t for t in REQUIRED_TABLES if t not in facts["tables"]]
        if missing:
            return False, f"required tables missing: {missing}"
        return True, f"ok ({'manifest verified, ' if 'MANIFEST.json' in names else 'legacy backup without manifest, '}rows {facts['row_counts']})"
    except (zipfile.BadZipFile, sqlite3.DatabaseError, OSError, KeyError, ValueError) as e:
        return False, f"unreadable backup: {e!r}"


def latest() -> Path:
    c = sorted(BACKUP_DIR.glob("nexus_backup_*.zip"))
    if not c:
        raise FileNotFoundError("no backups found")
    return c[-1]


def restore(path: str) -> str:
    """Restore DB from a backup zip. The worker and API must be stopped first (enforced by CLI)."""
    p = Path(path) if path != "latest" else latest()
    ok, why = verify(p)                     # verify BEFORE touching anything
    if not ok:
        raise ValueError(f"refusing to restore {p.name}: {why}")
    dbp = _db_path()
    safety = backup(keep=20, prefix="pre_restore")   # never lose current state (separate name space)
    with zipfile.ZipFile(p) as z:
        z.extract("nexus.db", VAR / ".restore")
    from ..core.db import reset_engine
    reset_engine()                          # release pooled connections (Windows file locks)
    for ext in ("-wal", "-shm"):
        f = Path(str(dbp) + ext)
        if f.exists():
            f.unlink()
    shutil.move(str(VAR / ".restore" / "nexus.db"), str(dbp))
    reset_engine()
    return f"restored {p.name} [{why}] (pre-restore safety backup: {Path(safety).name})"
