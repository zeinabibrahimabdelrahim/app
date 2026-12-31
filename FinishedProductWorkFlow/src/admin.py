import json
import os
import re
import shutil
import uuid

from flask import Blueprint, g, jsonify, request, send_file

import backup as backup_mod
import db
from db import audit_row, get_setting, now_str, set_setting, tx
from security import auth_required, body, drop_all_sessions, drop_user_sessions, err, get_conn, has_perm, perm_required

admin_bp = Blueprint("admin", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{2,32}$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _slugify(text, fallback="item"):
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s or fallback


def _user_out(conn, u):
    role = conn.execute("SELECT * FROM roles WHERE id=?", (u["role_id"],)).fetchone()
    effective = db.effective_perms(conn, u)
    return {
        "id": u["id"], "username": u["username"], "full_name": u["full_name"], "role_id": u["role_id"],
        "role_name": role["name"] if role else "", "role_is_admin": bool(role["is_admin"]) if role else False,
        "active": u["active"], "deleted": u["deleted"], "avatar_color": u["avatar_color"],
        "avatar_photo": u["avatar_photo"], "created_at": u["created_at"], "last_login": u["last_login"],
        "extra_permissions": json.loads(u["extra_permissions"] or "[]"),
        "denied_permissions": json.loads(u["denied_permissions"] or "[]"),
        "permissions": sorted(effective),
    }


def _admin_user_count(conn, exclude_id=None):
    rows = conn.execute(
        "SELECT u.id FROM users u JOIN roles r ON r.id=u.role_id"
        " WHERE u.active=1 AND u.deleted=0 AND r.is_admin=1"
    ).fetchall()
    return len([r for r in rows if r["id"] != exclude_id])


# ------------------------------------------------------------------ users


@admin_bp.route("/api/admin/users", methods=["GET"])
@perm_required("admin.users")
def list_users():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM users ORDER BY deleted, active DESC, username").fetchall()
    return jsonify({"users": [_user_out(conn, u) for u in rows]})


@admin_bp.route("/api/admin/users", methods=["POST"])
@perm_required("admin.users")
def create_user():
    data = body()
    username = str(data.get("username") or "").strip()
    full_name = str(data.get("full_name") or "").strip()
    password = str(data.get("password") or "")
    if not USERNAME_RE.match(username):
        return err("Username must be 2-32 characters (letters, numbers, dot, dash, underscore)")
    if len(password) < 4:
        return err("Password must be at least 4 characters")
    conn = get_conn()
    if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
        return err("This username already exists (even if deleted, choose another or purge the old account)")
    role = conn.execute("SELECT * FROM roles WHERE id=?", (int(data.get("role_id") or 0),)).fetchone()
    if not role:
        return err("Select a valid role")
    color = data.get("avatar_color") if HEX_RE.match(str(data.get("avatar_color") or "")) else "#2563eb"
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO users(username,full_name,password_hash,role_id,active,created_at,avatar_color)"
            " VALUES(?,?,?,?,1,?,?)",
            (username, full_name, db.hash_password(password), role["id"], now_str(), color),
        )
        audit_row(conn, g.user, "user_create", "user", cur.lastrowid,
                  f"User created: {username} ({full_name}) with role {role['name']}")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/users/<int:uid>", methods=["PUT"])
