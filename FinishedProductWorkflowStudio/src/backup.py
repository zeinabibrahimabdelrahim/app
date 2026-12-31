from __future__ import annotations

import logging
import os
import secrets
import sqlite3
import shutil
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from .database import connect, transaction

logger = logging.getLogger(__name__)


def create_archive(database_path: str | Path, uploads_path: str | Path) -> Path:
    uploads = Path(uploads_path)
    backup_dir = uploads / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backup_dir / f"workflow-backup-{stamp}-{secrets.token_hex(3)}.zip"
    temporary_archive = target.with_suffix(".zip.tmp")
    db_size = Path(database_path).stat().st_size
    upload_size = sum(file.stat().st_size for file in uploads.rglob("*") if file.is_file() and "backups" not in file.relative_to(uploads).parts)
    required = 2 * db_size + upload_size + 32 * 1024 * 1024
    if shutil.disk_usage(backup_dir).free < required:
        raise OSError("Not enough free disk space to create a complete backup")
    with tempfile.TemporaryDirectory() as temp_dir:
        snapshot = Path(temp_dir) / "database.sqlite"
        source = connect(database_path)
        destination = sqlite3.connect(snapshot)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        try:
            with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
                archive.write(snapshot, "database.sqlite")
                for file in uploads.rglob("*"):
                    if file.is_file() and "backups" not in file.relative_to(uploads).parts:
                        archive.write(file, f"uploads/{file.relative_to(uploads).as_posix()}")
            os.replace(temporary_archive, target)
        except Exception:
            temporary_archive.unlink(missing_ok=True)
            raise
    return target


def prune_archives(uploads_path: str | Path, keep: int) -> None:
    archives = sorted(
        (Path(uploads_path) / "backups").glob("workflow-backup-*.zip"),
        key=lambda item: item.stat().st_mtime,
        reverse=True,
    )
    for path in archives[max(1, keep):]:
        path.unlink(missing_ok=True)


def start_scheduler(app) -> tuple[threading.Event, threading.Thread]:
    stop = threading.Event()

    def run():
        while not stop.is_set():
            should_backup = False
            db = None
            try:
                db = connect(app.config["DATABASE"])
                with transaction(db):
                    settings = dict(db.execute("SELECT key,value FROM settings").fetchall())
                    interval = max(0.0, float(settings.get("backup_interval_hours", "24")))
                    last = int(settings.get("automatic_backup_last", "0"))
                    now = int(time.time())
                    if interval > 0 and now - last >= interval * 3600:
                        db.execute(
                            """INSERT INTO settings(key,value) VALUES('automatic_backup_last',?)
                               ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                            (str(now),),
                        )
                        should_backup = True
                    retention = max(1, min(500, int(settings.get("backup_retention", "10"))))
                if should_backup:
                    path = create_archive(app.config["DATABASE"], app.config["UPLOADS"])
                    prune_archives(app.config["UPLOADS"], retention)
                    with transaction(db):
                        db.execute(
                            "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='revision'"
                        )
                    logger.info("Automatic backup created: %s", path.name)
            except Exception:
                logger.exception("Automatic backup attempt failed")
            finally:
                if db is not None:
                    db.close()
            stop.wait(60)

    thread = threading.Thread(target=run, name="workflow-backup-scheduler", daemon=True)
    thread.start()
    return stop, thread
