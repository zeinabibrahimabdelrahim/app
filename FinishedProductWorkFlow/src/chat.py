import hashlib
import sqlite3
import time

from flask import Blueprint, g, jsonify, request

import db
from db import audit_row, now_str, set_setting, tx
from security import auth_required, body, err, get_conn, has_perm

chat_bp = Blueprint("chat", __name__)


def _peer_key(peer):
    return peer if peer else "general"


def _can_use(peer):
    if not has_perm("chat.use"):
        return False
    if peer in ("", "general", None):
        return has_perm("chat.general")
    if str(peer).startswith("u:"):
        return has_perm("chat.private")
    return False


def _last_read(conn, user_id, peer_key):
    r = conn.execute("SELECT last_read_id FROM chat_reads WHERE user_id=? AND peer_key=?", (user_id, peer_key)).fetchone()
    return r["last_read_id"] if r else 0


def _mark_read(conn, user_id, peer_key, msg_id):
    conn.execute(
        "INSERT INTO chat_reads(user_id,peer_key,last_read_id) VALUES(?,?,?)"
        " ON CONFLICT(user_id,peer_key) DO UPDATE SET last_read_id=MAX(last_read_id, excluded.last_read_id)",
        (user_id, peer_key, msg_id),
    )


def _unread_map(conn, user_id):
    out = {}
    if not has_perm("chat.use"):
        return out
    if has_perm("chat.general"):
        lr = _last_read(conn, user_id, "general")
        c = conn.execute(
            "SELECT COUNT(*) AS c FROM messages WHERE recipient_id IS NULL AND sender_id<>? AND id>?", (user_id, lr)
        ).fetchone()["c"]
        out["general"] = c
    if has_perm("chat.private"):
        rows = conn.execute(
            "SELECT sender_id, COUNT(*) AS c FROM messages WHERE recipient_id=? AND id > COALESCE("
            "(SELECT last_read_id FROM chat_reads cr WHERE cr.user_id=? AND cr.peer_key='u:'||messages.sender_id),0)"
            " GROUP BY sender_id",
            (user_id, user_id),
        ).fetchall()
        for r in rows:
            out[f"u:{r['sender_id']}"] = r["c"]
    return out


@chat_bp.route("/api/chat/conversations", methods=["GET"])
@auth_required
def conversations():
    conn = get_conn()
    role = conn.execute("SELECT is_admin FROM roles WHERE id=?", (g.user["role_id"],)).fetchone()
    is_admin = bool(role and role["is_admin"])
    if not db.chat_enabled(conn):
        return jsonify({"conversations": [], "enabled": False, "can_toggle": is_admin})
    if not has_perm("chat.use"):
        return err("You do not have permission to use chat", 403)
    me = g.user["id"]
    unread = _unread_map(conn, me)
    result = []
    if has_perm("chat.general"):
        last = conn.execute(
            "SELECT id, sender_name, body, created_at FROM messages WHERE recipient_id IS NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        result.append(
            {
                "peer": "general",
                "name": "General",
                "kind": "general",
                "unread": unread.get("general", 0),
                "last_message": dict(last) if last else None,
            }
        )
    if has_perm("chat.private"):
        users = conn.execute(
            "SELECT id, username, full_name, avatar_color, avatar_photo FROM users"
            " WHERE deleted=0 AND id<>? ORDER BY full_name, username",
            (me,),
        ).fetchall()
        for u in users:
            peer = f"u:{u['id']}"
            last = conn.execute(
                "SELECT id, sender_name, body, created_at FROM messages WHERE (sender_id=? AND recipient_id=?)"
                " OR (sender_id=? AND recipient_id=?) ORDER BY id DESC LIMIT 1",
                (me, u["id"], u["id"], me),
            ).fetchone()
            result.append(
                {
                    "peer": peer,
                    "name": u["full_name"] or u["username"],
                    "username": u["username"],
                    "kind": "private",
                    "user_id": u["id"],
                    "avatar_color": u["avatar_color"],
                    "avatar_photo": u["avatar_photo"],
                    "unread": unread.get(peer, 0),
                    "last_message": dict(last) if last else None,
                }
            )
        result[1:] = sorted(
            result[1:],
            key=lambda c: (-(c["last_message"]["id"] if c["last_message"] else 0), c["name"].lower()),
        )
    return jsonify({"conversations": result, "enabled": True, "can_toggle": is_admin})


