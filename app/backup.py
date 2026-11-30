"""Back up the Bookshelf data: a consistent SQLite snapshot plus covers/imports, zipped.

    uv run python -m app.backup                 # create a backup and prune old ones
    uv run python -m app.backup --keep 30       # keep the 30 newest (default 14)
    uv run python -m app.backup --dest D:\\bk   # write somewhere else (e.g. another drive / cloud folder)
    uv run python -m app.backup --restore FILE  # restore a backup (stop the app first)

Safe to run while the app is running (uses SQLite's online backup API). Restore refuses to run while the
app is listening on its port.
Destination defaults to $BOOKSHELF_BACKUP_DIR, else data/backups.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

from app import db  # noqa: E402  (after load_dotenv so BOOKSHELF_DATA_DIR is honored)

PREFIX = "bookshelf-backup-"
DIRS = ("covers", "imports")


STALE_AFTER_DAYS = 3   # the app warns when the last good backup is older than this


def _status_file() -> Path:
    return db.DATA_DIR / "backup-status.json"


def record_status(ok: bool, message: str = "", file: str = "") -> None:
    """Remember how the last backup went, so the app can show it (B57)."""
    try:
        db.DATA_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()
        try:   # a failure must not forget when the last good backup was
            before = json.loads(_status_file().read_text(encoding="utf-8"))
            last_ok = before["at"] if before.get("ok") else before.get("last_ok", 0)
        except (OSError, ValueError, KeyError):
            last_ok = 0
        _status_file().write_text(
            json.dumps({"ok": ok, "at": now, "last_ok": now if ok else last_ok, "message": message, "file": file}),
            encoding="utf-8")
    except OSError:
        pass   # a status note is never worth failing a backup over


def status() -> dict:
    """{state: ok | stale | failed | never, age_days, at, message}. Never raises."""
    last_ok, failed_at, message = 0.0, 0.0, ""
    try:
        info = json.loads(_status_file().read_text(encoding="utf-8"))
        if info.get("ok"):
            last_ok = float(info["at"])
        else:
            failed_at, message = float(info["at"]), info.get("message") or ""
            last_ok = float(info.get("last_ok") or 0)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:   # backups made before the status file existed (or by hand) still count
        last_ok = max([last_ok, *(f.stat().st_mtime for f in default_dest().glob(f"{PREFIX}*.zip"))])
    except OSError:
        pass
    now = time.time()
    age = (now - last_ok) / 86400 if last_ok else None
    if failed_at > last_ok:
        return {"state": "failed", "at": failed_at, "age_days": age, "message": message or "The last backup failed"}
    if not last_ok:
        return {"state": "never", "at": None, "age_days": None, "message": "No backup yet"}
    return {"state": "stale" if age > STALE_AFTER_DAYS else "ok", "at": last_ok, "age_days": age, "message": ""}


def default_dest() -> Path:
    return Path(os.environ.get("BOOKSHELF_BACKUP_DIR") or db.DATA_DIR / "backups")


def integrity_ok(path: Path) -> bool:
    """PRAGMA integrity_check on a database file."""
    try:
        conn = sqlite3.connect(path)
        try:
            return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            conn.close()
    except sqlite3.DatabaseError:
        return False


def snapshot(src_path: Path, dst_path: Path) -> None:
    """Consistent copy of a (possibly WAL-mode, in-use) database via SQLite's backup API."""
    src = sqlite3.connect(src_path, timeout=30)
    dst = sqlite3.connect(dst_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def app_is_running() -> bool:
    """True when something is listening on the app's host and port."""
    host = os.environ.get("BOOKSHELF_HOST", "127.0.0.1")
    if host in ("0.0.0.0", "::", ""):
        host = "127.0.0.1"
    port = int(os.environ.get("BOOKSHELF_PORT", "8765"))
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def create_backup(dest: Path, keep: int) -> Path:
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = dest / f"{PREFIX}{stamp}.zip"
    tmp_out = out.with_suffix(".zip.part")

    with tempfile.TemporaryDirectory() as td:
        snap = Path(td) / "bookshelf.db"
        snapshot(db.DB_PATH, snap)
        if not integrity_ok(snap):
            raise RuntimeError("database snapshot failed PRAGMA integrity_check; no backup written")

        with zipfile.ZipFile(tmp_out, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "bookshelf.db")
            for name in DIRS:
                base = db.DATA_DIR / name
                if not base.is_dir():
                    continue
                for f in base.rglob("*"):
                    if f.is_file():
                        z.write(f, f.relative_to(db.DATA_DIR).as_posix())

    # verify before keeping
    with zipfile.ZipFile(tmp_out) as z:
        if z.testzip() is not None:
            tmp_out.unlink()
            raise RuntimeError("backup zip failed integrity check")
    tmp_out.replace(out)

    for old in sorted(dest.glob(f"{PREFIX}*.zip"))[:-keep] if keep > 0 else []:
        old.unlink()
    record_status(True, file=out.name)
    return out


def restore(archive: Path) -> None:
    if not archive.is_file():
        sys.exit(f"No such backup: {archive}")
    if app_is_running():
        sys.exit("The app is running. Stop it first (restoring under a running app can corrupt the data).")
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for member in z.namelist():
            target = (db.DATA_DIR / member).resolve()
            if db.DATA_DIR.resolve() not in target.parents:
                sys.exit(f"Refusing unsafe path in archive: {member}")
        # Check the database inside the archive before touching anything.
        with tempfile.TemporaryDirectory() as td:
            probe = Path(td) / "bookshelf.db"
            probe.write_bytes(z.read("bookshelf.db"))
            if not integrity_ok(probe):
                sys.exit("The backup's database failed PRAGMA integrity_check. Nothing was restored.")

        # Keep what's there, just in case. The backup API includes changes still sitting in the -wal file.
        safety = None
        if db.DB_PATH.exists():
            safety = db.DB_PATH.with_name(f"bookshelf.db.before-restore-{datetime.now():%Y%m%d-%H%M%S}")
            snapshot(db.DB_PATH, safety)
            print(f"Existing database saved as {safety}")
        for ext in ("-wal", "-shm"):
            Path(str(db.DB_PATH) + ext).unlink(missing_ok=True)
        z.extractall(db.DATA_DIR)

    if not integrity_ok(db.DB_PATH):
        if safety:
            snapshot(safety, db.DB_PATH)
        sys.exit("The restored database failed PRAGMA integrity_check"
                 + (f"; the previous database was put back (copy at {safety})." if safety else "."))
    print(f"Restored {archive} into {db.DATA_DIR}")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dest", type=Path, default=None)
    p.add_argument("--keep", type=int, default=14, help="backups to keep (0 = keep all)")
    p.add_argument("--restore", type=Path, metavar="ARCHIVE")
    args = p.parse_args()

    if args.restore:
        restore(args.restore)
        return
    try:
        out = create_backup(args.dest or default_dest(), args.keep)
    except Exception as e:
        record_status(False, message=str(e))
        raise
    print(f"Backup written: {out} ({out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
