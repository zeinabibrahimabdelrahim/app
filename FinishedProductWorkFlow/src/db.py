import contextlib
import datetime
import hashlib
import hmac
import json
import os
import secrets
import shutil
import sqlite3
import threading
import time

import paths
import perms as perms_mod

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS roles(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT UNIQUE NOT NULL,
  description TEXT DEFAULT '',
  builtin INTEGER DEFAULT 0,
  is_admin INTEGER DEFAULT 0,
  permissions TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL COLLATE NOCASE,
  full_name TEXT DEFAULT '',
  password_hash TEXT NOT NULL,
  role_id INTEGER,
  active INTEGER DEFAULT 1,
  deleted INTEGER DEFAULT 0,
  extra_permissions TEXT DEFAULT '[]',
  denied_permissions TEXT DEFAULT '[]',
  avatar_color TEXT DEFAULT '#2563eb',
  avatar_photo TEXT DEFAULT '',
  created_at TEXT,
  last_login TEXT
);
CREATE TABLE IF NOT EXISTS stages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 1, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sample_types(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL, active INTEGER DEFAULT 1, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS subtypes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, type_id INTEGER NOT NULL, name TEXT NOT NULL,
  active INTEGER DEFAULT 1, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS statuses(
  key TEXT PRIMARY KEY, name TEXT NOT NULL, color TEXT DEFAULT '#64748b',
  sort INTEGER DEFAULT 0, is_initial INTEGER DEFAULT 0, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS transitions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  from_status TEXT NOT NULL, to_status TEXT NOT NULL, label TEXT NOT NULL, permission TEXT NOT NULL,
  requires_comment INTEGER DEFAULT 0, requires_assignee INTEGER DEFAULT 0, requires_coa INTEGER DEFAULT 0,
  records_reviewer INTEGER DEFAULT 0, records_approver INTEGER DEFAULT 0,
  sort INTEGER DEFAULT 0, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS custom_columns(
  id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE NOT NULL, label TEXT NOT NULL,
  field_type TEXT DEFAULT 'text', options TEXT DEFAULT '[]', show_in_table INTEGER DEFAULT 1, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS permissions(key TEXT PRIMARY KEY, label TEXT NOT NULL, grp TEXT DEFAULT 'General', sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS samples(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  product_name TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  received_date TEXT NOT NULL,
  received_time TEXT DEFAULT '',
  stage TEXT NOT NULL,
  sample_type TEXT NOT NULL,
  subtype TEXT DEFAULT '',
  status_key TEXT NOT NULL,
  assignee_id INTEGER, assigned_by INTEGER, assigned_at TEXT,
  reviewed_by INTEGER, reviewed_at TEXT,
  approved_by INTEGER, approved_at TEXT,
  comment TEXT DEFAULT '',
  custom TEXT DEFAULT '{}',
  created_by INTEGER, created_at TEXT, updated_by INTEGER, updated_at TEXT,
  deleted INTEGER DEFAULT 0, deleted_by INTEGER, deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_samples_status ON samples(status_key);
CREATE INDEX IF NOT EXISTS idx_samples_batch ON samples(batch_no);
CREATE INDEX IF NOT EXISTS idx_samples_product ON samples(product_name);
CREATE INDEX IF NOT EXISTS idx_samples_product_batch ON samples(product_name, batch_no);
CREATE INDEX IF NOT EXISTS idx_samples_status_deleted ON samples(status_key, deleted);
CREATE INDEX IF NOT EXISTS idx_samples_date ON samples(received_date);
CREATE INDEX IF NOT EXISTS idx_samples_assignee ON samples(assignee_id);
CREATE INDEX IF NOT EXISTS idx_samples_creator ON samples(created_by);
DROP INDEX IF EXISTS idx_samples_deleted_status;
DROP INDEX IF EXISTS idx_samples_deleted_date;
CREATE TABLE IF NOT EXISTS sample_comments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sample_id INTEGER NOT NULL, user_id INTEGER, username TEXT, text TEXT NOT NULL, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_comments_sample ON sample_comments(sample_id);
CREATE TABLE IF NOT EXISTS sample_files(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sample_id INTEGER NOT NULL, kind TEXT NOT NULL, original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
  size INTEGER DEFAULT 0, version INTEGER DEFAULT 1, active INTEGER DEFAULT 1, deleted INTEGER DEFAULT 0,
  uploaded_by INTEGER, uploaded_by_name TEXT, uploaded_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_files_sample ON sample_files(sample_id);
CREATE TABLE IF NOT EXISTS validation_products(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  created_by INTEGER, created_by_name TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS validation_files(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  product_id INTEGER NOT NULL,
  original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
  size INTEGER DEFAULT 0,
  uploaded_by INTEGER, uploaded_by_name TEXT, uploaded_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_vfiles_product ON validation_files(product_id);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL, user_id INTEGER, username TEXT,
  action TEXT NOT NULL, entity_type TEXT NOT NULL, entity_id INTEGER,
  summary TEXT DEFAULT '', field TEXT DEFAULT '', old_value TEXT DEFAULT '', new_value TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_entity ON audit_log(entity_type, entity_id);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sender_id INTEGER NOT NULL, sender_name TEXT,
  recipient_id INTEGER, body TEXT NOT NULL, created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_recipient ON messages(recipient_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender_id, recipient_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_unread ON messages(recipient_id, sender_id, id);
CREATE TABLE IF NOT EXISTS chat_reads(
  user_id INTEGER NOT NULL, peer_key TEXT NOT NULL, last_read_id INTEGER DEFAULT 0,
  PRIMARY KEY(user_id, peer_key)
);
CREATE TABLE IF NOT EXISTS report_templates(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, config TEXT NOT NULL,
  builtin INTEGER DEFAULT 0, created_by TEXT, updated_at TEXT
);
"""

DEFAULT_SETTINGS = {
    "app_name": "Finished Product Samples Work Flow",
    "logo_file": "",
    "background_file": "",
    "backup_interval_hours": "24",
    "backup_period_unit": "hours",
    "backup_period_value": "24",
    "backup_keep": "10",
    "last_backup_at": "",
    "schema_version": "1",
    "audit_enabled": "1",
    "chat_enabled": "1",
}


def now_str():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return datetime.datetime.now().strftime("%Y-%m-%d")


def _setup_conn(db_path, *, check_same_thread=True):
    conn = sqlite3.connect(
        db_path, timeout=20, isolation_level=None, check_same_thread=check_same_thread
    )
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA cache_size=-16000")
        conn.execute("PRAGMA temp_store=MEMORY")
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


def new_conn(db_path, *, check_same_thread=True):
    # Opening a connection touches the database and its WAL files. With several windows
    # running, an antivirus scan or a file-system hiccup can make that briefly fail with
    # "disk I/O error" or a sharing error; retry for a few seconds instead of failing.
    attempts = 12
    healed = False
    for attempt in range(attempts):
        try:
            return _setup_conn(db_path, check_same_thread=check_same_thread)
        except sqlite3.DatabaseError as ex:
            if is_transient_error(ex):
                if attempt == attempts - 1:
                    raise
                time.sleep(min(0.05 * (attempt + 1), 0.4))
            elif is_corruption_error(ex) and not healed:
                healed = True
                heal_wal_index(db_path)
                time.sleep(0.05)
            else:
                raise


_BUSY_MARKERS = ("locked", "busy")
_TRANSIENT_MARKERS = ("locked", "busy", "disk i/o error", "disk i/o", "unable to open database file")
_CORRUPT_MARKERS = ("malformed", "not a database", "corrupt")
SCHEMA_REV = 1


def is_busy_error(ex):
    if isinstance(ex, sqlite3.OperationalError):
        msg = str(ex).lower()
        return any(m in msg for m in _BUSY_MARKERS)
    return False


def is_transient_error(ex):
    if isinstance(ex, sqlite3.OperationalError):
        msg = str(ex).lower()
        return any(m in msg for m in _TRANSIENT_MARKERS)
    return False


def is_corruption_error(ex):
    if isinstance(ex, sqlite3.DatabaseError) and not isinstance(ex, sqlite3.OperationalError):
        msg = str(ex).lower()
        return any(m in msg for m in _CORRUPT_MARKERS)
    return False


_HEAL_LOCK = threading.Lock()
_LAST_HEAL = {}


def heal_wal_index(db_path, min_interval=2.0):
    """Rebuild the shared WAL index (-shm) from the WAL file.

    Every window of a multi-window session keeps its own connections to the one database
    file, so SQLite keeps the WAL index it shares between processes in the -shm file. If
    that shared index ever gets out of step with the -wal file on disk, readers pick up
    frame images that do not match the pages they replace, and SQLite answers "database
    disk image is malformed" to every query until the index is rebuilt. The WAL file and
    the database itself are fine. Clearing the index header (exactly what a freshly
    created -shm contains) makes the next connection rebuild the index by validating the
    -wal file frame by frame: every valid committed transaction is kept and only frames
    that fail their checksum are dropped.
    """
    key = os.path.normcase(os.path.abspath(db_path))
    now = time.time()
    with _HEAL_LOCK:
        if now - _LAST_HEAL.get(key, 0.0) < min_interval:
            return False
        _LAST_HEAL[key] = now
    try:
        with open(db_path + "-shm", "r+b") as fh:
            fh.seek(0)
            fh.write(b"\x00" * 96)
            fh.flush()
        return True
    except OSError:
        return False


_KEEPERS = {}


def _wal_keeper_loop(db_path, conn, stop_event, interval=8.0, max_wal=32 * 1024 * 1024):
    wal = db_path + "-wal"
    while not stop_event.wait(interval):
        try:
            size = os.path.getsize(wal) if os.path.exists(wal) else 0
        except OSError:
            size = 0
        if size <= max_wal:
            continue
        # A held read snapshot keeps the WAL files alive but also stops SQLite from
        # recycling them; only when the WAL has grown large is the snapshot restarted.
        try:
            conn.execute("COMMIT")
            conn.execute("BEGIN")
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            try:
                conn.execute("BEGIN")
                conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            except Exception:
                pass


def start_wal_keeper(db_path):
    """Hold an open read snapshot for the life of a service process.

    SQLite deletes the -wal/-shm files when the last connection closes and recreates
    them on the next open. With several windows polling at once that cycle ran many
    times per second and, on Windows (virus scanners watching changed files), could
    make a new connection fail with "disk I/O error". In WAL mode a read snapshot
    blocks neither readers nor writers and keeps the files in place.
    """
    key = os.path.normcase(os.path.abspath(db_path))
    entry = _KEEPERS.get(key)
    if entry is not None:
        return entry
    # This connection is created on the service thread and then used only by the
    # WAL keeper thread. SQLite's default thread check would reject that handoff.
    conn = new_conn(db_path, check_same_thread=False)
    try:
        conn.execute("BEGIN")
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError:
        try:
            conn.close()
        except Exception:
            pass
        raise
    stop = threading.Event()
    threading.Thread(target=_wal_keeper_loop, args=(db_path, conn, stop), daemon=True).start()
    entry = (conn, stop)
    _KEEPERS[key] = entry
    return entry


@contextlib.contextmanager
def tx(conn):
    # BEGIN IMMEDIATE can still fail with "database is locked" under heavy
    # multi-window contention; retry a few times before giving up.
    attempts = 4
    for attempt in range(attempts):
        try:
            conn.execute("BEGIN IMMEDIATE")
            break
        except sqlite3.OperationalError as ex:
            if not is_transient_error(ex) or attempt == attempts - 1:
                raise
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            time.sleep(0.1 * (attempt + 1))
    try:
        yield
        conn.execute("COMMIT")
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 120000)
    return f"pbkdf2$120000${salt}${dk.hex()}"


def verify_password(password, stored):
    try:
        _, iters, salt, digest = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iters))
        return hmac.compare_digest(dk.hex(), digest)
    except Exception:
        return False


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return DEFAULT_SETTINGS.get(key, default)
    return row["value"]


def set_setting(conn, key, value):
    if str(key).strip().lower() == "copyright":
        raise ValueError("The copyright notice is fixed in the protected program and cannot be changed")
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def audit_enabled(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='audit_enabled'").fetchone()
    return row is None or str(row["value"]) != "0"


def chat_enabled(conn):
    row = conn.execute("SELECT value FROM settings WHERE key='chat_enabled'").fetchone()
    return row is None or str(row["value"]) != "0"


def bump_sync_rev(conn):
    conn.execute(
        "INSERT INTO settings(key,value) VALUES('sync_rev','1')"
        " ON CONFLICT(key) DO UPDATE SET value=CAST(COALESCE(value,'0') AS INTEGER)+1"
    )


def sync_tick(conn):
    """Cross-window change marker: audit log position plus changes made while audit recording is off."""
    a = conn.execute("SELECT COALESCE(MAX(id),0) AS m FROM audit_log").fetchone()["m"]
    r = conn.execute("SELECT value FROM settings WHERE key='sync_rev'").fetchone()
    return "%s:%s" % (a, r["value"] if r is not None else "0")


def audit_row(conn, user, action, entity_type, entity_id, summary="", field="", old_value="", new_value=""):
    if not audit_enabled(conn):
        # Nothing is added to the audit log while recording is off, but every other
        # window must still see the change in real time, so bump the sync marker.
        bump_sync_rev(conn)
        return
    conn.execute(
        "INSERT INTO audit_log(ts,user_id,username,action,entity_type,entity_id,summary,field,old_value,new_value)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            now_str(),
            user["id"] if user else None,
            user["username"] if user else "system",
            action, entity_type, entity_id, summary or "", field or "",
            "" if old_value is None else str(old_value)[:2000],
            "" if new_value is None else str(new_value)[:2000],
        ),
    )


def all_permission_keys(conn):
    return [r["key"] for r in conn.execute("SELECT key FROM permissions")]


def effective_perms(conn, user_row):
    role = conn.execute("SELECT * FROM roles WHERE id=?", (user_row["role_id"],)).fetchone()
    if role is not None and role["is_admin"]:
        return set(all_permission_keys(conn))
    base = set(json.loads(role["permissions"] or "[]")) if role is not None else set()
    extra = set(json.loads(user_row["extra_permissions"] or "[]"))
    denied = set(json.loads(user_row["denied_permissions"] or "[]"))
    return (base | extra) - denied


def register_status_permission(conn, key, name):
    pkey = f"status.to.{key}"
    conn.execute(
        "INSERT OR IGNORE INTO permissions(key,label,grp,sort) VALUES(?,?,?,?)",
        (pkey, f"Set status: {name}", "Workflow Actions", 45),
    )
    return pkey


def init_db(db_path, data_dir):
    os.makedirs(data_dir, exist_ok=True)
    for sub in ("uploads/coa", "uploads/chart", "uploads/charts", "uploads/branding", "uploads/avatars", "uploads/validation", "backups"):
        os.makedirs(os.path.join(data_dir, sub), exist_ok=True)
    logo_dst = os.path.join(data_dir, "uploads", "branding", "logo.png")
    if not os.path.exists(logo_dst):
        logo_src = os.path.join(paths.resource_dir(), "static", "logo.png")
        if os.path.exists(logo_src):
            try:
                shutil.copyfile(logo_src, logo_dst)
            except Exception:
                pass
    last = None
    healed = False
    for attempt in range(7):
        try:
            _init_db_conn(db_path)
            return
        except sqlite3.DatabaseError as ex:
            last = ex
            if is_transient_error(ex):
                if attempt == 6:
                    raise
                time.sleep(0.2 * (attempt + 1))
            elif is_corruption_error(ex) and not healed:
                healed = True
                heal_wal_index(db_path)
                time.sleep(0.2)
            else:
                raise
    if last is not None:
        raise last


def _schema_rev(conn):
    try:
        row = conn.execute("SELECT value FROM settings WHERE key='schema_rev'").fetchone()
        return row["value"] if row is not None else ""
    except sqlite3.OperationalError:
        return ""


def _needs_init(conn):
    if _schema_rev(conn) != str(SCHEMA_REV):
        return True
    if conn.execute("SELECT 1 FROM settings WHERE key='copyright'").fetchone():
        return True
    if not conn.execute("SELECT value FROM settings WHERE key='seeded'").fetchone():
        return True
    if not get_setting(conn, "session_epoch"):
        return True
    return False


def _init_db_conn(db_path):
    conn = new_conn(db_path)
    try:
        # Only touch the database (write lock, DDL, PRAGMA optimize) when it is
        # new, outdated or incomplete. Opening extra windows used to start a
        # write transaction on every launch and could stall logins in other
        # windows while several windows were opened together.
        conn.execute("PRAGMA busy_timeout=5000")
        current_rev = _schema_rev(conn)
        mode = (conn.execute("PRAGMA journal_mode").fetchone() or [""])[0]
        if str(mode).lower() != "wal":
            try:
                conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError as ex:
                # Filesystems without WAL support (e.g. some network shares)
                # keep their current journal mode instead of failing startup.
                if is_busy_error(ex):
                    raise
        if current_rev != str(SCHEMA_REV):
            conn.executescript(SCHEMA)
        changed = False
        if _needs_init(conn):
            with tx(conn):
                if conn.execute("SELECT 1 FROM settings WHERE key='copyright'").fetchone():
                    conn.execute("DELETE FROM settings WHERE key='copyright'")
                if not conn.execute("SELECT value FROM settings WHERE key='seeded'").fetchone():
                    _seed(conn)
                if _schema_rev(conn) != str(SCHEMA_REV):
                    _migrate(conn)
                    set_setting(conn, "schema_rev", str(SCHEMA_REV))
                if not get_setting(conn, "session_epoch"):
                    set_setting(conn, "session_epoch", secrets.token_hex(8))
                changed = True
        if changed or current_rev != str(SCHEMA_REV):
            try:
                conn.execute("PRAGMA analysis_limit=400")
                conn.execute("PRAGMA optimize")
            except Exception:
                pass
    finally:
        conn.close()


def _migrate(conn):
    conn.execute("DELETE FROM settings WHERE key='copyright'")
    if not conn.execute("SELECT 1 FROM settings WHERE key='audit_enabled'").fetchone():
        set_setting(conn, "audit_enabled", "1")
    if not conn.execute("SELECT 1 FROM settings WHERE key='chat_enabled'").fetchone():
        set_setting(conn, "chat_enabled", "1")
    if not get_setting(conn, "migration_chat_use_perm_v1"):
        for row in conn.execute("SELECT id, permissions FROM roles WHERE is_admin=0").fetchall():
            cur = json.loads(row["permissions"] or "[]")
            if ("chat.general" in cur or "chat.private" in cur) and "chat.use" not in cur:
                cur.append("chat.use")
                conn.execute("UPDATE roles SET permissions=? WHERE id=?", (json.dumps(cur), row["id"]))
        set_setting(conn, "migration_chat_use_perm_v1", "1")
    if not conn.execute("SELECT 1 FROM settings WHERE key='backup_period_unit'").fetchone():
        old = conn.execute("SELECT value FROM settings WHERE key='backup_interval_hours'").fetchone()
        raw = (old["value"] if old is not None else "") or "24"
        set_setting(conn, "backup_period_unit", "hours")
        set_setting(conn, "backup_period_value", raw)
    for key, label, grp, sort in perms_mod.PERMISSIONS:
        conn.execute(
            "INSERT OR IGNORE INTO permissions(key,label,grp,sort) VALUES(?,?,?,?)", (key, label, grp, sort)
        )
    if not get_setting(conn, "migration_validation_perms_v1"):
        for rname in ("Finished Product Supervisor", "Section Head"):
            row = conn.execute(
                "SELECT id, permissions FROM roles WHERE name=? AND builtin=1 AND is_admin=0", (rname,)
            ).fetchone()
            if row is None:
                continue
            cur = json.loads(row["permissions"] or "[]")
            changed = False
            for p in perms_mod.VALIDATION_PERMS:
                if p not in cur:
                    cur.append(p)
                    changed = True
            if changed:
                conn.execute("UPDATE roles SET permissions=? WHERE id=?", (json.dumps(cur), row["id"]))
        set_setting(conn, "migration_validation_perms_v1", "1")


def _seed(conn):
    for k, v in DEFAULT_SETTINGS.items():
        set_setting(conn, k, v)
    for key, label, grp, sort in perms_mod.PERMISSIONS:
        conn.execute(
            "INSERT OR IGNORE INTO permissions(key,label,grp,sort) VALUES(?,?,?,?)", (key, label, grp, sort)
        )
    role_ids = {}
    for r in perms_mod.BUILTIN_ROLES:
        cur = conn.execute(
            "INSERT INTO roles(name,description,builtin,is_admin,permissions) VALUES(?,?,?,?,?)",
            (r["name"], r["description"], 1, r["is_admin"], json.dumps(r["permissions"])),
        )
        role_ids[r["name"]] = cur.lastrowid
    admin_hash = hash_password("admin123")
    conn.execute(
        "INSERT INTO users(username,full_name,password_hash,role_id,active,created_at,avatar_color)"
        " VALUES(?,?,?,?,1,?,?)",
        ("admin", "System Administrator", admin_hash, role_ids["Administrator"], now_str(), "#2563eb"),
    )
    for i, name in enumerate(perms_mod.STAGES, 1):
        conn.execute("INSERT INTO stages(name,sort) VALUES(?,?)", (name, i))
    for i, (tname, subs) in enumerate(perms_mod.SAMPLE_TYPES, 1):
        cur = conn.execute("INSERT INTO sample_types(name,sort) VALUES(?,?)", (tname, i))
        for j, s in enumerate(subs, 1):
            conn.execute("INSERT INTO subtypes(type_id,name,sort) VALUES(?,?,?)", (cur.lastrowid, s, j))
    for key, name, color, sort, is_initial in perms_mod.STATUSES:
        conn.execute(
            "INSERT INTO statuses(key,name,color,sort,is_initial,active) VALUES(?,?,?,?,?,1)",
            (key, name, color, sort, is_initial),
        )
    for row in perms_mod.TRANSITIONS:
        conn.execute(
            "INSERT INTO transitions(from_status,to_status,label,permission,requires_comment,requires_assignee,"
            "requires_coa,records_reviewer,records_approver,sort,active) VALUES(?,?,?,?,?,?,?,?,?,?,1)",
            row,
        )
    conn.execute(
        "INSERT INTO report_templates(name,config,builtin,created_by,updated_at) VALUES(?,?,1,?,?)",
        ("Default Sample Flow Report", json.dumps(perms_mod.DEFAULT_REPORT_CONFIG), "system", now_str()),
    )
    set_setting(conn, "seeded", "1")
    audit_row(conn, None, "init", "system", 0, "Application initialized with default roles, statuses and workflow")
