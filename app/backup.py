"""Backups: a snapshot of the database + all files in one .tar.gz in DATA_DIR/backups.
By hand:  python -m app.backup      On a schedule: python -m app.backup --loop (a service in docker-compose),
which follows how often Settings says (or not at all) and needs no restart when that changes."""
import os
import sqlite3
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from .config import BACKUP_DIR, BACKUP_KEEP, DB_PATH, MEDIA_DIR


# what can go wrong while a copy is made: no space, a read-only disk, a damaged database
ERRORS = (OSError, sqlite3.Error, tarfile.TarError)

# how often the copies are made, in hours (Settings → Backups); 0: never by itself, only "Make one now"
INTERVALS = (0, 24, 168, 720)  # never, daily, weekly, every 30 days
DEFAULT_INTERVAL = 24
SETTING = "backup_interval"
CHECK_EVERY = 600     # the loop looks at the setting and the last copy every 10 minutes
RETRY_AFTER = 3600    # after a failed copy, the next try in an hour


def interval_hours(db_path: Path = DB_PATH) -> int:
    """The interval from the settings (read straight from the database: the loop runs as its own process)."""
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    except sqlite3.Error:
        row = None
    try:
        hours = int(row[0]) if row else DEFAULT_INTERVAL
    except ValueError:
        hours = DEFAULT_INTERVAL
    return hours if hours in INTERVALS else DEFAULT_INTERVAL


def last_backup_time() -> datetime | None:
    newest = next(iter(list_backups()), None)
    return datetime.fromtimestamp(newest.stat().st_mtime) if newest else None


def next_backup_time(hours: int, last: datetime | None = None) -> datetime | None:
    """When the loop will make the next copy (None: switched off)."""
    if not hours:
        return None
    last = last if last is not None else last_backup_time()
    return datetime.now() if last is None else max(datetime.now(), last + timedelta(hours=hours))


def due(hours: int, last: datetime | None, now: datetime) -> bool:
    return bool(hours) and (last is None or now - last >= timedelta(hours=hours))


def make_backup() -> Path:
    """The archive gets its real name only when it is complete: one cut short (no space, power loss) must not
    look like a good copy, or push a good one out of the last BACKUP_KEEP."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = BACKUP_DIR / f"ecm-{stamp}.tar.gz"
    part = BACKUP_DIR / f".{out.name}.{os.getpid()}.part"
    _remove_abandoned()
    try:
        _write(part)
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    prune()
    return out


def _write(path: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "ecm.sqlite3"
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(snap)
        with dst:
            src.backup(dst)  # a safe copy even while the site is running
        src.close()
        dst.close()
        with open(path, "wb") as f:
            with tarfile.open(fileobj=f, mode="w:gz") as tar:
                tar.add(snap, arcname="ecm.sqlite3")
                tar.add(MEDIA_DIR, arcname="media")
            f.flush()
            os.fsync(f.fileno())  # really on the disk before it is renamed


def _remove_abandoned() -> None:
    """Unfinished archives left by a power loss. Fresh ones may belong to a copy being made right now."""
    for p in BACKUP_DIR.glob(".ecm-*.part"):
        try:
            if time.time() - p.stat().st_mtime > 24 * 3600:
                p.unlink()
        except FileNotFoundError:
            pass


def list_backups() -> list[Path]:
    return sorted(BACKUP_DIR.glob("ecm-*.tar.gz"), reverse=True)


def prune():
    for old in list_backups()[BACKUP_KEEP:]:
        old.unlink(missing_ok=True)


if __name__ == "__main__":
    if "--loop" in sys.argv:  # for docker: as often as Settings says, counted from the last copy
        time.sleep(120)  # let the web service create the database first
        failed_at = 0.0
        while True:
            if DB_PATH.exists() and time.time() - failed_at >= RETRY_AFTER \
                    and due(interval_hours(), last_backup_time(), datetime.now()):
                try:
                    print("backup:", make_backup(), flush=True)
                except ERRORS as e:
                    failed_at = time.time()
                    print("backup failed, next try in an hour:", e, flush=True)
            time.sleep(CHECK_EVERY)
    else:
        print(make_backup())
