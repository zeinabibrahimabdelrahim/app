from __future__ import annotations

import hashlib
import html
import io
import csv
import json
import posixpath
import secrets
import sqlite3
import stat
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from pathlib import PurePosixPath

from flask import Flask, current_app, g, jsonify, request, send_file, send_from_directory
from PIL import Image, UnidentifiedImageError
from werkzeug.utils import secure_filename

from .backup import create_archive, prune_archives
from .database import check_password, connect, hash_password, initialize, transaction, utc_now
from .protection import APP_NAME, APP_VERSION, COPYRIGHT_NOTICE, LICENSE_NOTICE


ALLOWED_FILES = {
    "coa": {".xlsx", ".xlsm", ".xls", ".csv"},
    "chart": {".pdf"},
    "validation": {".xlsx", ".xlsm", ".xls", ".csv", ".pdf"},
    "branding": {".png", ".jpg", ".jpeg", ".webp"},
    "avatars": {".png", ".jpg", ".jpeg", ".webp"},
}
MAX_UPLOAD = 512 * 1024 * 1024
DEFAULT_PREFERENCES = {
    "sample_columns": ["product", "batch", "sample_date", "stage", "status", "assignee_name", "files"],
    "accent_color": "#18a999",
    "avatar_color": "#d4f1ec",
    "detail_dock": "right",
    "detail_size": 360,
}
BASE_SAMPLE_COLUMNS = {
    "product", "batch", "sample_date", "sample_time", "stage", "sample_type",
    "type_detail", "status", "assignee_name", "comment", "files",
}


def spreadsheet_preview(path: Path) -> dict:
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("This file is too large to preview (8 MB maximum)")
    suffix = path.suffix.lower()
    limited = False
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as stream:
            rows = []
            for index, row in enumerate(csv.reader(stream)):
                if index >= 41:
                    limited = True
                    break
                rows.append(row[:20])
                limited |= len(row) > 20
    elif suffix in {".xlsx", ".xlsm"}:
        with zipfile.ZipFile(path) as workbook:
            infos = workbook.infolist()
            if len(infos) > 1000 or sum(info.file_size for info in infos) > 32 * 1024 * 1024:
                raise ValueError("This workbook is too large to preview safely")
            names = set(workbook.namelist())
            required = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
            if not required.issubset(names):
                raise ValueError("Workbook structure is incomplete")

            def read_xml(name):
                content = workbook.read(name)
                if len(content) > 8 * 1024 * 1024 or b"<!DOCTYPE" in content.upper():
                    raise ValueError("Workbook XML exceeds the preview limits")
                return ET.fromstring(content)

            workbook_xml = read_xml("xl/workbook.xml")
            rels_xml = read_xml("xl/_rels/workbook.xml.rels")
            ns = {
                "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                "officeRel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
                "packageRel": "http://schemas.openxmlformats.org/package/2006/relationships",
            }
            sheet = workbook_xml.find("main:sheets/main:sheet", ns)
            if sheet is None:
                raise ValueError("Workbook contains no worksheets")
            relation_id = sheet.attrib.get(f"{{{ns['officeRel']}}}id")
            relation = next((item for item in rels_xml.findall("packageRel:Relationship", ns)
                             if item.attrib.get("Id") == relation_id), None)
            if relation is None or relation.attrib.get("TargetMode") == "External":
                raise ValueError("First worksheet could not be resolved")
            target = relation.attrib.get("Target", "")
            sheet_name = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
            if sheet_name not in names or sheet_name.startswith("../"):
                raise ValueError("First worksheet path is invalid")

            shared = []
            if "xl/sharedStrings.xml" in names:
                strings_xml = read_xml("xl/sharedStrings.xml")
                shared = ["".join(node.itertext()) for node in strings_xml.findall("main:si", ns)]
            sheet_xml = read_xml(sheet_name)
            rows = []
            for row_index, row in enumerate(sheet_xml.findall(".//main:sheetData/main:row", ns)):
                if row_index >= 41:
                    limited = True
                    break
                values = []
                for cell in row.findall("main:c", ns):
                    reference = cell.attrib.get("r", "")
                    letters = "".join(char for char in reference if char.isalpha()).upper()
                    column_index = 0
                    for letter in letters:
                        column_index = column_index * 26 + ord(letter) - ord("A") + 1
                    column_index = max(1, min(column_index, 20))
                    while len(values) < column_index:
                        values.append("")
                    cell_type = cell.attrib.get("t")
                    if cell_type == "inlineStr":
                        value = "".join(cell.find("main:is", ns).itertext()) if cell.find("main:is", ns) is not None else ""
                    else:
                        value_node = cell.find("main:v", ns)
                        value = value_node.text if value_node is not None and value_node.text is not None else ""
                        if cell_type == "s" and value:
                            try:
                                value = shared[int(value)]
                            except (IndexError, ValueError):
                                value = ""
                    values[column_index - 1] = value
                    if len(values) >= 20:
                        limited = True
                        break
                rows.append(values)
    elif suffix == ".xls":
        raise ValueError("Legacy .xls files cannot be previewed; download and open this file in Excel")
    else:
        raise ValueError("This file type does not support table preview")

    if not rows:
        return {"headers": [], "rows": [], "limited": limited}
    width = max((len(row) for row in rows), default=0)
    headers = [str(value or f"Column {index + 1}") for index, value in enumerate(rows[0] + [""] * (width - len(rows[0])))]
    return {
        "headers": headers[:20],
        "rows": [[str(value) for value in row[:20]] for row in rows[1:41]],
        "limited": limited,
    }