@perm_required("admin.users")
def update_user(uid):
    data = body()
    conn = get_conn()
    with tx(conn):
        u = conn.execute("SELECT * FROM users WHERE id=? AND deleted=0", (uid,)).fetchone()
        if not u:
            return err("User not found", 404)
        sets, args = [], []
        if "full_name" in data:
            fn = str(data.get("full_name") or "").strip()
            if fn != (u["full_name"] or ""):
                sets.append("full_name=?")
                args.append(fn)
                audit_row(conn, g.user, "user_edit", "user", uid, f"Full name changed: {u['full_name']} -> {fn}")
        if "role_id" in data:
            role = conn.execute("SELECT * FROM roles WHERE id=?", (int(data.get("role_id") or 0),)).fetchone()
            if not role:
                return err("Select a valid role")
            old_role = conn.execute("SELECT name FROM roles WHERE id=?", (u["role_id"],)).fetchone()
            old_name = old_role["name"] if old_role else ""
            if role["id"] != u["role_id"]:
                # moving the last active admin to a non-admin role would lock everyone out
                old_is_admin = conn.execute("SELECT is_admin FROM roles WHERE id=?", (u["role_id"],)).fetchone()
                if old_is_admin and old_is_admin["is_admin"] and not role["is_admin"]:
                    if _admin_user_count(conn, exclude_id=uid) == 0 and u["active"]:
                        return err("Cannot change the role of the last active Administrator")
                sets.append("role_id=?")
                args.append(role["id"])
                audit_row(conn, g.user, "user_edit", "user", uid, f"Role changed: {old_name} -> {role['name']}")
        if "active" in data:
            active = 1 if data.get("active") else 0
            if not active and uid == g.user["id"]:
                return err("You cannot deactivate your own account")
            if not active and u["active"]:
                role = conn.execute("SELECT is_admin FROM roles WHERE id=?", (u["role_id"],)).fetchone()
                if role and role["is_admin"] and _admin_user_count(conn, exclude_id=uid) == 0:
                    return err("Cannot deactivate the last active Administrator")
            if active != u["active"]:
                sets.append("active=?")
                args.append(active)
                audit_row(conn, g.user, "user_edit", "user", uid,
                          f"Account {'activated' if active else 'deactivated'}: {u['username']}")
                if not active:
                    drop_user_sessions(uid)
        if "avatar_color" in data and HEX_RE.match(str(data.get("avatar_color") or "")):
            sets.append("avatar_color=?")
            args.append(data["avatar_color"])
        if "extra_permissions" in data or "denied_permissions" in data:
            valid = set(db.all_permission_keys(conn))
            extra = [p for p in (data.get("extra_permissions", json.loads(u["extra_permissions"] or "[]")) or []) if p in valid]
            denied = [p for p in (data.get("denied_permissions", json.loads(u["denied_permissions"] or "[]")) or []) if p in valid]
            sets.append("extra_permissions=?")
            args.append(json.dumps(extra))
            sets.append("denied_permissions=?")
            args.append(json.dumps(denied))
            audit_row(conn, g.user, "user_permissions", "user", uid,
                      f"Personal permissions updated for {u['username']}"
                      + (f" (+{len(extra)})" if extra else "") + (f" (-{len(denied)})" if denied else ""))
        if sets:
            args.append(uid)
            conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", args)
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/users/<int:uid>/password", methods=["POST"])
@perm_required("admin.users")
def change_password(uid):
    new_pw = str(body().get("password") or "")
    if len(new_pw) < 4:
        return err("Password must be at least 4 characters")
    conn = get_conn()
    with tx(conn):
        u = conn.execute("SELECT * FROM users WHERE id=? AND deleted=0", (uid,)).fetchone()
        if not u:
            return err("User not found", 404)
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (db.hash_password(new_pw), uid))
        audit_row(conn, g.user, "password_change", "user", uid, f"Password changed for user: {u['username']}")
    drop_user_sessions(uid)
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/users/<int:uid>", methods=["DELETE"])
@perm_required("admin.users")
def delete_user(uid):
    mode = request.args.get("mode", "keep")
    erase_audit = request.args.get("erase_audit", "0") == "1"
    conn = get_conn()
    with tx(conn):
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            return err("User not found", 404)
        if uid == g.user["id"]:
            return err("You cannot delete your own account")
        role = conn.execute("SELECT * FROM roles WHERE id=?", (u["role_id"],)).fetchone()
        if role and role["is_admin"] and u["active"] and not u["deleted"] and _admin_user_count(conn, exclude_id=uid) == 0:
            return err("Cannot delete the last active Administrator")
        if mode == "purge":
            conn.execute("UPDATE samples SET assignee_id=NULL WHERE assignee_id=?", (uid,))
            conn.execute("UPDATE samples SET assigned_by=NULL WHERE assigned_by=?", (uid,))
            conn.execute("UPDATE samples SET reviewed_by=NULL WHERE reviewed_by=?", (uid,))
            conn.execute("UPDATE samples SET approved_by=NULL WHERE approved_by=?", (uid,))
            conn.execute("UPDATE samples SET created_by=NULL WHERE created_by=?", (uid,))
            conn.execute("UPDATE samples SET deleted_by=NULL WHERE deleted_by=?", (uid,))
            conn.execute("UPDATE sample_files SET uploaded_by=NULL WHERE uploaded_by=?", (uid,))
            conn.execute("UPDATE sample_comments SET user_id=NULL WHERE user_id=?", (uid,))
            if erase_audit:
                conn.execute("DELETE FROM audit_log WHERE user_id=?", (uid,))
            conn.execute("DELETE FROM chat_reads WHERE user_id=?", (uid,))
            conn.execute("DELETE FROM users WHERE id=?", (uid,))
            audit_row(conn, g.user, "user_delete", "user", uid,
                      f"User account permanently deleted: {u['username']}"
                      + (" (audit history erased)" if erase_audit else " (username history retained in logs)"))
        else:
            conn.execute("UPDATE users SET deleted=1, active=0 WHERE id=?", (uid,))
            audit_row(conn, g.user, "user_delete", "user", uid,
                      f"User account deleted (username history retained): {u['username']}")
    drop_user_sessions(uid)
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/users/<int:uid>/avatar", methods=["POST"])
@perm_required("admin.users")
def upload_avatar(uid):
    fs = request.files.get("photo")
    if not fs:
        return err("No photo selected")
    ext = os.path.splitext(fs.filename or "")[1].lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        return err("Only PNG or JPG images are allowed")
    conn = get_conn()
    u = conn.execute("SELECT * FROM users WHERE id=? AND deleted=0", (uid,)).fetchone()
    if not u:
        return err("User not found", 404)
    stored = uuid.uuid4().hex + ext
    path = os.path.join(g.data_dir, "uploads", "avatars", stored)
    fs.save(path)
    with tx(conn):
        if u["avatar_photo"]:
            try:
                os.remove(os.path.join(g.data_dir, "uploads", "avatars", u["avatar_photo"]))
            except Exception:
                pass
        conn.execute("UPDATE users SET avatar_photo=? WHERE id=?", (stored, uid))
        audit_row(conn, g.user, "user_edit", "user", uid, f"Profile photo updated for {u['username']}")
    return jsonify({"avatar_photo": stored})


@admin_bp.route("/api/admin/users/<int:uid>/avatar", methods=["DELETE"])
@perm_required("admin.users")
def remove_avatar(uid):
    conn = get_conn()
    with tx(conn):
        u = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not u:
            return err("User not found", 404)
        if u["avatar_photo"]:
            try:
                os.remove(os.path.join(g.data_dir, "uploads", "avatars", u["avatar_photo"]))
            except Exception:
                pass
        conn.execute("UPDATE users SET avatar_photo='' WHERE id=?", (uid,))
        audit_row(conn, g.user, "user_edit", "user", uid, f"Profile photo removed for {u['username']}")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ roles & permissions


