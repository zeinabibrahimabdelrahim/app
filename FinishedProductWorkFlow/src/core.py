import json
import os
import sqlite3
import time
import traceback

from flask import Flask, Response, g, jsonify, request, send_file, send_from_directory

import admin as admin_mod
import backup as backup_mod
import chat as chat_mod
import db
import paths
import protect
import reports as reports_mod
import samples as samples_mod
import validation as validation_mod
from db import audit_row, get_setting, now_str, set_setting, tx
from security import SESSIONS, auth_required, body, create_session, drop_session, err, get_conn, has_perm, perm_required

APP_VERSION = "1.1.3"
COPYRIGHT = protect.COPYRIGHT

_audit_actions_cache = {}


def _audit_actions(conn, db_path):
    now = time.time()
    cached = _audit_actions_cache.get(db_path)
    if cached and now - cached[0] < 30:
        return cached[1]
    actions = [r["action"] for r in conn.execute("SELECT DISTINCT action FROM audit_log ORDER BY action")]
    _audit_actions_cache[db_path] = (now, actions)
    return actions


def _user_payload(conn, user):
    perms = db.effective_perms(conn, user)
    role = conn.execute("SELECT * FROM roles WHERE id=?", (user["role_id"],)).fetchone()
    return {
        "id": user["id"],
        "username": user["username"],
        "full_name": user["full_name"],
        "role_name": role["name"] if role else "",
        "role_is_admin": bool(role["is_admin"]) if role else False,
        "permissions": sorted(perms),
        "avatar_color": user["avatar_color"] or "#2563eb",
        "avatar_photo": user["avatar_photo"] or "",
        "avatar_url": f"/api/media/avatar/{user['avatar_photo']}" if user["avatar_photo"] else "",
        "chat_enabled": db.chat_enabled(conn),
    }