def create_app(database_path: str | Path, data_path: str | Path | None = None) -> Flask:
    data_path = Path(data_path or Path(database_path).parent)
    uploads = data_path / "uploads"
    for folder in ("coa", "chart", "validation", "branding", "avatars", "backups"):
        (uploads / folder).mkdir(parents=True, exist_ok=True)
    initialize(database_path)

    app = Flask(__name__, static_folder="static", static_url_path="/static")
    app.config.update(
        DATABASE=str(database_path), DATA_PATH=str(data_path), UPLOADS=str(uploads),
        MAX_CONTENT_LENGTH=MAX_UPLOAD,
    )

    @app.teardown_appcontext
    def close_db(_error=None):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = connect(current_app.config["DATABASE"])
        return g.db

    def current_user():
        return getattr(g, "user", None)

    def allowed(permission: str) -> bool:
        user = current_user()
        if not user:
            return False
        if user["role"] == "Administrator":
            return True
        role = db().execute("SELECT permissions FROM roles WHERE name=?", (user["role"],)).fetchone()
        grants = set(json.loads(role["permissions"])) if role else set()
        overrides = json.loads(user["overrides"] or "{}")
        if permission in overrides:
            return bool(overrides[permission])
        return "*" in grants or permission in grants or permission.split(".")[0] + ".*" in grants

    def require(permission: str | None = None):
        def decorator(fn):
            @wraps(fn)
            def wrapped(*args, **kwargs):
                if current_user() is None:
                    return jsonify(error="Sign in required"), 401
                if current_user()["must_change_password"] and request.endpoint not in {
                    "change_password", "me", "poll", "logout",
                }:
                    return jsonify(error="Change your temporary password before using the workspace"), 403
                if permission and not allowed(permission):
                    return jsonify(error="Permission denied", permission=permission), 403
                return fn(*args, **kwargs)
            return wrapped
        return decorator

    def setting(key: str, fallback: str = "") -> str:
        row = db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else fallback

    def store_image(upload, folder: str, prefix: str, allowed_formats: set[str]) -> str:
        extension = Path(secure_filename(upload.filename or "")).suffix.lower()
        extensions = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
        image_format = extensions.get(extension)
        if image_format not in allowed_formats:
            raise ValueError("Choose a supported PNG, JPG or WEBP image")
        content = upload.read(8 * 1024 * 1024 + 1)
        if len(content) > 8 * 1024 * 1024:
            raise ValueError("Image files must be 8 MB or smaller")
        try:
            with Image.open(io.BytesIO(content)) as image:
                if image.format != image_format:
                    raise ValueError("The uploaded image format does not match its file extension")
                image.verify()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ValueError("The uploaded file is not a valid supported image") from exc
        filename = f"{prefix}{secrets.token_hex(16)}{extension}"
        destination = Path(current_app.config["UPLOADS"]) / folder / filename
        destination.write_bytes(content)
        return filename

    def changed():
        db().execute(
            "INSERT INTO settings(key,value) VALUES('revision','1') "
            "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1"
        )

    def audit(action: str, entity: str, entity_id="", details=None):
        if setting("audit_enabled", "1") != "1":
            return
        user = current_user()
        db().execute(
            """INSERT INTO audit_events(actor_id,action,entity,entity_id,details,created_at)
               VALUES(?,?,?,?,?,?)""",
            (user["id"] if user else None, action, entity, str(entity_id),
             json.dumps(details or {}, ensure_ascii=False), utc_now()),
        )

    @app.before_request
    def load_session():
        g.user = None
        g.token_hash = None
        if request.path.startswith("/static/") or request.path in ("/", "/api/health", "/api/login"):
            return
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if not token:
            return
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        row = db().execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
               WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
            (token_hash, int(datetime.now(timezone.utc).timestamp())),
        ).fetchone()
        if row:
            g.user = row
            g.token_hash = token_hash

    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "index.html")

    @app.get("/api/health")
    def health():
        return jsonify(status="ok", service="workflow-studio")

    @app.get("/api/about")
    def about():
        return jsonify(name=APP_NAME, version=APP_VERSION, copyright=COPYRIGHT_NOTICE, license=LICENSE_NOTICE)

    @app.get("/api/branding")
    def branding_metadata():
        return jsonify(
            app_name=setting("app_name", APP_NAME),
            logo_available=bool(setting("logo_file")),
            background_available=bool(setting("background_file")),
        )

    @app.get("/api/branding/<kind>")
    def branding_asset(kind):
        key = {"logo": "logo_file", "background": "background_file"}.get(kind)
        filename = setting(key) if key else ""
        path = Path(current_app.config["UPLOADS"]) / "branding" / filename
        if not filename or not path.is_file():
            return jsonify(error="Branding image not found"), 404
        return send_file(path, as_attachment=False, conditional=True)

    @app.post("/api/avatar")
    @require()
    def upload_avatar():
        upload = request.files.get("photo")
        if not upload or not upload.filename:
            return jsonify(error="Choose an avatar image"), 400
        try:
            filename = store_image(upload, "avatars", "avatar_", {"JPEG", "PNG", "WEBP"})
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        row = db().execute(
            "SELECT value FROM user_preferences WHERE user_id=? AND key='avatar_photo'",
            (current_user()["id"],),
        ).fetchone()
        old_filename = json.loads(row["value"]) if row else ""
        with transaction(db()):
            db().execute(
                """INSERT INTO user_preferences(user_id,key,value,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at""",
                (current_user()["id"], "avatar_photo", json.dumps(filename), utc_now()),
            )
            audit("avatar_updated", "user", current_user()["id"])
            changed()
        if old_filename:
            try:
                (Path(current_app.config["UPLOADS"]) / "avatars" / old_filename).unlink(missing_ok=True)
            except OSError:
                app.logger.exception("Unable to remove previous avatar image %s", old_filename)
        return jsonify(ok=True)

    @app.get("/api/avatar")
    @require()
    def get_avatar():
        row = db().execute(
            "SELECT value FROM user_preferences WHERE user_id=? AND key='avatar_photo'",
            (current_user()["id"],),
        ).fetchone()
        filename = json.loads(row["value"]) if row else ""
        path = Path(current_app.config["UPLOADS"]) / "avatars" / filename
        if not filename or not path.is_file():
            return jsonify(error="Avatar image not found"), 404
        return send_file(path, as_attachment=False, conditional=True)

    @app.delete("/api/avatar")
    @require()
    def remove_avatar():
        row = db().execute(
            "SELECT value FROM user_preferences WHERE user_id=? AND key='avatar_photo'",
            (current_user()["id"],),
        ).fetchone()
        filename = json.loads(row["value"]) if row else ""
        with transaction(db()):
            db().execute(
                "DELETE FROM user_preferences WHERE user_id=? AND key='avatar_photo'",
                (current_user()["id"],),
            )
            audit("avatar_removed", "user", current_user()["id"])
            changed()
        if filename:
            try:
                (Path(current_app.config["UPLOADS"]) / "avatars" / filename).unlink(missing_ok=True)
            except OSError:
                app.logger.exception("Unable to remove avatar image %s", filename)
        return jsonify(ok=True)

    @app.post("/api/login")
    def login():
        payload = request.get_json(silent=True) or {}
        username = str(payload.get("username", "")).strip()
        password = str(payload.get("password", ""))
        user = db().execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (username,)).fetchone()
        if not user or not user["active"] or not check_password(password, user["password_hash"]):
            return jsonify(error="Invalid username or password"), 401
        token = secrets.token_urlsafe(36)
        now = int(datetime.now(timezone.utc).timestamp())
        with transaction(db()):
            db().execute(
                "INSERT INTO sessions(token_hash,user_id,created_at,expires_at) VALUES(?,?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), user["id"], now, now + 86400),
            )
            g.user = user
            audit("login", "user", user["id"])
            changed()
        return jsonify(token=token, user=public_user(user), must_change_password=bool(user["must_change_password"]))

    @app.post("/api/logout")
    @require()
    def logout():
        with transaction(db()):
            db().execute("DELETE FROM sessions WHERE token_hash=?", (g.token_hash,))
            audit("logout", "user", current_user()["id"])
            changed()
        return jsonify(ok=True)

    @app.get("/api/me")
    @require()
    def me():
        user = current_user()
        return jsonify(user=public_user(user), permissions=permissions_for(user), app_name=setting("app_name", "Finished Product Workflow Studio"))

    @app.post("/api/password")
    @require()
    def change_password():
        payload = request.get_json(silent=True) or {}
        old, new = str(payload.get("old_password", "")), str(payload.get("new_password", ""))
        user = current_user()
        if not check_password(old, user["password_hash"]):
            return jsonify(error="Current password is incorrect"), 400
        if len(new) < 10:
            return jsonify(error="Use at least 10 characters for the new password"), 400
        with transaction(db()):
            db().execute(
                "UPDATE users SET password_hash=?,must_change_password=0,updated_at=? WHERE id=?",
                (hash_password(new), utc_now(), user["id"]),
            )
            db().execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
            audit("password_changed", "user", user["id"])
            changed()
        return jsonify(ok=True, signed_out=True)

    @app.get("/api/poll")
    @require()
    def poll():
        return jsonify(
            revision=int(setting("revision", "0")),
            audit_enabled=setting("audit_enabled", "1") == "1",
            chat_enabled=setting("chat_enabled", "1") == "1",
            server_time=utc_now(),
            user=public_user(current_user()),
            permissions=permissions_for(current_user()),
        )

    @app.get("/api/preferences")
    @require()
    def get_preferences():
        rows = db().execute("SELECT key,value FROM user_preferences WHERE user_id=?", (current_user()["id"],)).fetchall()
        preferences = DEFAULT_PREFERENCES | {row["key"]: json.loads(row["value"]) for row in rows}
        return jsonify(preferences=preferences)

    @app.put("/api/preferences")
    @require()
    def update_preferences():
        payload = request.get_json(silent=True) or {}
        normalized = {}
        if "sample_columns" in payload:
            columns = payload["sample_columns"]
            if not isinstance(columns, list) or not 1 <= len(columns) <= 40 or any(
                not isinstance(column, str) or len(column) > 160
                or (column not in BASE_SAMPLE_COLUMNS and not column.startswith("custom:"))
                for column in columns
            ):
                return jsonify(error="Choose between 1 and 40 visible sample columns"), 400
            normalized["sample_columns"] = list(dict.fromkeys(columns))
        for key in ("accent_color", "avatar_color"):
            if key in payload:
                color = str(payload[key])
                if len(color) != 7 or not color.startswith("#") or any(c not in "0123456789abcdefABCDEF" for c in color[1:]):
                    return jsonify(error=f"{key.replace('_', ' ').title()} must be a six-digit hex color"), 400
                normalized[key] = color.lower()
        if "detail_dock" in payload:
            dock = str(payload["detail_dock"])
            if dock not in {"right", "bottom"}:
                return jsonify(error="Sample details must be docked right or bottom"), 400
            normalized["detail_dock"] = dock
        if "detail_size" in payload:
            try:
                size = int(payload["detail_size"])
            except (TypeError, ValueError):
                return jsonify(error="Sample details size must be a whole number"), 400
            if not 240 <= size <= 800:
                return jsonify(error="Sample details size must be between 240 and 800 pixels"), 400
            normalized["detail_size"] = size
        with transaction(db()):
            for key, value in normalized.items():
                db().execute(
                    """INSERT INTO user_preferences(user_id,key,value,updated_at) VALUES(?,?,?,?)
                       ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at""",
                    (current_user()["id"], key, json.dumps(value), utc_now()),
                )
            if normalized:
                changed()
        return get_preferences()

    @app.get("/api/workflow")
    @require()
    def public_workflow():
        if not (allowed("samples.view") or allowed("samples.create")):
            return jsonify(error="Permission denied"), 403
        rows = db().execute("SELECT name,color,sort_order FROM workflow_statuses WHERE enabled=1 ORDER BY sort_order,name").fetchall()
        config = {
            "stages": json.loads(setting("workflow_stages", '["Finished product"]')),
            "sample_types": json.loads(setting("workflow_sample_types", "[]")),
            "subtypes": json.loads(setting("workflow_subtypes", "{}")),
            "custom_columns": json.loads(setting("workflow_custom_columns", "[]")),
            "transitions": json.loads(setting("workflow_transitions", "[]")),
        }
        return jsonify(items=[dict(row) for row in rows], config=config)

    @app.get("/api/assignable-users")
    @require("samples.assign")
    def assignable_users():
        rows = db().execute(
            "SELECT id,display_name,role FROM users WHERE active=1 ORDER BY display_name"
        ).fetchall()
        return jsonify(items=[dict(row) for row in rows])

    @app.get("/api/dashboard")
    @require("samples.view")
    def dashboard():
        counts = db().execute(
            "SELECT status,count(*) AS total FROM samples WHERE deleted_at IS NULL GROUP BY status"
        ).fetchall()
        total = db().execute("SELECT count(*) FROM samples WHERE deleted_at IS NULL").fetchone()[0]
        rows = db().execute(
            """SELECT s.*,u.display_name AS assignee_name,c.display_name AS creator_name,
                      (SELECT count(*) FROM attachments a WHERE a.sample_id=s.id AND a.kind='coa') AS coa_count,
                      (SELECT count(*) FROM attachments a WHERE a.sample_id=s.id AND a.kind='chart') AS chart_count
               FROM samples s LEFT JOIN users u ON u.id=s.assignee_id
               JOIN users c ON c.id=s.creator_id WHERE s.deleted_at IS NULL
               ORDER BY s.sample_date DESC,s.id DESC LIMIT 8"""
        ).fetchall()
        return jsonify(total=total, counts={row["status"]: row["total"] for row in counts},
                       recent=[sample_json(row) for row in rows])

    @app.get("/api/samples")
    @require("samples.view")
    def list_samples():
        page = max(1, min(int(request.args.get("page", 1)), 100000))
        limit = max(1, min(int(request.args.get("limit", 100)), 500))
        clauses = ["s.deleted_at IS NULL"]
        params: list[object] = []
        for field in ("product", "batch", "stage", "sample_type"):
            value = request.args.get(field)
            if value:
                clauses.append(f"s.{field} LIKE ?")
                params.append(f"%{value[:120]}%")
        statuses = request.args.getlist("status")
        if len(statuses) == 1 and "," in statuses[0]:
            statuses = statuses[0].split(",")
        statuses = [value.strip()[:60] for value in statuses if value.strip()]
        if statuses:
            clauses.append("s.status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        date_from, date_to = request.args.get("from"), request.args.get("to")
        if date_from:
            clauses.append("s.sample_date>=?")
            params.append(date_from[:20])
        if date_to:
            clauses.append("s.sample_date<=?")
            params.append(date_to[:20])
        where = " AND ".join(clauses)
        total = db().execute(f"SELECT count(*) FROM samples s WHERE {where}", params).fetchone()[0]
        rows = db().execute(
            f"""SELECT s.*,u.display_name AS assignee_name,c.display_name AS creator_name,
                       (SELECT count(*) FROM attachments a WHERE a.sample_id=s.id AND a.kind='coa') AS coa_count,
                       (SELECT count(*) FROM attachments a WHERE a.sample_id=s.id AND a.kind='chart') AS chart_count
                FROM samples s LEFT JOIN users u ON u.id=s.assignee_id
                JOIN users c ON c.id=s.creator_id WHERE {where}
                ORDER BY s.sample_date DESC,s.id DESC LIMIT ? OFFSET ?""",
            (*params, limit, (page - 1) * limit),
        ).fetchall()
        return jsonify(items=[sample_json(row) for row in rows], total=total, page=page, limit=limit)

    @app.post("/api/samples")
    @require("samples.create")
    def create_sample():
        payload = request.get_json(silent=True) or {}
        product, batch = str(payload.get("product", "")).strip(), str(payload.get("batch", "")).strip()
        date = str(payload.get("sample_date", "")).strip()
        if not product or not batch or not date:
            return jsonify(error="Product, batch and date are required"), 400
        if len(product) > 160 or len(batch) > 120 or len(date) > 20:
            return jsonify(error="Product, batch or date exceeds the supported length"), 400
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            return jsonify(error="Sample date must use YYYY-MM-DD"), 400
        if not isinstance(payload.get("custom_fields") or {}, dict):
            return jsonify(error="Custom fields must be an object"), 400
        configured_stages = json.loads(setting("workflow_stages", "[]"))
        configured_types = json.loads(setting("workflow_sample_types", "[]"))
        configured_subtypes = json.loads(setting("workflow_subtypes", "{}"))
        if payload.get("stage") and configured_stages and payload["stage"] not in configured_stages:
            return jsonify(error="Choose a configured sample stage"), 400
        if payload.get("sample_type") and configured_types and payload["sample_type"] not in configured_types:
            return jsonify(error="Choose a configured sample type"), 400
        if payload.get("type_detail") and payload.get("sample_type") in configured_subtypes:
            if payload["type_detail"] not in configured_subtypes[payload["sample_type"]]:
                return jsonify(error="Choose a configured sample type detail"), 400
        configured_columns = json.loads(setting("workflow_custom_columns", "[]"))
        custom_values = payload.get("custom_fields") or {}
        for column in configured_columns:
            value = custom_values.get(column["key"], "")
            if column["required"] and (value is None or value is False or not str(value).strip()):
                return jsonify(error=f"{column['label']} is required"), 400
            if column["type"] == "select" and value and value not in column["options"]:
                return jsonify(error=f"Choose a valid option for {column['label']}"), 400
        try:
            batches = expand_batch(batch)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        if len(batches) > 500:
            return jsonify(error="A single registration is limited to 500 batches"), 400
        now = utc_now()
        created = []
        try:
            with transaction(db()):
                for batch_number in batches:
                    cursor = db().execute(
                        """INSERT INTO samples(product,batch,sample_date,sample_time,stage,sample_type,
                           type_detail,comment,creator_id,custom_fields,created_at,updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (product, batch_number, date, str(payload.get("sample_time", ""))[:10],
                         str(payload.get("stage", ""))[:80], str(payload.get("sample_type", ""))[:80],
                         str(payload.get("type_detail", ""))[:120], str(payload.get("comment", ""))[:4000],
                         current_user()["id"], json.dumps(payload.get("custom_fields") or {}),
                         now, now),
                    )
                    sample_id = cursor.lastrowid
                    created.append(sample_id)
                    db().execute(
                        "INSERT INTO sample_history(sample_id,actor_id,action,details,created_at) VALUES(?,?,?,?,?)",
                        (sample_id, current_user()["id"], "Registered", "{}", now),
                    )
                audit("samples_registered", "sample", ",".join(map(str, created)), {"count": len(created)})
                changed()
        except sqlite3.IntegrityError:
            return jsonify(error="One or more product/batch/stage/sample-type combinations already exist"), 409
        return jsonify(ids=created, created=len(created)), 201

    @app.get("/api/samples/<int:sample_id>")
    @require("samples.view")
    def get_sample(sample_id):
        row = db().execute(
            """SELECT s.*,u.display_name AS assignee_name,c.display_name AS creator_name
               FROM samples s LEFT JOIN users u ON u.id=s.assignee_id
               JOIN users c ON c.id=s.creator_id WHERE s.id=? AND s.deleted_at IS NULL""",
            (sample_id,),
        ).fetchone()
        return (jsonify(sample=sample_json(row)), 200) if row else (jsonify(error="Sample not found"), 404)

    @app.patch("/api/samples/<int:sample_id>")
    @require("samples.edit")
    def update_sample(sample_id):
        payload = request.get_json(silent=True) or {}
        allowed_fields = {
            "product": "product", "batch": "batch", "sample_date": "sample_date",
            "sample_time": "sample_time", "stage": "stage", "sample_type": "sample_type",
            "type_detail": "type_detail", "comment": "comment", "custom_fields": "custom_fields",
        }
        updates = []
        for key, column in allowed_fields.items():
            if key not in payload:
                continue
            value = payload[key]
            if column == "custom_fields" and not isinstance(value, dict):
                return jsonify(error="Custom fields must be an object"), 400
            if column == "sample_date":
                try:
                    datetime.strptime(str(value), "%Y-%m-%d")
                except ValueError:
                    return jsonify(error="Sample date must use YYYY-MM-DD"), 400
            updates.append((column, json.dumps(value or {}) if column == "custom_fields" else str(value)[:4000]))
        if "custom_fields" in payload:
            configured_columns = json.loads(setting("workflow_custom_columns", "[]"))
            for column in configured_columns:
                value = payload["custom_fields"].get(column["key"], "")
                if column["required"] and (value is None or value is False or not str(value).strip()):
                    return jsonify(error=f"{column['label']} is required"), 400
                if column["type"] == "select" and value and value not in column["options"]:
                    return jsonify(error=f"Choose a valid option for {column['label']}"), 400
        if not updates:
            return jsonify(error="No editable fields supplied"), 400
        current = db().execute("SELECT id FROM samples WHERE id=? AND deleted_at IS NULL", (sample_id,)).fetchone()
        if not current:
            return jsonify(error="Sample not found"), 404
        sql_fields = []
        values = []
        for column, value in updates:
            sql_fields.append(f"{column}=?")
            values.append(value)
        values.extend((utc_now(), sample_id))
        with transaction(db()):
            db().execute(f"UPDATE samples SET {','.join(sql_fields)},updated_at=? WHERE id=?", values)
            history(db(), sample_id, "Edited", {"fields": [c for c, _ in updates]})
            audit("sample_edited", "sample", sample_id, {"fields": [c for c, _ in updates]})
            changed()
        return jsonify(ok=True)

    @app.post("/api/samples/<int:sample_id>/status")
    @require("samples.status")
    def set_status(sample_id):
        payload = request.get_json(silent=True) or {}
        status = str(payload.get("status", "")).strip()
        comment = str(payload.get("comment", "")).strip()
        status_row = db().execute("SELECT name FROM workflow_statuses WHERE name=? AND enabled=1", (status,)).fetchone()
        if not status_row:
            return jsonify(error="Unknown or disabled workflow status"), 400
        if status in {"OOS", "Awaiting"} and not comment:
            return jsonify(error="A comment is required for OOS and Awaiting"), 400
        sample = db().execute(
            "SELECT id,status,assignee_id FROM samples WHERE id=? AND deleted_at IS NULL", (sample_id,)
        ).fetchone()
        if not sample:
            return jsonify(error="Sample not found"), 404
        transitions = json.loads(setting("workflow_transitions", "[]"))
        action = None
        if transitions:
            try:
                transition_id = int(payload.get("transition_id"))
            except (TypeError, ValueError):
                transition_id = None
            action = next((item for item in transitions if item["id"] == transition_id), None)
            if not action or action["to_status"] != status or action["from_status"] not in {"*", sample["status"]}:
                return jsonify(error="Choose a configured action for the sample's current status"), 400
            if not allowed(action["permission"]):
                return jsonify(error="Permission denied", permission=action["permission"]), 403
            if action["requires_comment"] and not comment:
                return jsonify(error="This workflow action requires a comment"), 400
            if action["requires_assignee"] and not sample["assignee_id"]:
                return jsonify(error="Assign the sample to an analyst before this action"), 400
            if action["requires_coa"] and not db().execute(
                "SELECT 1 FROM attachments WHERE sample_id=? AND kind='coa' LIMIT 1", (sample_id,)
            ).fetchone():
                return jsonify(error="Attach a COA before this action"), 400
        details = {"status": status, "comment": comment}
        if action:
            details["action"] = action["label"]
            user = current_user()
            if action["records_reviewer"]:
                details["reviewer"] = user["display_name"]
            if action["records_approver"]:
                details["approver"] = user["display_name"]
        with transaction(db()):
            db().execute("UPDATE samples SET status=?,updated_at=? WHERE id=?", (status, utc_now(), sample_id))
            history(db(), sample_id, action["label"] if action else "Status changed", details)
            audit("sample_status_changed", "sample", sample_id, details)
            changed()
        return jsonify(ok=True)

    @app.post("/api/samples/bulk")
    @require("samples.edit")
    def bulk_samples():
        payload = request.get_json(silent=True) or {}
        ids = sorted({int(x) for x in payload.get("ids", []) if str(x).isdigit()})
        if not ids or len(ids) > 500:
            return jsonify(error="Choose between 1 and 500 samples"), 400
        action = payload.get("action")
        if action not in {"comment", "assign", "status", "delete"}:
            return jsonify(error="Unsupported bulk action"), 400
        if action == "assign" and not allowed("samples.assign"):
            return jsonify(error="Permission denied"), 403
        if action == "status" and not allowed("samples.status"):
            return jsonify(error="Permission denied"), 403
        bulk_status_actions = {}
        if action == "status":
            status = str(payload.get("status", ""))
            if not db().execute("SELECT 1 FROM workflow_statuses WHERE name=? AND enabled=1", (status,)).fetchone():
                return jsonify(error="Unknown workflow status"), 400
            comment = str(payload.get("comment", "")).strip()
            if status in {"OOS", "Awaiting"} and not comment:
                return jsonify(error="A comment is required for OOS and Awaiting"), 400
            transitions = json.loads(setting("workflow_transitions", "[]"))
            if transitions:
                placeholders = ",".join("?" for _ in ids)
                sample_rows = db().execute(
                    f"SELECT id,status,assignee_id FROM samples WHERE id IN ({placeholders}) AND deleted_at IS NULL",
                    ids,
                ).fetchall()
                if len(sample_rows) != len(ids):
                    return jsonify(error="One or more selected samples no longer exist"), 404
                for sample in sample_rows:
                    candidates = [
                        item for item in transitions
                        if item["to_status"] == status and item["from_status"] in {"*", sample["status"]}
                    ]
                    transition = candidates[0] if candidates else None
                    if not transition:
                        return jsonify(error=f"No configured action moves a selected sample from {sample['status']} to {status}"), 400
                    if not allowed(transition["permission"]):
                        return jsonify(error="Permission denied", permission=transition["permission"]), 403
                    if transition["requires_comment"] and not comment:
                        return jsonify(error=f"'{transition['label']}' requires a comment"), 400
                    if transition["requires_assignee"] and not sample["assignee_id"]:
                        return jsonify(error=f"Assign sample {sample['id']} before '{transition['label']}'"), 400
                    if transition["requires_coa"] and not db().execute(
                        "SELECT 1 FROM attachments WHERE sample_id=? AND kind='coa' LIMIT 1", (sample["id"],)
                    ).fetchone():
                        return jsonify(error=f"Attach a COA to sample {sample['id']} before '{transition['label']}'"), 400
                    bulk_status_actions[sample["id"]] = transition
        if action == "delete" and not allowed("samples.delete"):
            return jsonify(error="Permission denied"), 403
        assignee_id = payload.get("assignee_id")
        if action == "assign" and assignee_id is not None:
            try:
                assignee_id = int(assignee_id)
            except (TypeError, ValueError):
                return jsonify(error="Invalid analyst account"), 400
            if not db().execute("SELECT 1 FROM users WHERE id=? AND active=1", (assignee_id,)).fetchone():
                return jsonify(error="Analyst account is not active"), 400
        with transaction(db()):
            for sample_id in ids:
                if action == "comment":
                    text = str(payload.get("comment", ""))[:4000]
                    db().execute("UPDATE samples SET comment=?,updated_at=? WHERE id=? AND deleted_at IS NULL", (text, utc_now(), sample_id))
                    history(db(), sample_id, "Comment updated", {"comment": text})
                elif action == "assign" and allowed("samples.assign"):
                    user_id = assignee_id
                    db().execute("UPDATE samples SET assignee_id=?,updated_at=? WHERE id=? AND deleted_at IS NULL", (user_id, utc_now(), sample_id))
                    history(db(), sample_id, "Analyst assigned", {"assignee_id": user_id})
                elif action == "status" and allowed("samples.status"):
                    status = str(payload.get("status", ""))
                    transition = bulk_status_actions.get(sample_id)
                    details = {"status": status, "comment": str(payload.get("comment", ""))[:4000]}
                    if transition:
                        details["action"] = transition["label"]
                        if transition["records_reviewer"]:
                            details["reviewer"] = current_user()["display_name"]
                        if transition["records_approver"]:
                            details["approver"] = current_user()["display_name"]
                    db().execute("UPDATE samples SET status=?,updated_at=? WHERE id=? AND deleted_at IS NULL", (status, utc_now(), sample_id))
                    history(db(), sample_id, transition["label"] if transition else "Status changed", details)
                elif action == "delete":
                    db().execute("UPDATE samples SET deleted_at=?,updated_at=? WHERE id=? AND deleted_at IS NULL", (utc_now(), utc_now(), sample_id))
                    history(db(), sample_id, "Moved to recycle bin", {})
                else:
                    return jsonify(error="Unsupported or unauthorized bulk action"), 400
            audit("samples_bulk_action", "sample", ",".join(map(str, ids)), {"action": action})
            changed()
        return jsonify(ok=True, count=len(ids))

    @app.get("/api/samples/<int:sample_id>/history")
    @require("samples.view")
    def sample_history(sample_id):
        rows = db().execute(
            """SELECT h.*,u.display_name FROM sample_history h LEFT JOIN users u ON u.id=h.actor_id
               WHERE h.sample_id=? ORDER BY h.id DESC LIMIT 500""", (sample_id,)
        ).fetchall()
        return jsonify(items=[dict(r) | {"details": json.loads(r["details"])} for r in rows])

    @app.get("/api/recycle-bin")
    @require("samples.view")
    def recycle_bin():
        rows = db().execute("SELECT id,product,batch,status,deleted_at FROM samples WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC LIMIT 500").fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.post("/api/recycle-bin/<int:sample_id>/restore")
    @require("samples.edit")
    def restore_sample(sample_id):
        with transaction(db()):
            cursor = db().execute("UPDATE samples SET deleted_at=NULL,updated_at=? WHERE id=? AND deleted_at IS NOT NULL", (utc_now(), sample_id))
            if not cursor.rowcount:
                return jsonify(error="Deleted sample not found"), 404
            history(db(), sample_id, "Restored from recycle bin", {})
            audit("sample_restored", "sample", sample_id)
            changed()
        return jsonify(ok=True)

    @app.delete("/api/recycle-bin/<int:sample_id>")
    @require("samples.delete")
    def purge_sample(sample_id):
        row = db().execute("SELECT id FROM samples WHERE id=? AND deleted_at IS NOT NULL", (sample_id,)).fetchone()
        if not row:
            return jsonify(error="Deleted sample not found"), 404
        with transaction(db()):
            db().execute("DELETE FROM attachments WHERE sample_id=?", (sample_id,))
            db().execute("DELETE FROM sample_history WHERE sample_id=?", (sample_id,))
            db().execute("DELETE FROM samples WHERE id=?", (sample_id,))
            audit("sample_permanently_deleted", "sample", sample_id)
            changed()
        return jsonify(ok=True)

    @app.get("/api/files/<kind>/<int:sample_id>")
    @require("files.view")
    def list_sample_files(kind, sample_id):
        if kind not in ("coa", "chart"):
            return jsonify(error="Unknown file category"), 404
        rows = db().execute(
            "SELECT id,filename,uploaded_by,created_at FROM attachments WHERE sample_id=? AND kind=? ORDER BY id DESC",
            (sample_id, kind),
        ).fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.post("/api/files/<kind>/<int:sample_id>")
    @require("files.upload")
    def upload_sample_file(kind, sample_id):
        if kind not in ("coa", "chart"):
            return jsonify(error="Unknown file category"), 404
        upload = request.files.get("file")
        if not upload or not upload.filename:
            return jsonify(error="Choose a file"), 400
        filename = secure_filename(upload.filename)
        if Path(filename).suffix.lower() not in ALLOWED_FILES[kind]:
            return jsonify(error="File type is not allowed"), 400
        if not db().execute("SELECT 1 FROM samples WHERE id=? AND deleted_at IS NULL", (sample_id,)).fetchone():
            return jsonify(error="Sample not found"), 404
        stored = secrets.token_hex(20) + Path(filename).suffix.lower()
        target = Path(current_app.config["UPLOADS"]) / kind / stored
        upload.save(target)
        try:
            with transaction(db()):
                db().execute(
                    "INSERT INTO attachments(sample_id,kind,filename,stored_name,uploaded_by,created_at) VALUES(?,?,?,?,?,?)",
                    (sample_id, kind, filename, stored, current_user()["id"], utc_now()),
                )
                history(db(), sample_id, "File uploaded", {"kind": kind, "filename": filename})
                audit("file_uploaded", "sample", sample_id, {"kind": kind, "filename": filename})
                changed()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return jsonify(ok=True), 201

    @app.put("/api/files/<int:file_id>")
    @require("files.upload")
    def replace_sample_file(file_id):
        row = db().execute("SELECT * FROM attachments WHERE id=?", (file_id,)).fetchone()
        upload = request.files.get("file")
        if not row or not upload or not upload.filename:
            return jsonify(error="File or attachment record not found"), 404
        filename = secure_filename(upload.filename)
        if Path(filename).suffix.lower() not in ALLOWED_FILES[row["kind"]]:
            return jsonify(error="File type is not allowed"), 400
        stored = secrets.token_hex(20) + Path(filename).suffix.lower()
        target = Path(current_app.config["UPLOADS"]) / row["kind"] / stored
        upload.save(target)
        try:
            with transaction(db()):
                db().execute(
                    "UPDATE attachments SET filename=?,stored_name=?,uploaded_by=?,created_at=? WHERE id=?",
                    (filename, stored, current_user()["id"], utc_now(), file_id),
                )
                history(db(), row["sample_id"], "File replaced", {"kind": row["kind"], "filename": filename})
                audit("file_replaced", "sample", row["sample_id"], {"kind": row["kind"], "filename": filename})
                changed()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        (Path(current_app.config["UPLOADS"]) / row["kind"] / row["stored_name"]).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.get("/api/files/download/<int:file_id>")
    @require("files.download")
    def download_sample_file(file_id):
        row = db().execute("SELECT * FROM attachments WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        return send_from_directory(Path(current_app.config["UPLOADS"]) / row["kind"], row["stored_name"], download_name=row["filename"], as_attachment=True)

    @app.get("/api/files/preview/<int:file_id>")
    @require("files.download")
    def preview_sample_file(file_id):
        row = db().execute("SELECT * FROM attachments WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        path = Path(current_app.config["UPLOADS"]) / row["kind"] / row["stored_name"]
        if row["kind"] == "chart" and Path(row["filename"]).suffix.lower() == ".pdf":
            return send_file(path, mimetype="application/pdf", download_name=row["filename"], as_attachment=False)
        if row["kind"] != "coa":
            return jsonify(error="Preview is not available for this attachment"), 415
        try:
            preview = spreadsheet_preview(path)
        except (ValueError, zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "This is not a valid Excel workbook"
            return jsonify(error=message), 415
        return jsonify(filename=row["filename"], preview_type="table", **preview)

    @app.delete("/api/files/<int:file_id>")
    @require("files.delete")
    def delete_sample_file(file_id):
        row = db().execute("SELECT * FROM attachments WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        with transaction(db()):
            db().execute("DELETE FROM attachments WHERE id=?", (file_id,))
            history(db(), row["sample_id"], "File deleted", {"kind": row["kind"], "filename": row["filename"]})
            audit("file_deleted", "sample", row["sample_id"], {"filename": row["filename"]})
            changed()
        try:
            (Path(current_app.config["UPLOADS"]) / row["kind"] / row["stored_name"]).unlink(missing_ok=True)
        except OSError:
            app.logger.exception("Unable to remove uploaded file %s", row["stored_name"])
        return jsonify(ok=True)

    @app.get("/api/validation/products")
    @require("validation.view")
    def validation_products():
        search = request.args.get("q", "")[:120]
        rows = db().execute(
            """SELECT p.*,count(f.id) AS file_count FROM validation_products p
               LEFT JOIN validation_files f ON f.product_id=p.id
               WHERE (?='' OR p.name LIKE ? OR EXISTS (
                 SELECT 1 FROM validation_files vf WHERE vf.product_id=p.id AND vf.filename LIKE ?
               ))
               GROUP BY p.id ORDER BY p.name COLLATE NOCASE""",
            (search, f"%{search}%", f"%{search}%"),
        ).fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.post("/api/validation/products")
    @require("validation.upload")
    def add_validation_product():
        name = str((request.get_json(silent=True) or {}).get("name", "")).strip()
        if not name or len(name) > 160:
            return jsonify(error="Product name must be 1-160 characters"), 400
        try:
            with transaction(db()):
                cursor = db().execute(
                    "INSERT INTO validation_products(name,created_by,created_at) VALUES(?,?,?)",
                    (name, current_user()["id"], utc_now()),
                )
                audit("validation_product_added", "validation_product", cursor.lastrowid, {"name": name})
                changed()
            return jsonify(id=cursor.lastrowid, name=name), 201
        except sqlite3.IntegrityError:
            return jsonify(error="That validation product already exists"), 409

    @app.patch("/api/validation/products/<int:product_id>")
    @require("validation.upload")
    def rename_validation_product(product_id):
        name = str((request.get_json(silent=True) or {}).get("name", "")).strip()
        try:
            with transaction(db()):
                cursor = db().execute("UPDATE validation_products SET name=? WHERE id=?", (name, product_id))
                if not cursor.rowcount:
                    return jsonify(error="Product not found"), 404
                audit("validation_product_renamed", "validation_product", product_id, {"name": name})
                changed()
            return jsonify(ok=True)
        except sqlite3.IntegrityError:
            return jsonify(error="That validation product already exists"), 409

    @app.delete("/api/validation/products/<int:product_id>")
    @require("validation.delete")
    def delete_validation_product(product_id):
        rows = db().execute("SELECT stored_name FROM validation_files WHERE product_id=?", (product_id,)).fetchall()
        with transaction(db()):
            cursor = db().execute("DELETE FROM validation_products WHERE id=?", (product_id,))
            if not cursor.rowcount:
                return jsonify(error="Product not found"), 404
            audit("validation_product_deleted", "validation_product", product_id)
            changed()
        for row in rows:
            (Path(current_app.config["UPLOADS"]) / "validation" / row["stored_name"]).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.get("/api/validation/products/<int:product_id>/files")
    @require("validation.view")
    def validation_files(product_id):
        rows = db().execute("SELECT id,filename,created_at FROM validation_files WHERE product_id=? ORDER BY id DESC", (product_id,)).fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.post("/api/validation/products/<int:product_id>/files")
    @require("validation.upload")
    def upload_validation_file(product_id):
        if not db().execute("SELECT 1 FROM validation_products WHERE id=?", (product_id,)).fetchone():
            return jsonify(error="Product not found"), 404
        uploads = request.files.getlist("files") or [request.files.get("file")]
        selected = []
        for upload in uploads:
            if not upload or not upload.filename:
                continue
            filename = secure_filename(upload.filename)
            if Path(filename).suffix.lower() not in ALLOWED_FILES["validation"]:
                return jsonify(error=f"Unsupported file type: {filename}"), 400
            selected.append((upload, filename))
        if not selected:
            return jsonify(error="Choose at least one file"), 400
        added = []
        for upload, filename in selected:
            stored = secrets.token_hex(20) + Path(filename).suffix.lower()
            upload.save(Path(current_app.config["UPLOADS"]) / "validation" / stored)
            added.append((filename, stored))
        with transaction(db()):
            for filename, stored in added:
                db().execute(
                    "INSERT INTO validation_files(product_id,filename,stored_name,uploaded_by,created_at) VALUES(?,?,?,?,?)",
                    (product_id, filename, stored, current_user()["id"], utc_now()),
                )
            audit("validation_files_uploaded", "validation_product", product_id, {"count": len(added)})
            changed()
        return jsonify(ok=True, count=len(added)), 201

    @app.get("/api/validation/files/<int:file_id>")
    @require("validation.download")
    def download_validation_file(file_id):
        row = db().execute("SELECT * FROM validation_files WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        return send_from_directory(Path(current_app.config["UPLOADS"]) / "validation", row["stored_name"], download_name=row["filename"], as_attachment=True)

    @app.get("/api/validation/files/<int:file_id>/preview")
    @require("validation.download")
    def preview_validation_file(file_id):
        row = db().execute("SELECT * FROM validation_files WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        path = Path(current_app.config["UPLOADS"]) / "validation" / row["stored_name"]
        if Path(row["filename"]).suffix.lower() == ".pdf":
            return send_file(path, mimetype="application/pdf", download_name=row["filename"], as_attachment=False)
        try:
            preview = spreadsheet_preview(path)
        except (ValueError, zipfile.BadZipFile, ET.ParseError, KeyError, OSError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "This is not a valid Excel workbook"
            return jsonify(error=message), 415
        return jsonify(filename=row["filename"], preview_type="table", **preview)

    @app.put("/api/validation/files/<int:file_id>")
    @require("validation.replace")
    def replace_validation_file(file_id):
        upload = request.files.get("file")
        row = db().execute("SELECT * FROM validation_files WHERE id=?", (file_id,)).fetchone()
        if not row or not upload or not upload.filename:
            return jsonify(error="File or validation record not found"), 404
        filename = secure_filename(upload.filename)
        if Path(filename).suffix.lower() not in ALLOWED_FILES["validation"]:
            return jsonify(error="File type is not allowed"), 400
        stored = secrets.token_hex(20) + Path(filename).suffix.lower()
        upload.save(Path(current_app.config["UPLOADS"]) / "validation" / stored)
        with transaction(db()):
            db().execute("UPDATE validation_files SET filename=?,stored_name=?,uploaded_by=?,created_at=? WHERE id=?",
                         (filename, stored, current_user()["id"], utc_now(), file_id))
            audit("validation_file_replaced", "validation_file", file_id, {"filename": filename})
            changed()
        (Path(current_app.config["UPLOADS"]) / "validation" / row["stored_name"]).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.delete("/api/validation/files/<int:file_id>")
    @require("validation.delete")
    def delete_validation_file(file_id):
        row = db().execute("SELECT * FROM validation_files WHERE id=?", (file_id,)).fetchone()
        if not row:
            return jsonify(error="File not found"), 404
        with transaction(db()):
            db().execute("DELETE FROM validation_files WHERE id=?", (file_id,))
            audit("validation_file_deleted", "validation_file", file_id, {"filename": row["filename"]})
            changed()
        (Path(current_app.config["UPLOADS"]) / "validation" / row["stored_name"]).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.get("/api/chat/users")
    @require("chat.use")
    def chat_users():
        if setting("chat_enabled", "1") != "1":
            return jsonify(error="Chat is disabled"), 403
        return jsonify(items=[dict(r) for r in db().execute(
            "SELECT id,username,display_name,role FROM users WHERE active=1 AND id<>? ORDER BY display_name",
            (current_user()["id"],),
        ).fetchall()])

    @app.get("/api/chat/messages")
    @require("chat.use")
    def chat_messages():
        if setting("chat_enabled", "1") != "1":
            return jsonify(error="Chat is disabled"), 403
        recipient = request.args.get("recipient", "general")
        if recipient == "general":
            if not allowed("chat.general"):
                return jsonify(error="Permission denied"), 403
            rows = db().execute(
                """SELECT m.id,m.body,m.created_at,m.sender_id,u.display_name AS sender_name
                   FROM messages m JOIN users u ON u.id=m.sender_id
                   WHERE m.recipient_id IS NULL AND m.deleted_at IS NULL ORDER BY m.id DESC LIMIT 200"""
            ).fetchall()
        else:
            if not allowed("chat.private"):
                return jsonify(error="Permission denied"), 403
            try:
                other = int(recipient)
            except ValueError:
                return jsonify(error="Invalid chat recipient"), 400
            rows = db().execute(
                """SELECT m.id,m.body,m.created_at,m.sender_id,u.display_name AS sender_name
                   FROM messages m JOIN users u ON u.id=m.sender_id
                   WHERE m.deleted_at IS NULL AND
                     ((m.sender_id=? AND m.recipient_id=?) OR (m.sender_id=? AND m.recipient_id=?))
                   ORDER BY m.id DESC LIMIT 200""",
                (current_user()["id"], other, other, current_user()["id"]),
            ).fetchall()
        return jsonify(items=[dict(r) for r in reversed(rows)])

    @app.get("/api/chat/unread")
    @require("chat.use")
    def chat_unread():
        if setting("chat_enabled", "1") != "1":
            return jsonify(count=0, general=0, direct=0, by_user={})
        user_id = current_user()["id"]
        general_read = db().execute(
            "SELECT last_message_id FROM chat_reads WHERE user_id=? AND room='general'", (user_id,)
        ).fetchone()
        general_after = general_read["last_message_id"] if general_read else 0
        general = db().execute(
            "SELECT count(*) FROM messages WHERE recipient_id IS NULL AND sender_id<>? AND deleted_at IS NULL AND id>?",
            (user_id, general_after),
        ).fetchone()[0] if allowed("chat.general") else 0
        direct_rows = db().execute(
            """SELECT sender_id,count(*) AS total FROM messages
               WHERE recipient_id=? AND sender_id<>? AND deleted_at IS NULL
                 AND id>coalesce((SELECT last_message_id FROM chat_reads
                                  WHERE user_id=? AND room=CAST(messages.sender_id AS TEXT)),0)
               GROUP BY sender_id""",
            (user_id, user_id, user_id),
        ).fetchall() if allowed("chat.private") else []
        by_user = {str(row["sender_id"]): row["total"] for row in direct_rows}
        direct = sum(by_user.values())
        return jsonify(count=general + direct, general=general, direct=direct, by_user=by_user)

    @app.post("/api/chat/read")
    @require("chat.use")
    def mark_chat_read():
        payload = request.get_json(silent=True) or {}
        room = str(payload.get("room", "general"))
        if room != "general" and (not room.isdigit() or not allowed("chat.private")):
            return jsonify(error="Invalid chat room"), 400
        if room == "general" and not allowed("chat.general"):
            return jsonify(error="Permission denied"), 403
        latest = db().execute(
            """SELECT coalesce(max(id),0) FROM messages
               WHERE deleted_at IS NULL AND
                 ((?='general' AND recipient_id IS NULL) OR
                  (?<>'general' AND ((sender_id=? AND recipient_id=?) OR (sender_id=? AND recipient_id=?))))""",
            (room, room, current_user()["id"], int(room) if room.isdigit() else -1,
             int(room) if room.isdigit() else -1, current_user()["id"]),
        ).fetchone()[0]
        with transaction(db()):
            db().execute(
                """INSERT INTO chat_reads(user_id,room,last_message_id,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(user_id,room) DO UPDATE SET
                   last_message_id=max(last_message_id,excluded.last_message_id),updated_at=excluded.updated_at""",
                (current_user()["id"], room, latest, utc_now()),
            )
        return jsonify(ok=True)

    @app.post("/api/chat/messages")
    @require("chat.use")
    def send_chat_message():
        if setting("chat_enabled", "1") != "1":
            return jsonify(error="Chat is disabled"), 403
        payload = request.get_json(silent=True) or {}
        body = str(payload.get("body", "")).strip()
        if not body or len(body) > 4000:
            return jsonify(error="Message must be 1-4000 characters"), 400
        recipient = payload.get("recipient")
        recipient_id = None
        if recipient not in (None, "", "general"):
            if not allowed("chat.private"):
                return jsonify(error="Permission denied"), 403
            try:
                recipient_id = int(recipient)
            except (TypeError, ValueError):
                return jsonify(error="Invalid recipient"), 400
            if not db().execute("SELECT 1 FROM users WHERE id=? AND active=1", (recipient_id,)).fetchone():
                return jsonify(error="Recipient not found"), 404
        elif not allowed("chat.general"):
            return jsonify(error="Permission denied"), 403
        with transaction(db()):
            cursor = db().execute(
                "INSERT INTO messages(sender_id,recipient_id,body,created_at) VALUES(?,?,?,?)",
                (current_user()["id"], recipient_id, body, utc_now()),
            )
            audit("chat_message_sent", "message", cursor.lastrowid)
            changed()
        return jsonify(id=cursor.lastrowid), 201

    @app.delete("/api/chat/messages/<int:message_id>")
    @require("chat.use")
    def delete_chat_message(message_id):
        row = db().execute("SELECT sender_id FROM messages WHERE id=? AND deleted_at IS NULL", (message_id,)).fetchone()
        if not row:
            return jsonify(error="Message not found"), 404
        if row["sender_id"] != current_user()["id"] and not allowed("chat.moderate"):
            return jsonify(error="Permission denied"), 403
        with transaction(db()):
            db().execute("UPDATE messages SET deleted_at=? WHERE id=?", (utc_now(), message_id))
            audit("chat_message_deleted", "message", message_id)
            changed()
        return jsonify(ok=True)

    @app.get("/api/reports/templates")
    @require("reports.view")
    def report_templates():
        rows = db().execute("SELECT id,name,config,updated_at FROM report_templates ORDER BY name").fetchall()
        return jsonify(items=[dict(r) | {"config": json.loads(r["config"])} for r in rows])

    @app.post("/api/reports/templates")
    @require("reports.view")
    def save_report_template():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 120:
            return jsonify(error="Template name must be 1-120 characters"), 400
        config = payload.get("config") or {}
        if not isinstance(config, dict):
            return jsonify(error="Template configuration must be an object"), 400
        if config.get("paper_size", "A4") not in {"A4", "Letter", "Legal"}:
            return jsonify(error="Unsupported report paper size"), 400
        if config.get("orientation", "landscape") not in {"landscape", "portrait"}:
            return jsonify(error="Unsupported report orientation"), 400
        columns = config.get("columns", [])
        if not isinstance(columns, list) or len(columns) > 30 or any(not isinstance(item, str) for item in columns):
            return jsonify(error="Report columns must be a list of supported column names"), 400
        if any(len(str(config.get(key, ""))) > 300 for key in ("header", "footer", "title")):
            return jsonify(error="Report heading or footer is too long"), 400
        with transaction(db()):
            db().execute(
                """INSERT INTO report_templates(name,config,created_by,updated_at) VALUES(?,?,?,?)
                   ON CONFLICT(name) DO UPDATE SET config=excluded.config,updated_at=excluded.updated_at""",
                (name, json.dumps(config), current_user()["id"], utc_now()),
            )
            audit("report_template_saved", "report_template", name)
            changed()
        return jsonify(ok=True)

    @app.post("/api/reports/pdf")
    @require("reports.export")
    def export_report():
        payload = request.get_json(silent=True) or {}
        ids = payload.get("ids")
        if ids:
            safe_ids = [int(x) for x in ids if str(x).isdigit()][:5000]
            if not safe_ids:
                return jsonify(error="No valid sample IDs supplied"), 400
            marks = ",".join("?" for _ in safe_ids)
            rows = db().execute(f"SELECT * FROM samples WHERE id IN ({marks}) AND deleted_at IS NULL ORDER BY sample_date DESC,id DESC", safe_ids).fetchall()
        else:
            rows = db().execute("SELECT * FROM samples WHERE deleted_at IS NULL ORDER BY sample_date DESC,id DESC LIMIT 500").fetchall()
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape, portrait, LETTER, legal
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image as ReportImage
            buffer = io.BytesIO()
            template = None
            if payload.get("template_id"):
                template = db().execute("SELECT config FROM report_templates WHERE id=?", (payload["template_id"],)).fetchone()
            config = json.loads(template["config"]) if template else {}
            paper = {"A4": A4, "Letter": LETTER, "Legal": legal}.get(config.get("paper_size"), A4)
            page_size = landscape(paper) if config.get("orientation", "landscape") == "landscape" else portrait(paper)
            doc = SimpleDocTemplate(buffer, pagesize=page_size, title=config.get("title") or "Finished Product Workflow Report")
            styles = getSampleStyleSheet()
            title = str(config.get("title") or "Finished Product Workflow Report")[:160]
            story = []
            available = {
                "product": "Product", "batch": "Batch", "sample_date": "Date",
                "sample_time": "Time", "stage": "Stage", "sample_type": "Sample type",
                "type_detail": "Type detail", "status": "Status", "comment": "Comment",
            }
            columns = [c for c in config.get("columns", available) if c in available]
            if not columns:
                columns = list(available)
            logo_filename = setting("logo_file")
            logo_path = Path(current_app.config["UPLOADS"]) / "branding" / logo_filename
            if config.get("include_logo", True) and logo_filename and logo_path.is_file():
                logo = ReportImage(str(logo_path), width=110, height=46, kind="proportional")
                logo.hAlign = "LEFT"
                story.extend([logo, Spacer(1, 8)])
            story.extend([Paragraph(html.escape(title), styles["Title"]), Spacer(1, 12)])
            if config.get("header"):
                story.extend([Paragraph(html.escape(str(config["header"])[:300]), styles["Normal"]), Spacer(1, 5)])
            data = [[available[c] for c in columns]]
            data.extend([[str(r[c])[:160] for c in columns] for r in rows])
            table = Table(data, repeatRows=1)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12253f")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("GRID", (0, 0), (-1, -1), 0.35, colors.HexColor("#cbd5e1")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f1f5f9")]),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story.append(table)
            def draw_footer(canvas, _doc):
                canvas.saveState()
                canvas.setFont("Helvetica", 7)
                canvas.setFillColor(colors.HexColor("#475569"))
                custom_footer = str(config.get("footer", "")).strip()[:250]
                footer = f"{custom_footer}  ·  " if custom_footer else ""
                canvas.drawString(_doc.leftMargin, 18, f"{footer}{COPYRIGHT_NOTICE}  ·  Version {APP_VERSION}")
                canvas.restoreState()
            doc.build(story, onFirstPage=draw_footer, onLaterPages=draw_footer)
            buffer.seek(0)
            audit("report_exported", "report", "", {"count": len(rows)})
            changed()
            return send_file(buffer, mimetype="application/pdf", as_attachment=True, download_name="workflow-report.pdf")
        except ImportError:
            app.logger.exception("PDF library is unavailable")
            return jsonify(error="PDF export is unavailable in this build"), 503

    @app.get("/api/audit")
    @require("audit.view")
    def audit_log():
        page = max(1, min(int(request.args.get("page", 1)), 100000))
        search = request.args.get("q", "")[:120]
        action = request.args.get("action", "")[:100]
        entity = request.args.get("entity", "")[:100]
        actor = request.args.get("actor", "")[:100]
        date_from = request.args.get("from", "")[:10]
        date_to = request.args.get("to", "")[:10]
        rows = db().execute(
            """SELECT a.*,u.display_name FROM audit_events a LEFT JOIN users u ON u.id=a.actor_id
               WHERE (?='' OR a.action LIKE ? OR a.entity LIKE ? OR a.details LIKE ? OR u.display_name LIKE ?)
                 AND (?='' OR a.action LIKE ?) AND (?='' OR a.entity LIKE ?)
                 AND (?='' OR u.display_name LIKE ?)
                 AND (?='' OR substr(a.created_at,1,10)>=?)
                 AND (?='' OR substr(a.created_at,1,10)<=?)
               ORDER BY a.id DESC LIMIT 200 OFFSET ?""",
            (
                search, f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%",
                action, f"%{action}%", entity, f"%{entity}%", actor, f"%{actor}%",
                date_from, date_from, date_to, date_to, (page - 1) * 200,
            ),
        ).fetchall()
        return jsonify(items=[dict(r) | {"details": json.loads(r["details"])} for r in rows], page=page,
                       audit_enabled=setting("audit_enabled", "1") == "1")

    @app.post("/api/admin/audit")
    @require("audit.manage")
    def set_audit_enabled():
        enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
        with transaction(db()):
            db().execute("UPDATE settings SET value=? WHERE key='audit_enabled'", ("1" if enabled else "0",))
            audit("audit_recording_changed", "settings", "audit", {"enabled": enabled})
            changed()
        return jsonify(enabled=enabled)

    @app.post("/api/admin/audit/clear")
    @require("audit.clear")
    def clear_audit():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirmation") != "CLEAR AUDIT TRAIL" or not check_password(str(payload.get("password", "")), current_user()["password_hash"]):
            return jsonify(error="Confirmation phrase or password is incorrect"), 400
        with transaction(db()):
            db().execute("DELETE FROM audit_events")
            db().execute("DELETE FROM sample_history")
            changed()
            audit("audit_cleared", "audit", "all")
        return jsonify(ok=True)

    @app.get("/api/admin/users")
    @require("users.manage")
    def users():
        rows = db().execute("SELECT id,username,display_name,role,active,overrides,created_at FROM users ORDER BY username").fetchall()
        return jsonify(items=[dict(r) | {"overrides": json.loads(r["overrides"])} for r in rows])

    @app.post("/api/admin/users")
    @require("users.manage")
    def create_user():
        payload = request.get_json(silent=True) or {}
        username = str(payload.get("username", "")).strip()
        display = str(payload.get("display_name", username)).strip()
        password = str(payload.get("password", ""))
        role = str(payload.get("role", "Receiving Analyst"))
        if len(username) < 3 or len(password) < 10 or not db().execute("SELECT 1 FROM roles WHERE name=?", (role,)).fetchone():
            return jsonify(error="Use a 3+ character username, 10+ character password and an existing role"), 400
        try:
            with transaction(db()):
                now = utc_now()
                cursor = db().execute(
                    "INSERT INTO users(username,display_name,password_hash,role,created_at,updated_at,must_change_password) VALUES(?,?,?,?,?,?,1)",
                    (username, display or username, hash_password(password), role, now, now),
                )
                audit("user_created", "user", cursor.lastrowid, {"username": username, "role": role})
                changed()
            return jsonify(id=cursor.lastrowid), 201
        except sqlite3.IntegrityError:
            return jsonify(error="Username already exists"), 409

    @app.patch("/api/admin/users/<int:user_id>")
    @require("users.manage")
    def update_user(user_id):
        payload = request.get_json(silent=True) or {}
        user = db().execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not user:
            return jsonify(error="User not found"), 404
        role = str(payload.get("role", user["role"]))
        if not db().execute("SELECT 1 FROM roles WHERE name=?", (role,)).fetchone():
            return jsonify(error="Role not found"), 400
        if user_id == current_user()["id"] and payload.get("active") is False:
            return jsonify(error="You cannot deactivate your own account"), 400
        overrides = payload.get("overrides", json.loads(user["overrides"]))
        new_password = str(payload.get("password", ""))
        if new_password and len(new_password) < 10:
            return jsonify(error="Use at least 10 characters for the password"), 400
        with transaction(db()):
            db().execute(
                "UPDATE users SET display_name=?,role=?,active=?,overrides=?,updated_at=? WHERE id=?",
                (str(payload.get("display_name", user["display_name"]))[:120], role,
                 int(bool(payload.get("active", user["active"]))), json.dumps(overrides), utc_now(), user_id),
            )
            if new_password:
                db().execute("UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?", (hash_password(new_password), user_id))
                db().execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            audit("user_updated", "user", user_id)
            changed()
        return jsonify(ok=True)

    @app.delete("/api/admin/users/<int:user_id>")
    @require("users.manage")
    def delete_user(user_id):
        if user_id == current_user()["id"]:
            return jsonify(error="You cannot delete your own account"), 400
        payload = request.get_json(silent=True) or {}
        purge = bool(payload.get("purge"))
        row = db().execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
        if not row:
            return jsonify(error="User not found"), 404
        with transaction(db()):
            if purge:
                db().execute("UPDATE samples SET assignee_id=NULL WHERE assignee_id=?", (user_id,))
                db().execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                db().execute("DELETE FROM users WHERE id=?", (user_id,))
            else:
                db().execute("UPDATE users SET active=0,updated_at=? WHERE id=?", (utc_now(), user_id))
                db().execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            audit("user_deleted" if purge else "user_deactivated", "user", user_id, {"username": row["username"]})
            changed()
        return jsonify(ok=True)

    @app.get("/api/admin/roles")
    @require("roles.manage")
    def roles():
        return jsonify(items=[dict(r) | {"permissions": json.loads(r["permissions"])} for r in db().execute("SELECT * FROM roles ORDER BY name").fetchall()])

    @app.put("/api/admin/roles/<path:role_name>")
    @require("roles.manage")
    def update_role(role_name):
        payload = request.get_json(silent=True) or {}
        permissions = payload.get("permissions")
        if not isinstance(permissions, list) or any(not isinstance(p, str) for p in permissions):
            return jsonify(error="Permissions must be a list of strings"), 400
        if role_name == "Administrator":
            return jsonify(error="Administrator permissions cannot be reduced"), 400
        with transaction(db()):
            cursor = db().execute("UPDATE roles SET permissions=? WHERE name=?", (json.dumps(sorted(set(permissions))), role_name))
            if not cursor.rowcount:
                return jsonify(error="Role not found"), 404
            audit("role_permissions_changed", "role", role_name)
            changed()
        return jsonify(ok=True)

    @app.post("/api/admin/roles")
    @require("roles.manage")
    def create_role():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()
        if not name or len(name) > 80:
            return jsonify(error="Role name must be 1-80 characters"), 400
        try:
            with transaction(db()):
                db().execute("INSERT INTO roles(name,permissions) VALUES(?,?)", (name, json.dumps(payload.get("permissions") or [])))
                audit("role_created", "role", name)
                changed()
            return jsonify(ok=True), 201
        except sqlite3.IntegrityError:
            return jsonify(error="Role already exists"), 409

    @app.get("/api/admin/workflow")
    @require("workflow.manage")
    def workflow():
        rows = db().execute("SELECT * FROM workflow_statuses ORDER BY sort_order,name").fetchall()
        return jsonify(items=[dict(r) for r in rows])

    @app.get("/api/admin/workflow/config")
    @require("workflow.manage")
    def get_workflow_config():
        return jsonify(config={
            "stages": json.loads(setting("workflow_stages", '["Finished product"]')),
            "sample_types": json.loads(setting("workflow_sample_types", "[]")),
            "subtypes": json.loads(setting("workflow_subtypes", "{}")),
            "custom_columns": json.loads(setting("workflow_custom_columns", "[]")),
            "transitions": json.loads(setting("workflow_transitions", "[]")),
        })

    @app.put("/api/admin/workflow/config")
    @require("workflow.manage")
    def update_workflow_config():
        payload = request.get_json(silent=True) or {}

        def names(value, label, maximum=80):
            if not isinstance(value, list):
                raise ValueError(f"{label} must be a list")
            result = []
            for item in value:
                name = str(item).strip()
                if not name or len(name) > maximum:
                    raise ValueError(f"Each {label.lower()} entry must be 1-{maximum} characters")
                if name.casefold() in {entry.casefold() for entry in result}:
                    raise ValueError(f"{label} entries must be unique")
                result.append(name)
            return result

        try:
            stages = names(payload.get("stages"), "Stages")
            sample_types = names(payload.get("sample_types"), "Sample types")
            subtypes = payload.get("subtypes", {})
            if not isinstance(subtypes, dict) or set(subtypes) - set(sample_types):
                raise ValueError("Subtypes must be grouped under configured sample types")
            subtypes = {name: names(values, f"{name} subtypes") for name, values in subtypes.items()}
            columns = payload.get("custom_columns")
            if not isinstance(columns, list) or len(columns) > 100:
                raise ValueError("Custom columns must be a list of no more than 100 entries")
            normalized_columns = []
            seen_keys = set()
            reserved = BASE_SAMPLE_COLUMNS | {"id", "creator_id", "assignee_id", "custom_fields"}
            for column in columns:
                if not isinstance(column, dict):
                    raise ValueError("Each custom column must be an object")
                key = str(column.get("key", "")).strip()
                label = str(column.get("label", "")).strip()
                field_type = str(column.get("type", "text")).strip()
                if (not key or len(key) > 60 or not key.replace("_", "").isalnum()
                        or not (key[0].isalpha() or key[0] == "_") or key in reserved):
                    raise ValueError("Custom column keys must be unique identifiers and cannot use reserved names")
                if key.casefold() in seen_keys:
                    raise ValueError("Custom column keys must be unique")
                if not label or len(label) > 100 or field_type not in {"text", "number", "date", "select", "checkbox"}:
                    raise ValueError("Each custom column needs a label and a supported field type")
                options = names(column.get("options", []), "Column options", 100) if field_type == "select" else []
                if field_type == "select" and not options:
                    raise ValueError(f"Select column '{label}' needs at least one option")
                normalized_columns.append({
                    "key": key, "label": label, "type": field_type, "options": options,
                    "show_in_table": bool(column.get("show_in_table", True)),
                    "required": bool(column.get("required", False)),
                })
                seen_keys.add(key.casefold())

            transitions = payload.get("transitions")
            if not isinstance(transitions, list) or len(transitions) > 300:
                raise ValueError("Workflow actions must be a list of no more than 300 entries")
            status_rows = {row["name"]: bool(row["enabled"]) for row in db().execute("SELECT name,enabled FROM workflow_statuses")}
            status_names = set(status_rows)
            normalized_transitions = []
            allowed_permissions = {"samples.status", "samples.assign", "samples.edit", "samples.view"}
            for transition in transitions:
                if not isinstance(transition, dict):
                    raise ValueError("Each workflow action must be an object")
                source = str(transition.get("from_status", "")).strip()
                target = str(transition.get("to_status", "")).strip()
                label = str(transition.get("label", "")).strip()
                permission = str(transition.get("permission", "samples.status")).strip()
                if source != "*" and source not in status_names:
                    raise ValueError(f"Unknown source status for workflow action '{label}'")
                if (target not in status_names or not status_rows.get(target) or not label
                        or len(label) > 100 or permission not in allowed_permissions):
                    raise ValueError("Each workflow action needs valid statuses, a label, and a supported permission")
                normalized_transitions.append({
                    "id": len(normalized_transitions) + 1,
                    "from_status": source, "to_status": target, "label": label, "permission": permission,
                    **{flag: bool(transition.get(flag, False)) for flag in (
                        "requires_comment", "requires_assignee", "requires_coa",
                        "records_reviewer", "records_approver",
                    )},
                })
        except ValueError as exc:
            return jsonify(error=str(exc)), 400

        values = {
            "workflow_stages": stages,
            "workflow_sample_types": sample_types,
            "workflow_subtypes": subtypes,
            "workflow_custom_columns": normalized_columns,
            "workflow_transitions": normalized_transitions,
        }
        with transaction(db()):
            for key, value in values.items():
                db().execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value, ensure_ascii=False)),
                )
            audit("workflow_configuration_updated", "workflow", "configuration")
            changed()
        return jsonify(ok=True, config=values)

    @app.put("/api/admin/workflow/<path:name>")
    @require("workflow.manage")
    def update_workflow(name):
        payload = request.get_json(silent=True) or {}
        color = str(payload.get("color", "#64748b"))
        if len(color) != 7 or not color.startswith("#") or any(c not in "0123456789abcdefABCDEF" for c in color[1:]):
            return jsonify(error="Use a six-digit hex color"), 400
        with transaction(db()):
            cursor = db().execute(
                "UPDATE workflow_statuses SET color=?,enabled=?,sort_order=? WHERE name=?",
                (color, int(bool(payload.get("enabled", True))), int(payload.get("sort_order", 0)), name),
            )
            if not cursor.rowcount:
                return jsonify(error="Status not found"), 404
            audit("workflow_status_updated", "workflow_status", name)
            changed()
        return jsonify(ok=True)

    @app.post("/api/admin/workflow")
    @require("workflow.manage")
    def add_workflow_status():
        payload = request.get_json(silent=True) or {}
        name = str(payload.get("name", "")).strip()
        color = str(payload.get("color", "#64748b"))
        if not name or len(name) > 60 or len(color) != 7 or not color.startswith("#"):
            return jsonify(error="Provide a status name and six-digit hex color"), 400
        try:
            with transaction(db()):
                db().execute("INSERT INTO workflow_statuses(name,color,sort_order) VALUES(?,?,?)",
                             (name, color, int(payload.get("sort_order", 99))))
                audit("workflow_status_created", "workflow_status", name)
                changed()
            return jsonify(ok=True), 201
        except sqlite3.IntegrityError:
            return jsonify(error="Status already exists"), 409

    @app.get("/api/admin/settings")
    @require("settings.manage")
    def get_settings():
        rows = db().execute("SELECT key,value FROM settings WHERE key NOT IN ('revision','audit_enabled','automatic_backup_last')").fetchall()
        return jsonify(settings={r["key"]: r["value"] for r in rows} | {"audit_enabled": setting("audit_enabled", "1") == "1", "chat_enabled": setting("chat_enabled", "1") == "1"})

    @app.get("/api/admin/appearance")
    @require("settings.manage")
    def get_appearance():
        return jsonify(
            logo_available=bool(setting("logo_file")),
            background_available=bool(setting("background_file")),
        )

    @app.post("/api/admin/appearance")
    @require("settings.manage")
    def update_appearance():
        updates = {}
        saved = []
        specifications = {
            "logo": ("logo_file", "logo_", {"JPEG", "PNG"}),
            "background": ("background_file", "background_", {"JPEG", "PNG", "WEBP"}),
        }
        try:
            for kind, (key, prefix, formats) in specifications.items():
                upload = request.files.get(kind)
                if upload and upload.filename:
                    filename = store_image(upload, "branding", prefix, formats)
                    updates[key] = filename
                    saved.append(filename)
                elif request.form.get(f"remove_{kind}") == "1":
                    updates[key] = ""
        except ValueError as exc:
            for filename in saved:
                try:
                    (Path(current_app.config["UPLOADS"]) / "branding" / filename).unlink(missing_ok=True)
                except OSError:
                    app.logger.exception("Unable to remove rejected branding upload %s", filename)
            return jsonify(error=str(exc)), 400

        old_files = []
        with transaction(db()):
            for key, filename in updates.items():
                old = setting(key)
                if old and old != filename:
                    old_files.append(old)
                db().execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, filename),
                )
            if updates:
                audit("appearance_updated", "settings", "branding", {"assets": sorted(updates)})
                changed()
        for filename in old_files:
            try:
                (Path(current_app.config["UPLOADS"]) / "branding" / filename).unlink(missing_ok=True)
            except OSError:
                app.logger.exception("Unable to remove replaced branding image %s", filename)
        return jsonify(ok=True, logo_available=bool(setting("logo_file")),
                       background_available=bool(setting("background_file")))

    @app.put("/api/admin/settings")
    @require("settings.manage")
    def update_settings():
        payload = request.get_json(silent=True) or {}
        if "copyright" in payload:
            return jsonify(error="Copyright notice is fixed and cannot be changed"), 403
        allowed_keys = {
            "app_name", "backup_interval_hours", "backup_retention", "chat_enabled",
            "backup_period_unit", "backup_period_value",
        }
        normalized = {}
        if "app_name" in payload:
            app_name = str(payload["app_name"]).strip()
            if not app_name or len(app_name) > 120:
                return jsonify(error="Application name must be 1-120 characters"), 400
            normalized["app_name"] = app_name
        if "backup_interval_hours" in payload:
            try:
                interval = float(payload["backup_interval_hours"])
            except (TypeError, ValueError):
                return jsonify(error="Backup interval must be a number"), 400
            if not 0 <= interval <= 8760:
                return jsonify(error="Backup interval must be between 0 and 8760 hours"), 400
            normalized["backup_interval_hours"] = str(interval)
        if "backup_period_value" in payload or "backup_period_unit" in payload:
            units = {"hours": 1, "days": 24, "weeks": 168, "months": 720, "years": 8760}
            unit = str(payload.get("backup_period_unit", setting("backup_period_unit", "hours")))
            try:
                period_value = float(payload.get("backup_period_value", setting("backup_period_value", "24")))
            except (TypeError, ValueError):
                return jsonify(error="Backup period must be a number"), 400
            if unit not in units or period_value < 0:
                return jsonify(error="Choose a valid backup period and a non-negative value"), 400
            interval = period_value * units[unit]
            if interval > 8760:
                return jsonify(error="Automatic backup period cannot exceed one year"), 400
            normalized["backup_period_unit"] = unit
            normalized["backup_period_value"] = str(period_value)
            normalized["backup_interval_hours"] = str(interval)
        if "backup_retention" in payload:
            try:
                retention = int(payload["backup_retention"])
            except (TypeError, ValueError):
                return jsonify(error="Backup retention must be a whole number"), 400
            if not 1 <= retention <= 500:
                return jsonify(error="Backup retention must be between 1 and 500 archives"), 400
            normalized["backup_retention"] = str(retention)
        if "chat_enabled" in payload:
            normalized["chat_enabled"] = "1" if str(payload["chat_enabled"]).lower() in ("true", "1") else "0"
        with transaction(db()):
            for key, value in normalized.items():
                if key not in allowed_keys:
                    continue
                db().execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)[:200]),
                )
            if "chat_enabled" in payload:
                audit("chat_enabled_changed", "settings", "chat", {"enabled": normalized["chat_enabled"] == "1"})
            audit("settings_updated", "settings", "app")
            changed()
        return jsonify(ok=True)

    @app.post("/api/admin/factory-reset")
    @require("settings.manage")
    def factory_reset():
        payload = request.get_json(silent=True) or {}
        if payload.get("confirmation") != "DELETE ALL DATA" or not check_password(
            str(payload.get("password", "")), current_user()["password_hash"]
        ):
            return jsonify(error="Confirmation phrase or password is incorrect"), 400
        tables = (
            "chat_reads", "messages", "validation_files", "validation_products",
            "attachments", "sample_history", "samples", "report_templates", "user_preferences",
            "audit_events", "sessions", "users", "roles", "workflow_statuses", "settings",
        )
        with transaction(db()):
            for table in tables:
                db().execute(f"DELETE FROM {table}")
        initialize(current_app.config["DATABASE"])
        upload_root = Path(current_app.config["UPLOADS"])
        for folder in ("coa", "chart", "validation", "branding", "avatars", "backups"):
            directory = upload_root / folder
            for child in directory.iterdir():
                if child.is_symlink() or child.is_file():
                    child.unlink(missing_ok=True)
                elif child.is_dir():
                    import shutil
                    shutil.rmtree(child)
        return jsonify(ok=True, signed_out=True)

    @app.get("/api/admin/backups")
    @require("backup.manage")
    def list_backups():
        root = Path(current_app.config["UPLOADS"]) / "backups"
        return jsonify(items=[{"name": p.name, "size": p.stat().st_size, "modified": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat()} for p in sorted(root.glob("*.zip"), key=lambda p:p.stat().st_mtime, reverse=True)])

    @app.post("/api/admin/backups")
    @require("backup.manage")
    def create_backup():
        try:
            target = create_archive(current_app.config["DATABASE"], current_app.config["UPLOADS"])
        except OSError as exc:
            app.logger.exception("Manual backup failed")
            return jsonify(error=str(exc)), 507
        filename = target.name
        retention = max(1, min(500, int(setting("backup_retention", "10"))))
        prune_archives(current_app.config["UPLOADS"], retention)
        with transaction(db()):
            audit("backup_created", "backup", filename)
            changed()
        return jsonify(name=filename, size=target.stat().st_size), 201

    @app.get("/api/admin/backups/<path:name>")
    @require("backup.manage")
    def download_backup(name):
        if Path(name).name != name or not name.endswith(".zip"):
            return jsonify(error="Invalid backup name"), 400
        return send_from_directory(Path(current_app.config["UPLOADS"]) / "backups", name, as_attachment=True)

    @app.delete("/api/admin/backups/<path:name>")
    @require("backup.manage")
    def delete_backup(name):
        path = Path(current_app.config["UPLOADS"]) / "backups" / name
        if path.parent.name != "backups" or not path.is_file():
            return jsonify(error="Backup not found"), 404
        path.unlink()
        with transaction(db()):
            audit("backup_deleted", "backup", name)
            changed()
        return jsonify(ok=True)

    @app.post("/api/admin/backups/restore")
    @require("backup.manage")
    def restore_backup():
        upload = request.files.get("file")
        if not upload:
            return jsonify(error="Choose a backup ZIP file"), 400
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "restore.zip"
            upload.save(archive_path)
            try:
                with zipfile.ZipFile(archive_path) as archive:
                    members = archive.infolist()
                    if len(members) > 20000 or sum(item.file_size for item in members) > 3 * 1024 * 1024 * 1024:
                        return jsonify(error="Backup archive exceeds safety limits"), 400
                    for member in members:
                        normalized = member.filename.replace("\\", "/")
                        rel = PurePosixPath(normalized)
                        mode = member.external_attr >> 16
                        if rel.is_absolute() or ".." in rel.parts or stat.S_ISLNK(mode):
                            return jsonify(error="Backup contains an invalid file path"), 400
                    info = archive.getinfo("database.sqlite")
                    if info.file_size > 2 * 1024 * 1024 * 1024:
                        return jsonify(error="Database backup is too large"), 400
                    db_path = Path(temp_dir) / "incoming.sqlite"
                    with archive.open(info) as src, db_path.open("wb") as dst:
                        while chunk := src.read(1024 * 1024):
                            dst.write(chunk)
                    check_db = sqlite3.connect(db_path)
                    try:
                        if check_db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                            return jsonify(error="Backup database failed its integrity check"), 400
                        tables = {row[0] for row in check_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                        if not {"users", "settings", "samples", "roles"}.issubset(tables):
                            return jsonify(error="Backup database is missing required workflow tables"), 400
                    finally:
                        check_db.close()
                    source = sqlite3.connect(db_path)
                    target = connect(current_app.config["DATABASE"])
                    try:
                        source.backup(target)
                        target.execute("DELETE FROM sessions")
                    finally:
                        target.close()
                        source.close()
                    for member in members:
                        normalized = member.filename.replace("\\", "/")
                        if not normalized.startswith("uploads/") or member.is_dir():
                            continue
                        rel = PurePosixPath(normalized.removeprefix("uploads/"))
                        dest_path = Path(current_app.config["UPLOADS"]).joinpath(*rel.parts)
                        dest_path.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(member) as src, dest_path.open("wb") as dst:
                            while chunk := src.read(1024 * 1024):
                                dst.write(chunk)
            except (zipfile.BadZipFile, KeyError, OSError, sqlite3.DatabaseError) as exc:
                return jsonify(error=f"Could not restore backup: {exc}"), 400
        return jsonify(ok=True, signed_out=True)

    return app


def public_user(user):
    return {key: user[key] for key in ("id", "username", "display_name", "role", "active", "must_change_password")}


def permissions_for(user):
    if user["role"] == "Administrator":
        return ["*"]
    row = g.db.execute("SELECT permissions FROM roles WHERE name=?", (user["role"],)).fetchone()
    grants = set(json.loads(row["permissions"])) if row else set()
    if "*" in grants:
        grants = {
            "samples.view", "samples.create", "samples.edit", "samples.status", "samples.assign", "samples.delete",
            "files.view", "files.upload", "files.download", "files.delete",
            "validation.view", "validation.upload", "validation.download", "validation.replace", "validation.delete",
            "chat.use", "chat.general", "chat.private", "chat.moderate",
            "reports.view", "reports.export", "audit.view", "audit.manage", "audit.clear",
            "users.manage", "roles.manage", "workflow.manage", "settings.manage", "backup.manage",
        }
    for permission, enabled in json.loads(user["overrides"] or "{}").items():
        if enabled:
            grants.add(permission)
        else:
            grants.discard(permission)
    return sorted(grants)


def history(db, sample_id, action, details):
    user = getattr(g, "user", None)
    db.execute(
        "INSERT INTO sample_history(sample_id,actor_id,action,details,created_at) VALUES(?,?,?,?,?)",
        (sample_id, user["id"] if user else None, action, json.dumps(details, ensure_ascii=False), utc_now()),
    )


def sample_json(row):
    item = dict(row)
    item["custom_fields"] = json.loads(item.get("custom_fields") or "{}")
    return item


def expand_batch(value: str) -> list[str]:
    if "->" not in value:
        return [value]
    start, end = (part.strip() for part in value.split("->", 1))
    prefix_a = "".join(c for c in start if not c.isdigit())
    prefix_b = "".join(c for c in end if not c.isdigit())
    digits_a = "".join(c for c in start if c.isdigit())
    digits_b = "".join(c for c in end if c.isdigit())
    if not digits_a or not digits_b or prefix_a.casefold() != prefix_b.casefold():
        raise ValueError("Batch range endpoints must have the same prefix and numeric suffix")
    a, b = int(digits_a), int(digits_b)
    if b < a:
        raise ValueError("Batch range must be ascending")
    width = max(len(digits_a), len(digits_b))
    return [f"{prefix_a}{number:0{width}d}" for number in range(a, b + 1)]
