from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


DEFAULT_ROLE_PERMISSIONS = {
    "Administrator": ["*"],
    "Receiving Analyst": [
        "samples.view", "samples.create", "samples.edit", "samples.status",
        "files.view", "files.upload", "files.download", "chat.use",
        "chat.general", "chat.private", "validation.view",
    ],
    "Finished Product Supervisor": [
        "samples.view", "samples.create", "samples.edit", "samples.status",
        "samples.assign", "samples.delete", "files.view", "files.upload", "files.download",
        "chat.use", "chat.general", "chat.private", "validation.*",
        "reports.view", "reports.export",
    ],
    "Analyst": [
        "samples.view", "samples.status", "files.view", "files.upload",
        "files.download", "chat.use", "chat.general", "chat.private",
        "validation.view",
    ],
    "Section Head": [
        "samples.view", "samples.status", "samples.assign", "files.view",
        "samples.delete", "files.download", "chat.use", "chat.general", "chat.private",
        "validation.*", "reports.view", "reports.export",
    ],
}

DEFAULT_WORKFLOW_TRANSITIONS = [
    {"from_status": "Registered", "to_status": "Received", "label": "Receive sample", "permission": "samples.status"},
    {"from_status": "Received", "to_status": "Pending", "label": "Set pending", "permission": "samples.status"},
    {"from_status": "Pending", "to_status": "Received", "label": "Return to received", "permission": "samples.status"},
    {"from_status": "Received", "to_status": "Ongoing", "label": "Start analysis", "permission": "samples.status", "requires_assignee": True},
    {"from_status": "Pending", "to_status": "Ongoing", "label": "Start analysis", "permission": "samples.status", "requires_assignee": True},
    {"from_status": "Awaiting", "to_status": "Received", "label": "Resume as received", "permission": "samples.status"},
    {"from_status": "Awaiting", "to_status": "Ongoing", "label": "Resume analysis", "permission": "samples.status", "requires_assignee": True},
    {"from_status": "Ongoing", "to_status": "Completed", "label": "Complete analysis", "permission": "samples.status", "requires_coa": True},
    {"from_status": "Completed", "to_status": "Reviewed", "label": "Review work", "permission": "samples.status", "records_reviewer": True},
    {"from_status": "Completed", "to_status": "Ongoing", "label": "Return for revision", "permission": "samples.status", "requires_comment": True},
    {"from_status": "Reviewed", "to_status": "Ongoing", "label": "Return for revision", "permission": "samples.status", "requires_comment": True},
    {"from_status": "Reviewed", "to_status": "Approved", "label": "Approve", "permission": "samples.status", "records_approver": True},
    {"from_status": "*", "to_status": "OOS", "label": "Mark as OOS", "permission": "samples.status", "requires_comment": True},
    {"from_status": "*", "to_status": "Awaiting", "label": "Mark as awaiting", "permission": "samples.status", "requires_comment": True},
    {"from_status": "OOS", "to_status": "Ongoing", "label": "Resume analysis", "permission": "samples.status", "requires_assignee": True},
]

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
        role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        overrides TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, must_change_password INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
        created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS samples (
        id INTEGER PRIMARY KEY, product TEXT NOT NULL, batch TEXT NOT NULL,
        sample_date TEXT NOT NULL, sample_time TEXT NOT NULL DEFAULT '',
        stage TEXT NOT NULL DEFAULT '', sample_type TEXT NOT NULL DEFAULT '',
        type_detail TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'Registered',
        comment TEXT NOT NULL DEFAULT '', assignee_id INTEGER REFERENCES users(id),
        creator_id INTEGER NOT NULL REFERENCES users(id), custom_fields TEXT NOT NULL DEFAULT '{}',
        deleted_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(product COLLATE NOCASE, batch COLLATE NOCASE, stage COLLATE NOCASE, sample_type COLLATE NOCASE)
    )""",
    """CREATE TABLE IF NOT EXISTS sample_history (
        id INTEGER PRIMARY KEY, sample_id INTEGER NOT NULL, actor_id INTEGER,
        action TEXT NOT NULL, details TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS attachments (
        id INTEGER PRIMARY KEY, sample_id INTEGER NOT NULL REFERENCES samples(id),
        kind TEXT NOT NULL, filename TEXT NOT NULL, stored_name TEXT NOT NULL UNIQUE,
        uploaded_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS validation_products (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS validation_files (
        id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL REFERENCES validation_products(id) ON DELETE CASCADE,
        filename TEXT NOT NULL, stored_name TEXT NOT NULL UNIQUE, uploaded_by INTEGER REFERENCES users(id),
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY, sender_id INTEGER NOT NULL REFERENCES users(id),
        recipient_id INTEGER REFERENCES users(id), body TEXT NOT NULL,
        created_at TEXT NOT NULL, deleted_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS chat_reads (
        user_id INTEGER NOT NULL REFERENCES users(id), room TEXT NOT NULL,
        last_message_id INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
        PRIMARY KEY(user_id, room)
    )""",
    """CREATE TABLE IF NOT EXISTS audit_events (
        id INTEGER PRIMARY KEY, actor_id INTEGER, action TEXT NOT NULL,
        entity TEXT NOT NULL, entity_id TEXT NOT NULL DEFAULT '',
        details TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS roles (
        name TEXT PRIMARY KEY, permissions TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS user_preferences (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        key TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL,
        PRIMARY KEY(user_id, key)
    )""",
    """CREATE TABLE IF NOT EXISTS workflow_statuses (
        name TEXT PRIMARY KEY, color TEXT NOT NULL, sort_order INTEGER NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS report_templates (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        config TEXT NOT NULL, created_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_samples_status_date ON samples(status, sample_date DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_samples_product_batch ON samples(product, batch)",
    "CREATE INDEX IF NOT EXISTS idx_samples_assignee ON samples(assignee_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_attachments_sample_kind ON attachments(sample_id, kind, id)",
    "CREATE INDEX IF NOT EXISTS idx_history_sample ON sample_history(sample_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at DESC, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(recipient_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_validation_product ON validation_files(product_id, id DESC)",
)


def utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return f"{salt.hex()}:{digest.hex()}"


def check_password(password: str, encoded: str) -> bool:
    try:
        salt_hex, digest_hex = encoded.split(":", 1)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 310_000
        ).hex()
        return secrets.compare_digest(actual, digest_hex)
    except (ValueError, TypeError):
        return False


def connect(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(str(path), timeout=15, isolation_level=None, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=15000")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA cache_size=-16000")
    return db


@contextmanager
def transaction(db: sqlite3.Connection, immediate: bool = True) -> Iterator[sqlite3.Connection]:
    deadline = time.monotonic() + 10
    while True:
        try:
            db.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            break
        except sqlite3.OperationalError as exc:
            if not any(word in str(exc).lower() for word in ("locked", "busy")) or time.monotonic() >= deadline:
                raise
            time.sleep(0.05)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise


def initialize(path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        with transaction(db):
            for statement in SCHEMA:
                db.execute(statement)
            for role, permissions in DEFAULT_ROLE_PERMISSIONS.items():
                db.execute(
                    "INSERT OR IGNORE INTO roles(name, permissions) VALUES(?, ?)",
                    (role, json.dumps(permissions)),
                )
            for order, (name, color) in enumerate((
                ("Registered", "#64748b"), ("Received", "#0ea5e9"),
                ("Pending", "#f59e0b"), ("Ongoing", "#8b5cf6"),
                ("Completed", "#10b981"), ("Reviewed", "#2563eb"),
                ("Approved", "#059669"), ("OOS", "#ef4444"),
                ("Awaiting", "#f97316"),
            )):
                db.execute(
                    "INSERT OR IGNORE INTO workflow_statuses(name, color, sort_order) VALUES(?, ?, ?)",
                    (name, color, order),
                )
            for key, value in (
                ("revision", "0"), ("audit_enabled", "1"), ("chat_enabled", "1"),
                ("app_name", "Finished Product Workflow Studio"),
                ("backup_interval_hours", "24"), ("backup_retention", "10"),
                ("backup_period_unit", "hours"), ("backup_period_value", "24"),
                ("automatic_backup_last", str(int(time.time()))),
            ):
                db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
            for key, value in (
                ("workflow_stages", json.dumps(["Finished", "Finished Product", "Semi-Finished Product", "Process Validation", "Bulk"])),
                ("workflow_sample_types", json.dumps([
                    "Production Batch", "Process Validation", "Hold Time Study",
                    "Initial", "Final", "Bulk 10 Samples", "Bulk Filling", "Stripping",
                ])),
                ("workflow_subtypes", json.dumps({
                    "Process Validation": ["Bulk 10 Samples", "Bulk Filling", "Stripping"],
                    "Hold Time Study": ["Initial Sample", "Final Sample"],
                })),
                ("workflow_custom_columns", "[]"),
                ("workflow_transitions", json.dumps([
                    {
                        **transition,
                        "id": index,
                        **{flag: bool(transition.get(flag, False)) for flag in (
                            "requires_comment", "requires_assignee", "requires_coa",
                            "records_reviewer", "records_approver",
                        )},
                    }
                    for index, transition in enumerate(DEFAULT_WORKFLOW_TRANSITIONS, 1)
                ])),
            ):
                db.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (key, value))
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
                now = utc_now()
                db.execute(
                    """INSERT INTO users(username, display_name, password_hash, role, created_at,
                       updated_at, must_change_password) VALUES(?, ?, ?, ?, ?, ?, 1)""",
                    ("admin", "Administrator", hash_password("admin123"), "Administrator", now, now),
                )
    finally:
        db.close()


def data_directory() -> Path:
    configured = os.environ.get("FPWS_DATA_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    return root / "FinishedProductWorkflowStudio"