@admin_bp.route("/api/admin/permissions", methods=["GET"])
@auth_required
def list_permissions():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM permissions ORDER BY grp, sort, key").fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(r["grp"], []).append({"key": r["key"], "label": r["label"]})
    return jsonify({"groups": [{"group": k, "permissions": v} for k, v in groups.items()]})


@admin_bp.route("/api/admin/roles", methods=["GET"])
@auth_required
def list_roles():
    if not (has_perm("admin.roles") or has_perm("admin.users")):
        return err("You do not have permission for this action: admin.roles", 403)
    conn = get_conn()
    rows = conn.execute("SELECT * FROM roles ORDER BY is_admin DESC, builtin DESC, name").fetchall()
    counts = {
        r["role_id"]: r["c"]
        for r in conn.execute("SELECT role_id, COUNT(*) AS c FROM users WHERE deleted=0 GROUP BY role_id")
    }
    out = []
    for r in rows:
        out.append({
            "id": r["id"], "name": r["name"], "description": r["description"], "builtin": r["builtin"],
            "is_admin": r["is_admin"], "permissions": json.loads(r["permissions"] or "[]"),
            "user_count": counts.get(r["id"], 0),
        })
    return jsonify({"roles": out})


@admin_bp.route("/api/admin/roles", methods=["POST"])
@perm_required("admin.roles")
def create_role():
    data = body()
    name = str(data.get("name") or "").strip()
    if not name:
        return err("Role name is required")
    conn = get_conn()
    if conn.execute("SELECT 1 FROM roles WHERE name=?", (name,)).fetchone():
        return err("A role with this name already exists")
    valid = set(db.all_permission_keys(conn))
    plist = sorted({p for p in (data.get("permissions") or []) if p in valid})
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO roles(name,description,builtin,is_admin,permissions) VALUES(?,?,0,0,?)",
            (name, str(data.get("description") or "").strip(), json.dumps(plist)),
        )
        audit_row(conn, g.user, "role_create", "role", cur.lastrowid, f"Role created: {name} ({len(plist)} permissions)")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/roles/<int:rid>", methods=["PUT"])
@perm_required("admin.roles")
def update_role(rid):
    data = body()
    conn = get_conn()
    with tx(conn):
        role = conn.execute("SELECT * FROM roles WHERE id=?", (rid,)).fetchone()
        if not role:
            return err("Role not found", 404)
        name = str(data.get("name") or role["name"]).strip()
        if role["builtin"] and name != role["name"]:
            return err("Built-in roles cannot be renamed")
        if name != role["name"] and conn.execute("SELECT 1 FROM roles WHERE name=? AND id<>?", (name, rid)).fetchone():
            return err("A role with this name already exists")
        desc = str(data.get("description") if "description" in data else role["description"])
        if role["is_admin"]:
            perms = []
        else:
            valid = set(db.all_permission_keys(conn))
            perms = sorted({p for p in (data.get("permissions", json.loads(role["permissions"] or "[]")) or []) if p in valid})
        conn.execute("UPDATE roles SET name=?, description=?, permissions=? WHERE id=?",
                     (name, desc, json.dumps(perms), rid))
        audit_row(conn, g.user, "role_edit", "role", rid,
                  f"Role updated: {name}" + ("" if role["is_admin"] else f" ({len(perms)} permissions)"))
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/roles/<int:rid>", methods=["DELETE"])
@perm_required("admin.roles")
def delete_role(rid):
    conn = get_conn()
    with tx(conn):
        role = conn.execute("SELECT * FROM roles WHERE id=?", (rid,)).fetchone()
        if not role:
            return err("Role not found", 404)
        if role["builtin"]:
            return err("Built-in roles cannot be deleted")
        used = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role_id=? AND deleted=0", (rid,)).fetchone()["c"]
        if used:
            return err(f"This role is assigned to {used} user(s). Move them to another role first.")
        conn.execute("DELETE FROM roles WHERE id=?", (rid,))
        audit_row(conn, g.user, "role_delete", "role", rid, f"Role deleted: {role['name']}")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ statuses & workflow


@admin_bp.route("/api/admin/statuses", methods=["POST"])
@perm_required("admin.workflow")
def create_status():
    data = body()
    name = str(data.get("name") or "").strip()
    if not name:
        return err("Status name is required")
    color = data.get("color") if HEX_RE.match(str(data.get("color") or "")) else "#64748b"
    conn = get_conn()
    key = _slugify(name, "status")
    base = key
    i = 2
    while conn.execute("SELECT 1 FROM statuses WHERE key=?", (key,)).fetchone():
        key = f"{base}_{i}"
        i += 1
    sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM statuses").fetchone()["s"]
    with tx(conn):
        if data.get("is_initial"):
            conn.execute("UPDATE statuses SET is_initial=0")
        conn.execute("INSERT INTO statuses(key,name,color,sort,is_initial,active) VALUES(?,?,?,?,?,1)",
                     (key, name, color, sort, 1 if data.get("is_initial") else 0))
        pkey = db.register_status_permission(conn, key, name)
        audit_row(conn, g.user, "status_create", "status", 0,
                  f"Status created: {name} (key {key}, permission {pkey}). Add workflow transitions to use it.")
    return jsonify({"ok": True, "key": key, "permission": pkey})


@admin_bp.route("/api/admin/statuses/<key>", methods=["PUT"])
@perm_required("admin.workflow")
def update_status(key):
    data = body()
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT * FROM statuses WHERE key=?", (key,)).fetchone()
        if not st:
            return err("Status not found", 404)
        name = str(data.get("name") or st["name"]).strip() or st["name"]
        color = data.get("color") if HEX_RE.match(str(data.get("color") or "")) else st["color"]
        sort = int(data.get("sort", st["sort"]) or 0)
        if data.get("is_initial"):
            conn.execute("UPDATE statuses SET is_initial=0")
        is_initial = (1 if data.get("is_initial") else 0) if "is_initial" in data else st["is_initial"]
        conn.execute("UPDATE statuses SET name=?, color=?, sort=?, is_initial=? WHERE key=?",
                     (name, color, sort, is_initial, key))
        audit_row(conn, g.user, "status_edit", "status", 0, f"Status updated: {name} (colour {color})")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/statuses/<key>", methods=["DELETE"])
