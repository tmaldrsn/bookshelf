"""B57 backup status, B58 logs and health."""
import json
import os
import time

from fastapi.testclient import TestClient

from app import backup, db


def test_never_then_ok_after_a_backup(tmp_path):
    assert backup.status()["state"] == "never"
    backup.create_backup(tmp_path / "bk", keep=5)
    st = backup.status()
    assert st["state"] == "ok"
    assert st["age_days"] < 0.01


def test_stale_after_three_days_and_failure_is_reported(tmp_path):
    out = backup.create_backup(tmp_path / "bk", keep=5)
    old = time.time() - 4 * 86400
    (db.DATA_DIR / "backup-status.json").write_text(json.dumps({"ok": True, "at": old}), encoding="utf-8")
    os.utime(out, (old, old))
    assert backup.status()["state"] == "stale"
    backup.record_status(False, "disk full")
    st = backup.status()
    assert st["state"] == "failed" and st["message"] == "disk full" and st["age_days"] > 3
    backup.create_backup(tmp_path / "bk", keep=5)   # a later success clears the failure
    assert backup.status()["state"] == "ok"


def test_a_failed_backup_run_is_recorded(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "integrity_ok", lambda _p: False)
    monkeypatch.setattr("sys.argv", ["backup", "--dest", str(tmp_path / "bk")])
    try:
        backup.main()
    except RuntimeError:
        pass
    assert backup.status()["state"] == "failed"


def test_config_and_health_report_the_backup_state(client, add):
    add("Dune")
    assert client.get("/api/config").json()["backup"]["state"] == "never"
    h = client.get("/api/health").json()
    assert h["ok"] is True and h["database"] == "ok" and h["books"] == 1 and h["backup"]["state"] == "never"
    assert h["version"] and h["uptime_seconds"] >= 0


def test_unexpected_errors_are_logged_and_answered_plainly(monkeypatch):
    from app import main

    def boom(*_a, **_k):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(db, "list_wishes", boom)
    c = TestClient(main.app, raise_server_exceptions=False)
    r = c.get("/api/wishes")
    assert r.status_code == 500 and r.json()["code"] == "server_error"
    text = main.LOG_PATH.read_text(encoding="utf-8")
    assert "kaboom" in text and "/api/wishes" in text
