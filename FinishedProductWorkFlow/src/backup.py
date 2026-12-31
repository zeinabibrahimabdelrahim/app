import calendar
import os
import secrets
import shutil
import sqlite3
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timedelta

import db
from db import audit_row, get_setting, new_conn, now_str, set_setting, tx

PREFIX = "fpwf_backup_"
PERIOD_UNITS = ("hours", "days", "weeks", "months", "years")


def _fmt_num(v):
    try:
        f = float(v)
    except Exception:
        return str(v)
    return str(int(f)) if f == int(f) else ("%.4f" % f).rstrip("0").rstrip(".")


def get_period(conn):
    """Return (unit, value) of the automatic backup period; value <= 0 means off."""
    unit = (get_setting(conn, "backup_period_unit", "") or "").strip().lower()
    try:
        value = float(get_setting(conn, "backup_period_value", "24") or 0)
    except Exception:
        value = 24.0
    if unit not in PERIOD_UNITS:
        unit = "hours"
        try:
            value = float(get_setting(conn, "backup_interval_hours", "24") or 0)
        except Exception:
            value = 24.0
    if value != value or value < 0:
        value = 0.0
    return unit, value


def period_text(unit, value):
    if value <= 0:
        return "Off (automatic backup disabled)"
    unit = unit if unit in PERIOD_UNITS else "hours"
    word = unit[:-1] if value == 1 else unit
    return "Every %s %s" % (_fmt_num(value), word)


def period_hours(unit, value):
    mult = {"hours": 1.0, "days": 24.0, "weeks": 168.0, "months": 730.0, "years": 8760.0}
    return float(value) * mult.get(unit, 1.0)


def _add_months(dt, months):
    m = dt.month - 1 + months
    y = dt.year + m // 12
    m = m % 12 + 1
    day = min(dt.day, calendar.monthrange(y, m)[1])
    return dt.replace(year=y, month=m, day=day)


def next_backup_time(unit, value, last_str):
    """Datetime of the next automatic backup, or None when automatic backup is off."""
    if value <= 0:
        return None
    last = None
    if last_str:
        try:
            last = datetime.strptime(str(last_str)[:19], "%Y-%m-%d %H:%M:%S")
        except Exception:
            last = None
    if last is None:
        return datetime.now()
    unit = unit if unit in PERIOD_UNITS else "hours"
    if unit == "months":
        return _add_months(last, int(round(value)))
    if unit == "years":
        return _add_months(last, int(round(value)) * 12)
    seconds = {"hours": 3600.0, "days": 86400.0, "weeks": 604800.0}[unit]
    return last + timedelta(seconds=seconds * float(value))


def backups_dir(data_dir):
    d = os.path.join(data_dir, "backups")
    os.makedirs(d, exist_ok=True)
    return d