@perm_required("admin.workflow")
def delete_status(key):
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT * FROM statuses WHERE key=?", (key,)).fetchone()
        if not st:
            return err("Status not found", 404)
        if st["is_initial"]:
            return err("The initial status (used for newly registered samples) cannot be deleted")
        used = conn.execute("SELECT COUNT(*) AS c FROM samples WHERE status_key=?", (key,)).fetchone()["c"]
        if used:
            return err(f"This status is used by {used} sample(s) and cannot be deleted")
        conn.execute("DELETE FROM transitions WHERE from_status=? OR to_status=?", (key, key))
        conn.execute("DELETE FROM statuses WHERE key=?", (key,))
        conn.execute("DELETE FROM permissions WHERE key=?", (f"status.to.{key}",))
        audit_row(conn, g.user, "status_delete", "status", 0, f"Status deleted: {st['name']} (with its transitions)")
    return jsonify({"ok": True})


def _transition_payload(conn, data, existing=None):
    ex = existing
    from_status = str(data.get("from_status", ex["from_status"] if ex else "") or "").strip()
    to_status = str(data.get("to_status", ex["to_status"] if ex else "") or "").strip()
    label = str(data.get("label", ex["label"] if ex else "") or "").strip()
    permission = str(data.get("permission", ex["permission"] if ex else "") or "").strip()
    if from_status != "*" and not conn.execute("SELECT 1 FROM statuses WHERE key=?", (from_status,)).fetchone():
        raise ValueError("Select a valid 'from' status")
    if not conn.execute("SELECT 1 FROM statuses WHERE key=?", (to_status,)).fetchone():
        raise ValueError("Select a valid 'to' status")
    if not label:
        raise ValueError("Action label is required")
    if not conn.execute("SELECT 1 FROM permissions WHERE key=?", (permission,)).fetchone():
        raise ValueError("Select a valid permission key")
    def flag(name, default=0):
        if data.get(name) is None and ex is not None:
            return ex[name]
        return 1 if data.get(name) else 0
    return {
        "from_status": from_status, "to_status": to_status, "label": label, "permission": permission,
        "requires_comment": flag("requires_comment"), "requires_assignee": flag("requires_assignee"),
        "requires_coa": flag("requires_coa"), "records_reviewer": flag("records_reviewer"),
        "records_approver": flag("records_approver"),
        "sort": int(data.get("sort", ex["sort"] if ex else 0) or 0), "active": flag("active", 1) if (ex or "active" in data) else 1,
    }


@admin_bp.route("/api/admin/transitions", methods=["POST"])
@perm_required("admin.workflow")
def create_transition():
    conn = get_conn()
    try:
        p = _transition_payload(conn, body())
    except ValueError as ex:
        return err(str(ex))
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO transitions(from_status,to_status,label,permission,requires_comment,requires_assignee,"
            "requires_coa,records_reviewer,records_approver,sort,active) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (p["from_status"], p["to_status"], p["label"], p["permission"], p["requires_comment"],
             p["requires_assignee"], p["requires_coa"], p["records_reviewer"], p["records_approver"],
             p["sort"], p["active"]),
        )
        audit_row(conn, g.user, "transition_create", "transition", cur.lastrowid,
                  f"Workflow action added: {p['label']} ({p['from_status']} -> {p['to_status']})")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/transitions/<int:tid>", methods=["PUT"])
@perm_required("admin.workflow")
def update_transition(tid):
    conn = get_conn()
    ex = conn.execute("SELECT * FROM transitions WHERE id=?", (tid,)).fetchone()
    if not ex:
        return err("Workflow action not found", 404)
    try:
        p = _transition_payload(conn, body(), ex)
    except ValueError as e:
        return err(str(e))
    with tx(conn):
        conn.execute(
            "UPDATE transitions SET from_status=?, to_status=?, label=?, permission=?, requires_comment=?,"
            " requires_assignee=?, requires_coa=?, records_reviewer=?, records_approver=?, sort=?, active=? WHERE id=?",
            (p["from_status"], p["to_status"], p["label"], p["permission"], p["requires_comment"],
             p["requires_assignee"], p["requires_coa"], p["records_reviewer"], p["records_approver"],
             p["sort"], p["active"], tid),
        )
        audit_row(conn, g.user, "transition_edit", "transition", tid,
                  f"Workflow action updated: {p['label']} ({p['from_status']} -> {p['to_status']})")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/transitions/<int:tid>", methods=["DELETE"])
@perm_required("admin.workflow")
def delete_transition(tid):
    conn = get_conn()
    with tx(conn):
        ex = conn.execute("SELECT * FROM transitions WHERE id=?", (tid,)).fetchone()
        if not ex:
            return err("Workflow action not found", 404)
        conn.execute("DELETE FROM transitions WHERE id=?", (tid,))
        audit_row(conn, g.user, "transition_delete", "transition", tid,
                  f"Workflow action deleted: {ex['label']} ({ex['from_status']} -> {ex['to_status']})")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ stages, sample types, subtypes


