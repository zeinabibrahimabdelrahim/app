import json
import os
import shutil
import sys
from datetime import datetime

DATA_DIR_NAME = "FinishedProductWF_Data"
POINTER_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "FinishedProductWF")
POINTER_FILE = os.path.join(POINTER_DIR, "location.json")


def is_frozen():
    return getattr(sys, "frozen", False)


def resource_dir():
    if is_frozen():
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def app_root_dir():
    if is_frozen():
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def _dir_is_empty(path):
    return (not os.path.isdir(path)) or len(os.listdir(path)) == 0


def _copy_tree(src, dst):
    os.makedirs(dst, exist_ok=True)
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if rel == ".":
            dirs[:] = [d for d in dirs if not d.startswith("ui_profile")]
        target_root = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target_root, exist_ok=True)
        for f in files:
            if rel == "." and (f.startswith("ui_profile") or f.startswith("runtime_") or f.endswith(".lock") or f.endswith(".port")):
                continue
            s = os.path.join(root, f)
            d = os.path.join(target_root, f)
            try:
                if not os.path.exists(d):
                    shutil.copy2(s, d)
            except Exception:
                pass


def resolve_data_dir():
    """Return (data_dir, moved_from). Frozen mode keeps data beside the exe and
    copies the previous data folder when the exe folder has been moved."""
    if not is_frozen():
        dev = os.path.join(app_root_dir(), "devdata")
        os.makedirs(dev, exist_ok=True)
        return dev, None

    new_dir = os.path.join(app_root_dir(), DATA_DIR_NAME)
    old_dir = None
    try:
        os.makedirs(POINTER_DIR, exist_ok=True)
        if os.path.exists(POINTER_FILE):
            with open(POINTER_FILE, "r", encoding="utf-8") as fh:
                old_dir = json.load(fh).get("data_dir")
    except Exception:
        old_dir = None

    moved_from = None
    if old_dir and _norm(old_dir) != _norm(new_dir):
        if os.path.isdir(old_dir) and _dir_is_empty(new_dir):
            _copy_tree(old_dir, new_dir)
            moved_from = old_dir

    os.makedirs(new_dir, exist_ok=True)
    for sub in ("uploads/coa", "uploads/chart", "uploads/charts", "uploads/branding", "uploads/avatars", "uploads/validation", "backups"):
        os.makedirs(os.path.join(new_dir, sub), exist_ok=True)
    try:
        with open(POINTER_FILE, "w", encoding="utf-8") as fh:
            json.dump({"data_dir": new_dir, "updated_at": datetime.now().isoformat(timespec="seconds")}, fh)
    except Exception:
        pass
    return new_dir, moved_from