def create_app(data_dir, db_path):
    app = Flask(__name__, static_folder=os.path.join(paths.resource_dir(), "static"), static_url_path="/static")
    app.config["MAX_CONTENT_LENGTH"] = 250 * 1024 * 1024
    app.config["DATA_DIR"] = data_dir
    app.config["DB_PATH"] = db_path
    app.json.ensure_ascii = False

    @app.before_request
    def _setup_g():
        g.db_path = db_path
        g.data_dir = data_dir
        g.perms = set()

    @app.before_request
    def _static_integrity_guard():
        path = request.path
        if path == "/":
            rel = "index.html"
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
        else:
            return None
        if not protect.check_static(app.static_folder, rel):
            return Response(
                "This application file was modified or is missing. The application is locked against edits; "
                "restore the original program.",
                status=503,
                mimetype="text/plain",
            )
        return None

    @app.teardown_appcontext
    def _teardown(exc):
        conn = g.pop("conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @app.route("/")
    def index():
        resp = send_from_directory(app.static_folder, "index.html")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/health")
    def health():
        # Answered without touching the database: the window's watchdog uses it to tell a
        # live service process from a dead one, so a busy or temporarily unavailable data
        # file can never be mistaken for a hung service (which would restart it on a new
        # port and sign the window out).
        return jsonify({"ok": True})

    @app.route("/api/public/config")
    def public_config():
        conn = db.new_conn(db_path)
        try:
            logo_file = get_setting(conn, "logo_file", "")
            bg_file = get_setting(conn, "background_file", "")
            app_name = get_setting(conn, "app_name", "Finished Product Samples Work Flow")
        finally:
            conn.close()
        return jsonify({
            "app_name": app_name,
            "copyright": COPYRIGHT,
            "copyright_name": protect.COPYRIGHT_NAME,
            "copyright_notice": protect.COPYRIGHT_NOTICE,
            "copyright_locked": True,
            "version": APP_VERSION,
            "has_custom_logo": bool(logo_file),
            "logo_url": f"/api/branding/logo?v={logo_file or 'default'}",
            "background_url": f"/api/branding/background?v={bg_file}" if bg_file else "",
        })

    @app.route("/api/branding/<kind>")
    def branding(kind):
        conn = db.new_conn(db_path)
        try:
            if kind == "logo":
                f = get_setting(conn, "logo_file", "")
                if f:
                    p = os.path.join(data_dir, "uploads", "branding", os.path.basename(f))
                    if os.path.exists(p):
                        return send_file(p, max_age=3600)
                if not protect.check_static(app.static_folder, "logo.svg"):
                    return Response("This application file was modified or is missing.", status=503, mimetype="text/plain")
                return send_from_directory(app.static_folder, "logo.svg", mimetype="image/svg+xml")
            if kind == "background":
                f = get_setting(conn, "background_file", "")
                if f:
                    p = os.path.join(data_dir, "uploads", "branding", os.path.basename(f))
                    if os.path.exists(p):
                        return send_file(p, max_age=3600)
        finally:
            conn.close()
        return err("Not found", 404)

    @app.route("/api/media/avatar/<name>")
    def avatar_media(name):
        p = os.path.join(data_dir, "uploads", "avatars", os.path.basename(name))
        if os.path.exists(p):
            return send_file(p, max_age=3600)
        return err("Not found", 404)

    @app.route("/api/login", methods=["POST"])
    def login():
        data = body()
        username = str(data.get("username") or "").strip()
        password = str(data.get("password") or "")
        if not username or not password:
            return err("Enter your username and password")
        conn = get_conn()
        user = conn.execute("SELECT * FROM users WHERE username=? AND deleted=0", (username,)).fetchone()
        if not user or not db.verify_password(password, user["password_hash"]):
            return err("Incorrect username or password", 401)
        if not user["active"]:
            return err("This account is deactivated. Contact the administrator.", 403)
        with tx(conn):
            conn.execute("UPDATE users SET last_login=? WHERE id=?", (now_str(), user["id"]))
            audit_row(conn, user, "login", "auth", user["id"], f"User signed in: {user['username']}")
        epoch_row = conn.execute("SELECT value FROM settings WHERE key='session_epoch'").fetchone()
        token = create_session(
            user["id"],
            epoch_row["value"] if epoch_row is not None else "",
            user["password_hash"],
        )
        return jsonify({"token": token, "user": _user_payload(conn, user)})

    @app.route("/api/logout", methods=["POST"])
    @auth_required
    def logout():
        drop_session(g.token)
        conn = get_conn()
        with tx(conn):
            audit_row(conn, g.user, "logout", "auth", g.user["id"], f"User signed out: {g.user['username']}")
        return jsonify({"ok": True})

    @app.route("/api/me")
    @auth_required
    def me():
        conn = get_conn()
        return jsonify({"user": _user_payload(conn, g.user)})

    @app.route("/api/meta")
    @auth_required
    def meta():
        conn = get_conn()
        statuses = [dict(r) for r in conn.execute("SELECT * FROM statuses ORDER BY sort, key")]
        stages = [dict(r) for r in conn.execute("SELECT * FROM stages ORDER BY sort, id")]
        types = []
        for t in conn.execute("SELECT * FROM sample_types ORDER BY sort, id"):
            subs = [dict(r) for r in conn.execute(
                "SELECT id, name, active, sort FROM subtypes WHERE type_id=? ORDER BY sort, id", (t["id"],))]
            types.append({"id": t["id"], "name": t["name"], "active": t["active"], "sort": t["sort"], "subtypes": subs})
        custom_cols = []
        for c in conn.execute("SELECT * FROM custom_columns ORDER BY sort, id"):
            d = dict(c)
            d["options"] = json.loads(d.get("options") or "[]")
            custom_cols.append(d)
        transitions = []
        for t in conn.execute(
            "SELECT t.*, st.name AS to_name, st.color AS to_color, sf.name AS from_name"
            " FROM transitions t LEFT JOIN statuses st ON st.key=t.to_status"
            " LEFT JOIN statuses sf ON sf.key=t.from_status ORDER BY t.sort, t.id"
        ):
            transitions.append(dict(t))
        users = []
        for u in conn.execute(
            "SELECT id, username, full_name, avatar_color, avatar_photo FROM users WHERE active=1 AND deleted=0 ORDER BY full_name, username"
        ):
            users.append(dict(u))
        return jsonify({
            "statuses": statuses, "stages": stages, "types": types, "custom_columns": custom_cols,
            "transitions": transitions, "users": users,
            "server_time": now_str(),
        })

    @app.route("/api/audit", methods=["GET"])
    @auth_required
    def audit_list():
        if not has_perm("audit.view"):
            return err("You do not have permission to view the audit trail", 403)
        conn = get_conn()
        where = " WHERE 1=1"
        args = []
        q = (request.args.get("q") or "").strip()
        if q:
            like = f"%{q}%"
            where += " AND (summary LIKE ? OR username LIKE ? OR field LIKE ? OR action LIKE ? OR entity_type LIKE ?)"
            args += [like] * 5
        if request.args.get("action"):
            where += " AND action=?"
            args.append(request.args["action"])
        if request.args.get("username"):
            where += " AND username=?"
            args.append(request.args["username"])
        if request.args.get("entity_type"):
            where += " AND entity_type=?"
            args.append(request.args["entity_type"])
        if request.args.get("date_from"):
            where += " AND ts >= ?"
            args.append(request.args["date_from"] + " 00:00:00")
        if request.args.get("date_to"):
            where += " AND ts <= ?"
            args.append(request.args["date_to"] + " 23:59:59")
        try:
            page = max(1, int(request.args.get("page") or 1))
        except Exception:
            page = 1
        per_page = 100
        total = conn.execute("SELECT COUNT(*) AS c FROM audit_log" + where, args).fetchone()["c"]
        rows = conn.execute(
            "SELECT * FROM audit_log" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
            args + [per_page, (page - 1) * per_page],
        ).fetchall()
        actions = _audit_actions(conn, g.db_path)
        return jsonify({"rows": [dict(r) for r in rows], "total": total, "page": page, "pages": max(1, (total + per_page - 1) // per_page), "actions": actions, "enabled": db.audit_enabled(conn)})

    @app.route("/api/audit/clear", methods=["POST"])
    @perm_required("audit.clear")
    def audit_clear():
        conn = get_conn()
        data = body()
        if str(data.get("confirm") or "").strip().upper() != "CLEAR AUDIT TRAIL":
            return err("Type CLEAR AUDIT TRAIL exactly to confirm clearing the audit trail")
        if not db.verify_password(str(data.get("password") or ""), g.user["password_hash"]):
            return err("Your password is incorrect", 403)
        try:
            with tx(conn):
                n = conn.execute("SELECT COUNT(*) AS c FROM audit_log").fetchone()["c"]
                conn.execute("DELETE FROM audit_log")
                audit_row(conn, g.user, "audit_clear", "audit", 0, f"Audit trail cleared: {n} record(s) removed")
        except Exception as ex:
            return err(f"Could not clear the audit trail: {ex}", 500)
        _audit_actions_cache.pop(g.db_path, None)
        return jsonify({"ok": True, "deleted": n, "message": f"Audit trail cleared: {n} record(s) removed."})

    @app.route("/api/audit/setting", methods=["PUT"])
    @auth_required
    def audit_setting():
        conn = get_conn()
        role = conn.execute("SELECT is_admin FROM roles WHERE id=?", (g.user["role_id"],)).fetchone()
        if not role or not role["is_admin"]:
            return err("Only an administrator can enable or disable the audit trail", 403)
        data = body()
        raw = data.get("enabled")
        enabled = raw is True or (isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw == 1) or str(raw).strip().lower() in ("1", "true", "yes", "on")
        with tx(conn):
            was = db.audit_enabled(conn)
            if enabled:
                set_setting(conn, "audit_enabled", "1")
                if not was:
                    audit_row(conn, g.user, "audit_toggle", "settings", 0, "Audit trail enabled by administrator")
            else:
                if was:
                    audit_row(conn, g.user, "audit_toggle", "settings", 0, "Audit trail disabled by administrator")
                set_setting(conn, "audit_enabled", "0")
        _audit_actions_cache.pop(g.db_path, None)
        if enabled:
            msg = "Audit trail enabled: new actions will now be recorded." if not was else "Audit trail is already enabled."
        else:
            msg = "Audit trail disabled: new actions are no longer recorded." if was else "Audit trail is already disabled."
        return jsonify({"ok": True, "enabled": enabled, "message": msg})

    @app.errorhandler(413)
    def too_large(_e):
        return err("The uploaded file is too large (maximum total size 250 MB)", 413)

    @app.errorhandler(404)
    def not_found(_e):
        if request.path.startswith("/api/"):
            return err("Not found", 404)
        return "Not found", 404

    def _log_server_error(e):
        orig = getattr(e, "original_exception", None)
        try:
            target = os.path.join(g.get("data_dir") or app.config["DATA_DIR"], "fpwf_error.log")
            with open(target, "a", encoding="utf-8") as fh:
                fh.write("\n---- " + time.strftime("%Y-%m-%d %H:%M:%S") + " (server 500, pid %d) ----\n" % os.getpid())
                fh.write("%s %s\n" % (request.method, request.path))
                if orig is not None:
                    fh.write("".join(traceback.format_exception(type(orig), orig, orig.__traceback__)))
                else:
                    fh.write(str(e) + "\n")
        except Exception:
            pass
        return orig

    @app.errorhandler(500)
    def server_error(e):
        orig = _log_server_error(e)
        if orig is not None and db.is_corruption_error(orig):
            # A shared WAL index (-shm) that got out of step with the -wal file makes every
            # query fail with "database disk image is malformed" until it is rebuilt. Rebuild
            # it right away so the very next request reads a consistent view of the data.
            db.heal_wal_index(g.get("db_path") or db_path)
            return err("The data files were being refreshed and are ready again. Please try again.", 500)
        if orig is not None and db.is_transient_error(orig):
            return err("The system is busy right now. Please try again in a moment.", 500)
        return err(f"Unexpected server error: {orig if orig is not None else e}", 500)

    app.register_blueprint(samples_mod.samples_bp)
    app.register_blueprint(chat_mod.chat_bp)
    app.register_blueprint(reports_mod.reports_bp)
    app.register_blueprint(admin_mod.admin_bp)
    app.register_blueprint(validation_mod.validation_bp)
    return app