@admin_bp.route("/api/admin/stages", methods=["POST"])
@perm_required("admin.types")
def create_stage():
    name = str(body().get("name") or "").strip()
    if not name:
        return err("Stage name is required")
    conn = get_conn()
    if conn.execute("SELECT 1 FROM stages WHERE name=?", (name,)).fetchone():
        return err("This stage already exists")
    with tx(conn):
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM stages").fetchone()["s"]
        cur = conn.execute("INSERT INTO stages(name,sort) VALUES(?,?)", (name, sort))
        audit_row(conn, g.user, "stage_create", "stage", cur.lastrowid, f"Sample stage added: {name}")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/stages/<int:sid>", methods=["PUT"])
@perm_required("admin.types")
def update_stage(sid):
    data = body()
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT * FROM stages WHERE id=?", (sid,)).fetchone()
        if not st:
            return err("Stage not found", 404)
        name = str(data.get("name") or st["name"]).strip() or st["name"]
        if name != st["name"] and conn.execute("SELECT 1 FROM stages WHERE name=? AND id<>?", (name, sid)).fetchone():
            return err("Another stage with this name already exists")
        active = (1 if data.get("active", True) else 0)
        conn.execute("UPDATE stages SET name=?, active=? WHERE id=?", (name, active, sid))
        if name != st["name"]:
            conn.execute("UPDATE samples SET stage=? WHERE stage=?", (name, st["name"]))
        audit_row(conn, g.user, "stage_edit", "stage", sid, f"Sample stage updated: {st['name']} -> {name}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/stages/<int:sid>", methods=["DELETE"])
@perm_required("admin.types")
def delete_stage(sid):
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT * FROM stages WHERE id=?", (sid,)).fetchone()
        if not st:
            return err("Stage not found", 404)
        used = conn.execute("SELECT COUNT(*) AS c FROM samples WHERE stage=?", (st["name"],)).fetchone()["c"]
        if used:
            conn.execute("UPDATE stages SET active=0 WHERE id=?", (sid,))
            audit_row(conn, g.user, "stage_edit", "stage", sid, f"Sample stage disabled (in use by {used} samples): {st['name']}")
            return jsonify({"ok": True, "disabled": True, "message": "Stage is in use by existing samples, so it was disabled instead of deleted."})
        conn.execute("DELETE FROM stages WHERE id=?", (sid,))
        audit_row(conn, g.user, "stage_delete", "stage", sid, f"Sample stage deleted: {st['name']}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/sample-types", methods=["POST"])
@perm_required("admin.types")
def create_type():
    name = str(body().get("name") or "").strip()
    if not name:
        return err("Sample type name is required")
    conn = get_conn()
    if conn.execute("SELECT 1 FROM sample_types WHERE name=?", (name,)).fetchone():
        return err("This sample type already exists")
    with tx(conn):
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM sample_types").fetchone()["s"]
        cur = conn.execute("INSERT INTO sample_types(name,sort) VALUES(?,?)", (name, sort))
        audit_row(conn, g.user, "type_create", "sample_type", cur.lastrowid, f"Sample type added: {name}")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/sample-types/<int:tid>", methods=["PUT"])
@perm_required("admin.types")
def update_type(tid):
    data = body()
    conn = get_conn()
    with tx(conn):
        t = conn.execute("SELECT * FROM sample_types WHERE id=?", (tid,)).fetchone()
        if not t:
            return err("Sample type not found", 404)
        name = str(data.get("name") or t["name"]).strip() or t["name"]
        if name != t["name"] and conn.execute("SELECT 1 FROM sample_types WHERE name=? AND id<>?", (name, tid)).fetchone():
            return err("Another sample type with this name already exists")
        active = 1 if data.get("active", True) else 0
        conn.execute("UPDATE sample_types SET name=?, active=? WHERE id=?", (name, active, tid))
        if name != t["name"]:
            conn.execute("UPDATE samples SET sample_type=? WHERE sample_type=?", (name, t["name"]))
        audit_row(conn, g.user, "type_edit", "sample_type", tid, f"Sample type updated: {t['name']} -> {name}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/sample-types/<int:tid>", methods=["DELETE"])
@perm_required("admin.types")
def delete_type(tid):
    conn = get_conn()
    with tx(conn):
        t = conn.execute("SELECT * FROM sample_types WHERE id=?", (tid,)).fetchone()
        if not t:
            return err("Sample type not found", 404)
        used = conn.execute("SELECT COUNT(*) AS c FROM samples WHERE sample_type=?", (t["name"],)).fetchone()["c"]
        if used:
            conn.execute("UPDATE sample_types SET active=0 WHERE id=?", (tid,))
            audit_row(conn, g.user, "type_edit", "sample_type", tid, f"Sample type disabled (in use): {t['name']}")
            return jsonify({"ok": True, "disabled": True, "message": "Sample type is in use by existing samples, so it was disabled instead of deleted."})
        conn.execute("DELETE FROM subtypes WHERE type_id=?", (tid,))
        conn.execute("DELETE FROM sample_types WHERE id=?", (tid,))
        audit_row(conn, g.user, "type_delete", "sample_type", tid, f"Sample type deleted: {t['name']}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/subtypes", methods=["POST"])
@perm_required("admin.types")
def create_subtype():
    data = body()
    name = str(data.get("name") or "").strip()
    tid = int(data.get("type_id") or 0)
    if not name:
        return err("Detail name is required")
    conn = get_conn()
    t = conn.execute("SELECT * FROM sample_types WHERE id=?", (tid,)).fetchone()
    if not t:
        return err("Sample type not found", 404)
    if conn.execute("SELECT 1 FROM subtypes WHERE type_id=? AND name=?", (tid, name)).fetchone():
        return err("This detail already exists for this sample type")
    with tx(conn):
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM subtypes WHERE type_id=?", (tid,)).fetchone()["s"]
        cur = conn.execute("INSERT INTO subtypes(type_id,name,sort) VALUES(?,?,?)", (tid, name, sort))
        audit_row(conn, g.user, "subtype_create", "subtype", cur.lastrowid,
                  f"Detail added to {t['name']}: {name}")
    return jsonify({"id": cur.lastrowid})


