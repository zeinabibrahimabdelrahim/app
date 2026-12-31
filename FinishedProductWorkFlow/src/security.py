import secrets
import threading
from datetime import datetime, timedelta
from functools import wraps

from flask import g, jsonify, request

import db

SESSIONS = {}
_LOCK = threading.Lock()
SESSION_HOURS = 24


def create_session(user_id, epoch="", pw_stamp=""):
    token = secrets.token_urlsafe(32)
    with _LOCK:
        SESSIONS[token] = {"user_id": user_id, "created": datetime.now(), "epoch": epoch, "pw_stamp": pw_stamp}
    return token


def drop_session(token):
    with _LOCK:
        SESSIONS.pop(token, None)


def drop_user_sessions(user_id):
    with _LOCK:
        for t in [t for t, s in SESSIONS.items() if s["user_id"] == user_id]:
            SESSIONS.pop(t, None)


def drop_all_sessions():
    with _LOCK:
        SESSIONS.clear()


def _extract_token():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


def get_conn():
    if "conn" not in g:
        g.conn = db.new_conn(g.db_path)
    return g.conn


def has_perm(key):
    return key in g.perms


def auth_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        token = _extract_token()
        with _LOCK:
            sess = SESSIONS.get(token)
        if sess is None:
            return jsonify({"error": "Your session has expired. Please sign in again."}), 401
        if datetime.now() - sess["created"] > timedelta(hours=SESSION_HOURS):
            drop_session(token)
            return jsonify({"error": "Your session has expired. Please sign in again."}), 401
        conn = get_conn()
        epoch_row = conn.execute("SELECT value FROM settings WHERE key='session_epoch'").fetchone()
        if sess.get("epoch") != (epoch_row["value"] if epoch_row is not None else ""):
            drop_session(token)
            return jsonify({"error": "Your session has expired. Please sign in again."}), 401
        user = conn.execute("SELECT * FROM users WHERE id=? AND deleted=0", (sess["user_id"],)).fetchone()
        if user is None or not user["active"] or user["password_hash"] != sess.get("pw_stamp"):
            drop_session(token)
            return jsonify({"error": "This account is inactive or has been removed."}), 401
        g.user = user
        g.token = token
        g.perms = db.effective_perms(conn, user)
        return fn(*args, **kwargs)

    return wrapper


def perm_required(*keys):
    def deco(fn):
        @wraps(fn)
        @auth_required
        def wrapper(*args, **kwargs):
            for k in keys:
                if k not in g.perms:
                    return jsonify({"error": "You do not have permission for this action: " + k}), 403
            return fn(*args, **kwargs)

        return wrapper

    return deco


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def err(message, code=400):
    return jsonify({"error": message}), code


def ok(**payload):
    return jsonify(payload)
