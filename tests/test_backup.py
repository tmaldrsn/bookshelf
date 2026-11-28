import zipfile
from pathlib import Path

import pytest

from app import backup, db


def test_backup_and_restore_round_trip(add, data_dir):
    add("Dune", authors="Frank Herbert")
    (db.COVERS_DIR / "c.jpg").write_bytes(b"cover")
    archive = backup.create_backup(data_dir / "backups", keep=5)
    assert archive.exists()
    with zipfile.ZipFile(archive) as z:
        assert {"bookshelf.db", "covers/c.jpg"} <= set(z.namelist())

    db.delete_book(db.list_books()[0]["id"])
    (db.COVERS_DIR / "c.jpg").unlink()
    assert db.count_books() == 0

    backup.restore(archive)
    assert [b["title"] for b in db.list_books()] == ["Dune"]
    assert (db.COVERS_DIR / "c.jpg").read_bytes() == b"cover"


def test_backup_prunes_old_archives(add, data_dir):
    add("Dune")
    dest = data_dir / "backups"
    dest.mkdir()
    for n in range(3):
        (dest / f"{backup.PREFIX}2020010{n}-000000.zip").write_bytes(b"x")
    backup.create_backup(dest, keep=2)
    assert len(list(dest.glob(f"{backup.PREFIX}*.zip"))) == 2


def test_restore_safety_copy_includes_changes_still_in_the_wal(add, data_dir):
    """B08: a plain file copy of a WAL database misses changes that were not checkpointed yet."""
    import shutil
    import sqlite3

    add("Old book")
    archive = backup.create_backup(data_dir / "backups", keep=5)
    keep = sqlite3.connect(db.DB_PATH)          # an open connection stops SQLite from checkpointing
    keep.execute("SELECT count(*) FROM books").fetchone()
    add("Recent book")
    frozen = data_dir / "frozen"
    frozen.mkdir()
    for ext in ("", "-wal", "-shm"):
        shutil.copy2(str(db.DB_PATH) + ext, frozen / f"bookshelf.db{ext}")
    keep.close()
    for ext in ("", "-wal", "-shm"):             # leave only the un-checkpointed state behind
        Path(str(db.DB_PATH) + ext).unlink(missing_ok=True)
        shutil.copy2(frozen / f"bookshelf.db{ext}", str(db.DB_PATH) + ext)
    only_main_file = data_dir / "main-only.db"
    shutil.copy2(frozen / "bookshelf.db", only_main_file)    # what a plain file copy would have captured
    assert "Recent book" not in _titles(only_main_file)

    backup.restore(archive)

    safety = next(data_dir.glob("bookshelf.db.before-restore-*"))
    assert "Recent book" in _titles(safety)
    assert [b["title"] for b in db.list_books()] == ["Old book"]


def _titles(path):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(path)) as conn:
        return [r[0] for r in conn.execute("SELECT title FROM books")]


def test_restore_refuses_while_the_app_is_running(add, data_dir, free_app_port):
    import socket

    add("Dune")
    archive = backup.create_backup(data_dir / "backups", keep=5)
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", free_app_port))
        srv.listen()
        with pytest.raises(SystemExit, match="app is running"):
            backup.restore(archive)
    assert db.count_books() == 1


def test_restore_rejects_a_corrupt_backup_and_keeps_the_current_database(add, data_dir):
    add("Dune")
    bad = data_dir / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("bookshelf.db", b"this is not a database" * 100)
    with pytest.raises(SystemExit, match="integrity_check"):
        backup.restore(bad)
    assert [b["title"] for b in db.list_books()] == ["Dune"]


def test_backup_refuses_a_snapshot_that_fails_integrity_check(add, data_dir, monkeypatch):
    add("Dune")
    monkeypatch.setattr(backup, "integrity_ok", lambda _p: False)
    with pytest.raises(RuntimeError, match="integrity_check"):
        backup.create_backup(data_dir / "backups", keep=5)
    assert not list((data_dir / "backups").glob("*.zip"))