@admin_bp.route("/api/admin/subtypes/<int:sid>", methods=["PUT"])
@perm_required("admin.types")
def update_subtype(sid):
    data = body()
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT s.*, t.name AS type_name FROM subtypes s JOIN sample_types t ON t.id=s.type_id WHERE s.id=?", (sid,)).fetchone()
        if not st:
            return err("Detail not found", 404)
        name = str(data.get("name") or st["name"]).strip() or st["name"]
        if name != st["name"] and conn.execute(
            "SELECT 1 FROM subtypes WHERE type_id=? AND name=? AND id<>?", (st["type_id"], name, sid)
        ).fetchone():
            return err("Another detail with this name already exists for this sample type")
        active = 1 if data.get("active", True) else 0
        conn.execute("UPDATE subtypes SET name=?, active=? WHERE id=?", (name, active, sid))
        if name != st["name"]:
            conn.execute("UPDATE samples SET subtype=? WHERE sample_type=? AND subtype=?", (name, st["type_name"], st["name"]))
        audit_row(conn, g.user, "subtype_edit", "subtype", sid, f"Detail updated: {st['name']} -> {name}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/subtypes/<int:sid>", methods=["DELETE"])
@perm_required("admin.types")
def delete_subtype(sid):
    conn = get_conn()
    with tx(conn):
        st = conn.execute("SELECT s.*, t.name AS type_name FROM subtypes s JOIN sample_types t ON t.id=s.type_id WHERE s.id=?", (sid,)).fetchone()
        if not st:
            return err("Detail not found", 404)
        used = conn.execute(
            "SELECT COUNT(*) AS c FROM samples WHERE sample_type=? AND subtype=?", (st["type_name"], st["name"])
        ).fetchone()["c"]
        if used:
            conn.execute("UPDATE subtypes SET active=0 WHERE id=?", (sid,))
            audit_row(conn, g.user, "subtype_edit", "subtype", sid, f"Detail disabled (in use): {st['name']}")
            return jsonify({"ok": True, "disabled": True, "message": "This detail is in use by existing samples, so it was disabled instead of deleted."})
        conn.execute("DELETE FROM subtypes WHERE id=?", (sid,))
        audit_row(conn, g.user, "subtype_delete", "subtype", sid, f"Detail deleted: {st['name']}")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ custom columns


@admin_bp.route("/api/admin/custom-columns", methods=["POST"])
@perm_required("admin.columns")
def create_custom_column():
    data = body()
    label = str(data.get("label") or "").strip()
    if not label:
        return err("Column label is required")
    ftype = data.get("field_type") if data.get("field_type") in ("text", "number", "date", "select", "textarea") else "text"
    options = [str(x).strip() for x in (data.get("options") or []) if str(x).strip()]
    if ftype == "select" and not options:
        return err("Add at least one option for a Select column")
    conn = get_conn()
    key = "c_" + _slugify(label, "field")
    base, i = key, 2
    while conn.execute("SELECT 1 FROM custom_columns WHERE key=?", (key,)).fetchone():
        key = f"{base}_{i}"
        i += 1
    with tx(conn):
        sort = conn.execute("SELECT COALESCE(MAX(sort),0)+1 AS s FROM custom_columns").fetchone()["s"]
        cur = conn.execute(
            "INSERT INTO custom_columns(key,label,field_type,options,show_in_table,sort) VALUES(?,?,?,?,?,?)",
            (key, label, ftype, json.dumps(options), 1 if data.get("show_in_table", True) else 0, sort),
        )
        audit_row(conn, g.user, "column_create", "custom_column", cur.lastrowid,
                  f"Custom column added: {label} ({ftype})")
    return jsonify({"id": cur.lastrowid, "key": key})


@admin_bp.route("/api/admin/custom-columns/<int:cid>", methods=["PUT"])
@perm_required("admin.columns")
def update_custom_column(cid):
    data = body()
    conn = get_conn()
    with tx(conn):
        c = conn.execute("SELECT * FROM custom_columns WHERE id=?", (cid,)).fetchone()
        if not c:
            return err("Custom column not found", 404)
        label = str(data.get("label") or c["label"]).strip() or c["label"]
        ftype = data.get("field_type") if data.get("field_type") in ("text", "number", "date", "select", "textarea") else c["field_type"]
        options = [str(x).strip() for x in (data.get("options") or []) if str(x).strip()] if "options" in data else json.loads(c["options"] or "[]")
        if ftype == "select" and not options:
            return err("Add at least one option for a Select column")
        show = (1 if data.get("show_in_table", bool(c["show_in_table"])) else 0)
        conn.execute("UPDATE custom_columns SET label=?, field_type=?, options=?, show_in_table=? WHERE id=?",
                     (label, ftype, json.dumps(options), show, cid))
        audit_row(conn, g.user, "column_edit", "custom_column", cid, f"Custom column updated: {label} ({ftype})")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/custom-columns/<int:cid>", methods=["DELETE"])
@perm_required("admin.columns")
def delete_custom_column(cid):
    conn = get_conn()
    with tx(conn):
        c = conn.execute("SELECT * FROM custom_columns WHERE id=?", (cid,)).fetchone()
        if not c:
            return err("Custom column not found", 404)
        conn.execute("DELETE FROM custom_columns WHERE id=?", (cid,))
        audit_row(conn, g.user, "column_delete", "custom_column", cid,
                  f"Custom column deleted: {c['label']} (stored values are kept in the database but no longer displayed)")
    return jsonify({"ok": True})


