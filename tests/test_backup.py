"""Backups: a complete archive, and no trace of one that was cut short."""
import os
import tarfile
import tempfile
import time

os.environ.setdefault("ECM_DATA_DIR", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app import backup  # noqa: E402
from app.auth import set_password  # noqa: E402
from app.config import BACKUP_DIR  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402

PW = "secret123"


def setup_module():
    global c
    c = TestClient(app)
    c.__enter__()
    with SessionLocal() as db:
        set_password(db, PW)
    c.post("/login", data={"password": PW})


def files():
    return sorted(p.name for p in BACKUP_DIR.iterdir())


def no_space(monkeypatch):
    """The disk fills up after the database is already in the archive."""
    add = tarfile.TarFile.add

    def failing(self, name, *args, **kwargs):
        if kwargs.get("arcname") == "media":
            raise OSError(28, "No space left on device")
        return add(self, name, *args, **kwargs)
    monkeypatch.setattr(tarfile.TarFile, "add", failing)


def test_a_backup_is_complete():
    path = backup.make_backup()
    assert path in backup.list_backups()
    with tarfile.open(path) as tar:
        assert {"ecm.sqlite3", "media"} <= set(tar.getnames())
    assert not any(name.endswith(".part") for name in files())


def test_a_failed_backup_leaves_nothing(monkeypatch):
    before = files()
    monkeypatch.setattr(backup, "BACKUP_KEEP", 1)  # it must not push out the good ones either
    no_space(monkeypatch)
    r = c.post("/settings/backup")
    assert r.status_code == 200 and "The backup was not made" in r.text and "No space left" in r.text
    assert files() == before


def test_unfinished_archives_are_removed_later():
    old, fresh = BACKUP_DIR / ".ecm-1.tar.gz.1.part", BACKUP_DIR / ".ecm-2.tar.gz.2.part"
    for p in (old, fresh):
        p.write_bytes(b"x")
    os.utime(old, (time.time() - 2 * 86400,) * 2)
    assert not {old, fresh} & set(backup.list_backups())
    backup.make_backup()
    assert not old.exists() and fresh.exists()  # a fresh one may still be in progress
    fresh.unlink()


def test_how_often_backups_are_made():
    from datetime import datetime, timedelta
    from app import backup
    now = datetime(2026, 12, 20, 12, 0)
    assert backup.due(24, None, now)  # never made: now
    assert not backup.due(24, now - timedelta(hours=23), now) and backup.due(24, now - timedelta(hours=24), now)
    assert backup.due(720, now - timedelta(days=31), now) and not backup.due(168, now - timedelta(days=6), now)
    assert not backup.due(0, None, now)  # off: never by itself
    assert backup.next_backup_time(0) is None


def test_the_backup_interval_setting():
    from fastapi.testclient import TestClient
    from app import backup
    from app.auth import set_password
    from app.db import SessionLocal
    from app.main import app
    with SessionLocal() as db:
        set_password(db, "secret123")
    adm = TestClient(app)
    adm.post("/login", data={"password": "secret123"})
    assert backup.interval_hours() in backup.INTERVALS
    assert TestClient(app).post("/settings/backup-interval", data={"hours": "0"}, follow_redirects=False).status_code == 303
    try:
        adm.post("/settings/backup-interval", data={"hours": "0"})
        assert backup.interval_hours() == 0
        assert "Automatic copies are off" in adm.get("/settings").text
        adm.post("/settings/backup-interval", data={"hours": "720"})
        assert backup.interval_hours() == 720 and "Next copy:" in adm.get("/settings").text
        assert "Choose how often" in adm.post("/settings/backup-interval", data={"hours": "5"}).text
        assert backup.interval_hours() == 720  # a value that is not offered changes nothing
    finally:
        adm.post("/settings/backup-interval", data={"hours": "24"})