def list_backups(data_dir):
    out = []
    bdir = backups_dir(data_dir)
    for f in sorted(os.listdir(bdir), reverse=True):
        if f.startswith(PREFIX) and f.endswith(".zip"):
            p = os.path.join(bdir, f)
            try:
                st = os.stat(p)
            except OSError:
                continue
            if st.st_size == 0:
                continue  # archive name reserved by a backup that is still running
            out.append({
                "name": f,
                "size": st.st_size,
                "created_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    return out


def _prune(data_dir, keep, keep_name=None):
    bdir = backups_dir(data_dir)
    files = []
    for f in os.listdir(bdir):
        if not (f.startswith(PREFIX) and f.endswith(".zip")):
            continue
        if f == keep_name:
            continue
        try:
            if os.path.getsize(os.path.join(bdir, f)) == 0:
                continue  # never delete the archive slot of a backup still in progress
        except OSError:
            continue
        files.append(f)
    files.sort(reverse=True)
    others_limit = max(1, keep) - (1 if keep_name else 0)
    for f in files[others_limit:]:
        try:
            os.remove(os.path.join(bdir, f))
        except Exception:
            pass


def _reserve_backup_name(bdir, stamp):
    """Atomically claim an unused archive name so concurrent windows never collide."""
    for n in range(1, 1000):
        name = f"{PREFIX}{stamp}.zip" if n == 1 else f"{PREFIX}{stamp}_{n}.zip"
        final = os.path.join(bdir, name)
        try:
            fd = os.open(final, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return name, final
        except FileExistsError:
            continue
    raise RuntimeError("Could not allocate a unique backup archive name")


def create_backup(db_path, data_dir, user=None, reason="manual", update_setting=True):
    bdir = backups_dir(data_dir)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    name, final = _reserve_backup_name(bdir, stamp)
    tmp_db = os.path.join(data_dir, f"_tmp_backup_{os.getpid()}_{threading.get_ident()}.db")
    tmp_zip = os.path.join(bdir, f".{name}.{os.getpid()}.{threading.get_ident()}.{secrets.token_hex(4)}.tmp")
    done = False
    size = 0
    try:
        src = sqlite3.connect(db_path, timeout=30)
        dst = sqlite3.connect(tmp_db)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        uploads = os.path.join(data_dir, "uploads")
        need = os.path.getsize(tmp_db)
        entries = []
        if os.path.isdir(uploads):
            for root, _dirs, files in os.walk(uploads):
                for f in files:
                    p = os.path.join(root, f)
                    try:
                        sz = os.path.getsize(p)
                    except Exception:
                        sz = 0
                    need += sz
                    entries.append((p, os.path.relpath(p, data_dir).replace("\\", "/"), sz))
        free = shutil.disk_usage(data_dir).free
        if need + 50 * 1024 * 1024 > free:
            raise RuntimeError(
                "Not enough free disk space for the backup (about %d MB needed, %d MB free)."
                % (need // (1024 * 1024), free // (1024 * 1024))
            )
        stored_exts = (".pdf", ".xlsx", ".xlsm", ".xls", ".zip", ".png", ".jpg", ".jpeg", ".webp", ".gif")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp_db, "fpwf.db")
            for p, arc, _sz in entries:
                ctype = zipfile.ZIP_STORED if os.path.splitext(p)[1].lower() in stored_exts else zipfile.ZIP_DEFLATED
                z.write(p, arc, compress_type=ctype)
        size = os.path.getsize(tmp_zip)
        for attempt in range(25):
            try:
                os.replace(tmp_zip, final)
                break
            except OSError as ex:
                # Windows can briefly refuse the rename while a freshly created
                # archive is being scanned; retry instead of failing the backup.
                if attempt == 24 or getattr(ex, "winerror", None) not in (2, 5, 32, 33):
                    raise
                time.sleep(0.04)
        done = True
    finally:
        for p in (tmp_db, tmp_zip):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass
        if not done:
            try:
                if os.path.exists(final) and os.path.getsize(final) == 0:
                    os.remove(final)
            except Exception:
                pass

    conn = new_conn(db_path)
    try:
        with tx(conn):
            keep = int(float(get_setting(conn, "backup_keep", "10") or 10))
            _prune(data_dir, keep, keep_name=name)
            if update_setting:
                set_setting(conn, "last_backup_at", now_str())
            set_setting(conn, "backup_last_error", "")
            audit_row(conn, user, "backup", "system", 0,
                      f"Backup archive created ({reason}): {name} ({size} bytes)")
    finally:
        conn.close()
    return name, size


def restore_backup(zip_path, db_path, data_dir, user):
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        if "fpwf.db" not in names:
            raise ValueError("This archive is not a valid application backup (fpwf.db is missing)")
        tmp = tempfile.mkdtemp(prefix="fpwf_restore_")
        try:
            z.extractall(tmp)
            test = sqlite3.connect(os.path.join(tmp, "fpwf.db"))
            try:
                test.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            finally:
                test.close()
            # keep a safety copy of the current data before overwriting it
            try:
                create_backup(db_path, data_dir, user, "pre-restore-safety", update_setting=False)
            except Exception:
                pass
            # copy page-by-page through SQLite so other open windows never see a half-written file
            src_db = sqlite3.connect(os.path.join(tmp, "fpwf.db"))
            dst_db = sqlite3.connect(db_path, timeout=30)
            try:
                src_db.backup(dst_db)
            finally:
                dst_db.close()
                src_db.close()
            src_uploads = os.path.join(tmp, "uploads")
            dst_uploads = os.path.join(data_dir, "uploads")
            if os.path.isdir(src_uploads):
                old = dst_uploads + "_old_" + datetime.now().strftime("%Y%m%d%H%M%S")
                if os.path.isdir(dst_uploads):
                    os.replace(dst_uploads, old)
                shutil.move(src_uploads, dst_uploads)
                shutil.rmtree(old, ignore_errors=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    conn = new_conn(db_path)
    try:
        with tx(conn):
            audit_row(conn, user, "restore_backup", "system", 0,
                      f"Data restored from backup archive: {os.path.basename(zip_path)}")
    finally:
        conn.close()


def maybe_auto_backup(db_path, data_dir):
    conn = new_conn(db_path)
    try:
        unit, value = get_period(conn)
        last = get_setting(conn, "last_backup_at", "") or ""
        nxt = next_backup_time(unit, value, last)
        if nxt is None or datetime.now() < nxt:
            return
        with tx(conn):
            fresh = get_setting(conn, "last_backup_at", "") or ""
            if fresh != last:
                return  # another window already started this backup
            set_setting(conn, "last_backup_at", now_str())
    finally:
        conn.close()
    try:
        create_backup(db_path, data_dir, None, "automatic", update_setting=True)
    except Exception as ex:
        c = new_conn(db_path)
        try:
            with tx(c):
                set_setting(c, "backup_last_error", str(ex))
        finally:
            c.close()


def backup_loop(db_path, data_dir, stop_event):
    while not stop_event.wait(30):
        try:
            maybe_auto_backup(db_path, data_dir)
        except Exception:
            pass