# ------------------------------------------------------------------ appearance


@admin_bp.route("/api/admin/appearance", methods=["POST"])
@perm_required("admin.appearance")
def update_appearance():
    json_data = request.get_json(silent=True) if request.is_json else None
    keys = set(request.values.keys()) | (set(json_data.keys()) if isinstance(json_data, dict) else set())
    if keys & {"copyright", "app_copyright", "copyright_name", "copyright_notice"}:
        return err("The copyright notice \u00a9 Abdo is permanently locked and cannot be edited or changed", 403)
    conn = get_conn()
    changed = []
    with tx(conn):
        if request.form.get("app_name") is not None:
            name = str(request.form.get("app_name")).strip()[:80]
            if name and name != get_setting(conn, "app_name"):
                set_setting(conn, "app_name", name)
                changed.append("app name")
        if request.form.get("remove_logo") == "1":
            old = get_setting(conn, "logo_file", "")
            if old:
                try:
                    os.remove(os.path.join(g.data_dir, "uploads", "branding", old))
                except Exception:
                    pass
            set_setting(conn, "logo_file", "")
            changed.append("logo reset")
        if request.files.get("logo"):
            fs = request.files["logo"]
            ext = os.path.splitext(fs.filename or "")[1].lower()
            if ext not in (".png", ".jpg", ".jpeg"):
                return err("Logo must be a PNG or JPG image (used in PDF reports too)")
            stored = "logo_" + uuid.uuid4().hex[:12] + ext
            fs.save(os.path.join(g.data_dir, "uploads", "branding", stored))
            old = get_setting(conn, "logo_file", "")
            if old:
                try:
                    os.remove(os.path.join(g.data_dir, "uploads", "branding", old))
                except Exception:
                    pass
            set_setting(conn, "logo_file", stored)
            changed.append("logo")
        if request.form.get("remove_background") == "1":
            old = get_setting(conn, "background_file", "")
            if old:
                try:
                    os.remove(os.path.join(g.data_dir, "uploads", "branding", old))
                except Exception:
                    pass
            set_setting(conn, "background_file", "")
            changed.append("background reset")
        if request.files.get("background"):
            fs = request.files["background"]
            ext = os.path.splitext(fs.filename or "")[1].lower()
            if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
                return err("Background must be an image (PNG, JPG, WEBP, GIF, BMP)")
            stored = "bg_" + uuid.uuid4().hex[:12] + ext
            fs.save(os.path.join(g.data_dir, "uploads", "branding", stored))
            old = get_setting(conn, "background_file", "")
            if old:
                try:
                    os.remove(os.path.join(g.data_dir, "uploads", "branding", old))
                except Exception:
                    pass
            set_setting(conn, "background_file", stored)
            changed.append("background")
        if changed:
            audit_row(conn, g.user, "appearance", "settings", 0, "Appearance updated: " + ", ".join(changed))
    return jsonify({"ok": True})


# ------------------------------------------------------------------ backup & data


DATA_STATE = {"moved_from": None, "data_dir": None}


@admin_bp.route("/api/admin/data", methods=["GET"])
@perm_required("admin.backup")
def data_info():
    conn = get_conn()
    unit, value = backup_mod.get_period(conn)
    hours = backup_mod.period_hours(unit, value)
    if hours == int(hours):
        hours = int(hours)
    try:
        keep = int(float(get_setting(conn, "backup_keep", "10")))
    except Exception:
        keep = 10
    last_backup = get_setting(conn, "last_backup_at", "")
    nxt = backup_mod.next_backup_time(unit, value, last_backup)
    return jsonify({
        "data_dir": g.data_dir,
        "moved_from": DATA_STATE.get("moved_from"),
        "backups": backup_mod.list_backups(g.data_dir),
        "period_unit": unit,
        "period_value": int(value) if value == int(value) else round(value, 4),
        "period_text": backup_mod.period_text(unit, value),
        "interval_hours": hours,
        "next_backup_at": nxt.strftime("%Y-%m-%d %H:%M:%S") if nxt is not None else "",
        "keep": keep,
        "last_backup_at": last_backup,
        "last_error": get_setting(conn, "backup_last_error", ""),
    })


@admin_bp.route("/api/admin/backup-now", methods=["POST"])
@perm_required("admin.backup")
def backup_now():
    try:
        name, size = backup_mod.create_backup(g.db_path, g.data_dir, g.user, "manual")
    except Exception as ex:
        return err(f"Backup failed: {ex}", 500)
    return jsonify({"ok": True, "name": name, "size": size})


@admin_bp.route("/api/admin/backup-settings", methods=["PUT"])
@perm_required("admin.backup")
def backup_settings():
    data = body()
    conn = get_conn()
    try:
        keep = int(data.get("keep", 10))
    except Exception:
        return err("Keep count must be a number")
    if "period_unit" in data or "period_value" in data:
        unit = str(data.get("period_unit") or "hours").strip().lower()
        if unit not in backup_mod.PERIOD_UNITS:
            return err("Backup period unit must be hours, days, weeks, months or years")
        try:
            value = float(data.get("period_value"))
        except Exception:
            return err("The backup period must be a number")
        if not (0 <= value < 1e9):
            return err("The backup period must be 0 (off) or a positive number")
        if unit in ("months", "years") and value != int(value):
            return err("A backup period in months or years must be a whole number")
        if backup_mod.period_hours(unit, value) > 24 * 365 * 10:
            return err("The backup period cannot be longer than 10 years")
    else:
        try:
            value = float(data.get("interval_hours", 24))
        except Exception:
            return err("Interval must be a number")
        if not (0 <= value <= 24 * 365 * 10):
            return err("Interval must be between 0 (off) and 87600 hours")
        unit = "hours"
    if keep < 1 or keep > 500:
        return err("Keep count must be between 1 and 500")
    with tx(conn):
        set_setting(conn, "backup_period_unit", unit)
        set_setting(conn, "backup_period_value", str(value))
        set_setting(conn, "backup_interval_hours", str(backup_mod.period_hours(unit, value)))
        set_setting(conn, "backup_keep", str(keep))
        audit_row(conn, g.user, "settings", "settings", 0,
                  f"Backup schedule updated: {backup_mod.period_text(unit, value)}, keep {keep} archive(s)")
    return jsonify({"ok": True})