@chat_bp.route("/api/chat/messages", methods=["GET"])
@auth_required
def messages():
    peer = request.args.get("peer", "general")
    conn = get_conn()
    if not db.chat_enabled(conn):
        return err("Chat has been disabled by the administrator", 403)
    if not _can_use(peer):
        return err("You do not have permission to use this chat", 403)
    after_id = int(request.args.get("after_id") or 0)
    me = g.user["id"]
    if peer == "general":
        if after_id:
            rows = conn.execute(
                "SELECT id, sender_id, sender_name, body, created_at FROM messages"
                " WHERE recipient_id IS NULL AND id>? ORDER BY id ASC LIMIT 200",
                (after_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM (SELECT id, sender_id, sender_name, body, created_at FROM messages"
                " WHERE recipient_id IS NULL ORDER BY id DESC LIMIT 200) ORDER BY id ASC"
            ).fetchall()
        max_id = conn.execute("SELECT COALESCE(MAX(id),0) AS m FROM messages WHERE recipient_id IS NULL").fetchone()["m"]
        other_id = None
    else:
        other_id = int(peer.split(":", 1)[1])
        u = conn.execute("SELECT id FROM users WHERE id=?", (other_id,)).fetchone()
        if not u:
            return err("User not found", 404)
        if after_id:
            rows = conn.execute(
                "SELECT id, sender_id, sender_name, body, created_at FROM messages"
                " WHERE ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)) AND id>?"
                " ORDER BY id ASC LIMIT 200",
                (me, other_id, other_id, me, after_id),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM (SELECT id, sender_id, sender_name, body, created_at FROM messages"
                " WHERE (sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?)"
                " ORDER BY id DESC LIMIT 200) ORDER BY id ASC",
                (me, other_id, other_id, me),
            ).fetchall()
        max_id = conn.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM messages WHERE (sender_id=? AND recipient_id=?)"
            " OR (sender_id=? AND recipient_id=?)",
            (me, other_id, other_id, me),
        ).fetchone()["m"]
    with tx(conn):
        _mark_read(conn, me, peer if peer != "general" else "general", max_id)
    return jsonify({"messages": [dict(r) for r in rows], "me": me, "max_id": max_id})


@chat_bp.route("/api/chat/send", methods=["POST"])
@auth_required
def send():
    data = body()
    conn = get_conn()
    if not db.chat_enabled(conn):
        return err("Chat has been disabled by the administrator", 403)
    peer = data.get("peer") or "general"
    text = str(data.get("body") or "").strip()
    if not _can_use(peer):
        return err("You do not have permission to use this chat", 403)
    if not text:
        return err("Message is empty")
    if len(text) > 2000:
        return err("Message is too long")
    me = g.user["id"]
    recipient_id = None
    if peer != "general":
        recipient_id = int(peer.split(":", 1)[1])
        if recipient_id == me:
            return err("You cannot send a private message to yourself")
        u = conn.execute("SELECT id FROM users WHERE id=? AND deleted=0", (recipient_id,)).fetchone()
        if not u:
            return err("User not found")
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO messages(sender_id,sender_name,recipient_id,body,created_at) VALUES(?,?,?,?,?)",
            (me, g.user["username"], recipient_id, text, now_str()),
        )
        _mark_read(conn, me, peer if peer != "general" else "general", cur.lastrowid)
    return jsonify({"ok": True, "id": cur.lastrowid})


@chat_bp.route("/api/chat/messages/<int:mid>", methods=["DELETE"])
@auth_required
def delete_message(mid):
    conn = get_conn()
    if not db.chat_enabled(conn):
        return err("Chat has been disabled by the administrator", 403)
    with tx(conn):
        m = conn.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
        if not m:
            return err("Message not found", 404)
        if m["sender_id"] != g.user["id"] and not has_perm("chat.moderate"):
            return err("You do not have permission to delete messages", 403)
        conn.execute("DELETE FROM messages WHERE id=?", (mid,))
        audit_row(conn, g.user, "chat_delete", "chat", mid,
                  f"Deleted chat message from {m['sender_name']}: {m['body'][:120]}")
    return jsonify({"ok": True})


def poll_payload(conn, user, after_chat_id=0):
    me = user["id"]
    chat_max = conn.execute("SELECT COALESCE(MAX(id),0) AS m FROM messages").fetchone()["m"]
    tick = db.sync_tick(conn)
    if not db.chat_enabled(conn):
        return {
            "unread_by_conv": {},
            "unread_total": 0,
            "incoming": [],
            "chat_max_id": chat_max,
            "tick": tick,
            "chat_enabled": False,
        }
    unread = _unread_map(conn, me)
    incoming = []
    if after_chat_id >= 0:
        rows = conn.execute(
            "SELECT id, sender_id, sender_name, recipient_id, body, created_at FROM messages"
            " WHERE id>? AND sender_id<>? AND (recipient_id IS NULL OR recipient_id=?) ORDER BY id ASC LIMIT 20",
            (after_chat_id, me, me),
        ).fetchall()
        for r in rows:
            peer = "general" if r["recipient_id"] is None else f"u:{r['sender_id']}"
            if not _can_use(peer):
                continue
            incoming.append(
                {
                    "id": r["id"],
                    "peer": peer,
                    "sender_id": r["sender_id"],
                    "sender_name": r["sender_name"],
                    "body": r["body"],
                    "created_at": r["created_at"],
                }
            )
    return {
        "unread_by_conv": unread,
        "unread_total": sum(unread.values()),
        "incoming": incoming,
        "chat_max_id": chat_max,
        "tick": tick,
        "chat_enabled": True,
    }


def _perm_sig(conn, user, perms):
    """Short fingerprint of the signed-in user's identity and effective permissions."""
    role = conn.execute("SELECT name, is_admin FROM roles WHERE id=?", (user["role_id"],)).fetchone()
    parts = [
        user["username"],
        user["full_name"] or "",
        user["avatar_color"] or "",
        user["avatar_photo"] or "",
        role["name"] if role else "",
        "1" if (role and role["is_admin"]) else "0",
        ",".join(sorted(perms)),
    ]
    return hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


@chat_bp.route("/api/poll", methods=["GET"])
@auth_required
def poll():
    try:
        after_chat_id = int(request.args.get("after_chat_id") or -1)
    except Exception:
        after_chat_id = -1
    conn = get_conn()
    payload = None
    for attempt in range(3):
        try:
            payload = poll_payload(conn, g.user, after_chat_id)
            break
        except sqlite3.OperationalError as ex:
            if not db.is_transient_error(ex) or attempt == 2:
                raise
            time.sleep(0.08 * (attempt + 1))
    payload["server_time"] = now_str()
    payload["perm_sig"] = _perm_sig(conn, g.user, g.perms)
    return jsonify(payload)


@chat_bp.route("/api/chat/setting", methods=["PUT"])
@auth_required
def chat_setting():
    conn = get_conn()
    role = conn.execute("SELECT is_admin FROM roles WHERE id=?", (g.user["role_id"],)).fetchone()
    if not role or not role["is_admin"]:
        return err("Only an administrator can enable or disable chat", 403)
    data = body()
    raw = data.get("enabled")
    enabled = raw is True or (isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw == 1) or str(raw).strip().lower() in ("1", "true", "yes", "on")
    with tx(conn):
        was = db.chat_enabled(conn)
        if enabled:
            set_setting(conn, "chat_enabled", "1")
            if not was:
                audit_row(conn, g.user, "chat_toggle", "settings", 0, "Chat enabled by administrator")
        else:
            if was:
                audit_row(conn, g.user, "chat_toggle", "settings", 0, "Chat disabled by administrator")
            set_setting(conn, "chat_enabled", "0")
    if enabled:
        msg = "Chat enabled: users allowed by their role or personal permissions can use the chat again." if not was else "Chat is already enabled."
    else:
        msg = "Chat disabled: chat is now turned off for everyone." if was else "Chat is already disabled."
    return jsonify({"ok": True, "enabled": enabled, "message": msg})
