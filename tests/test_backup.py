import zipfile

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