def _backup_path(name):
    return os.path.join(backup_mod.backups_dir(g.data_dir), os.path.basename(name))


@admin_bp.route("/api/admin/backups/<name>/download", methods=["GET"])
@perm_required("admin.backup")
def download_backup(name):
    p = _backup_path(name)
    if not os.path.exists(p):
        return err("Backup archive not found", 404)
    return send_file(p, download_name=os.path.basename(name), as_attachment=True)


@admin_bp.route("/api/admin/backups/<name>", methods=["DELETE"])
@perm_required("admin.backup")
def delete_backup(name):
    p = _backup_path(name)
    if not os.path.exists(p):
        return err("Backup archive not found", 404)
    os.remove(p)
    conn = get_conn()
    with tx(conn):
        audit_row(conn, g.user, "backup_delete", "system", 0, f"Backup archive deleted: {os.path.basename(name)}")
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/backups/<name>/restore", methods=["POST"])
@perm_required("admin.backup")
def restore_backup_named(name):
    p = _backup_path(name)
    if not os.path.exists(p):
        return err("Backup archive not found", 404)
    try:
        backup_mod.restore_backup(p, g.db_path, g.data_dir, g.user)
    except Exception as ex:
        return err(f"Restore failed: {ex}", 500)
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/backups/restore-upload", methods=["POST"])
@perm_required("admin.backup")
def restore_backup_upload():
    fs = request.files.get("file")
    if not fs:
        return err("No archive selected")
    import tempfile
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".zip")
    try:
        fs.save(tmp.name)
        backup_mod.restore_backup(tmp.name, g.db_path, g.data_dir, g.user)
    except Exception as ex:
        return err(f"Restore failed: {ex}")
    finally:
        try:
            os.remove(tmp.name)
        except Exception:
            pass
    return jsonify({"ok": True})


@admin_bp.route("/api/admin/backups/upload", methods=["POST"])
@perm_required("admin.backup")
def store_backup_upload():
    fs = request.files.get("file")
    if not fs:
        return err("No archive selected")
    name = os.path.basename(fs.filename or "backup.zip")
    if not name.lower().endswith(".zip"):
        return err("Only .zip backup archives are allowed")
    import zipfile
    dest = os.path.join(backup_mod.backups_dir(g.data_dir), "fpwf_backup_imported_" + now_str().replace(":", "").replace("-", "").replace(" ", "_") + ".zip")
    fs.save(dest)
    try:
        with zipfile.ZipFile(dest) as z:
            if "fpwf.db" not in z.namelist():
                os.remove(dest)
                return err("This zip is not a valid backup archive (fpwf.db is missing)")
    except Exception:
        try:
            os.remove(dest)
        except Exception:
            pass
        return err("This file is not a valid zip archive")
    conn = get_conn()
    with tx(conn):
        audit_row(conn, g.user, "backup_import", "system", 0, f"Backup archive imported into library: {os.path.basename(dest)}")
    return jsonify({"ok": True, "name": os.path.basename(dest)})


FACTORY_RESET_PHRASE = "DELETE ALL DATA"


@admin_bp.route("/api/admin/factory-reset", methods=["POST"])
@perm_required("admin.backup")
def factory_reset():
    conn = get_conn()
    role = conn.execute("SELECT is_admin FROM roles WHERE id=?", (g.user["role_id"],)).fetchone()
    if not role or not role["is_admin"]:
        return err("Factory reset is restricted to administrators", 403)
    data = body()
    if str(data.get("confirm") or "").strip().upper() != FACTORY_RESET_PHRASE:
        return err(f"Type {FACTORY_RESET_PHRASE} exactly to confirm the factory reset")
    if not db.verify_password(str(data.get("password") or ""), g.user["password_hash"]):
        return err("The administrator password is incorrect", 403)
    try:
        with tx(conn):
            tables = [
                r["name"]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
            ]
            conn.execute("PRAGMA defer_foreign_keys=ON")
            for t in tables:
                conn.execute('DROP TABLE IF EXISTS "%s"' % t.replace('"', '""'))
        try:
            conn.close()
        except Exception:
            pass
        g.pop("conn", None)
        uploads_dir = os.path.join(g.data_dir, "uploads")
        for name in os.listdir(uploads_dir) if os.path.isdir(uploads_dir) else []:
            target = os.path.join(uploads_dir, name)
            try:
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    os.remove(target)
            except Exception:
                pass
        bdir = backup_mod.backups_dir(g.data_dir)
        for name in os.listdir(bdir):
            try:
                os.remove(os.path.join(bdir, name))
            except Exception:
                pass
        db.init_db(g.db_path, g.data_dir)
    except Exception as ex:
        return err(f"Factory reset failed: {ex}", 500)
    drop_all_sessions()
    return jsonify({"ok": True, "message": "All data was erased. Sign in with the default administrator account (admin / admin123)."})
