import os
import shutil
import uuid

from flask import Blueprint, g, jsonify, request, send_file

from db import audit_row, now_str, tx
from perms import VALIDATION_EXT
from security import auth_required, body, err, get_conn, has_perm

validation_bp = Blueprint("validation", __name__)

EXCEL_EXTS = (".xlsx", ".xlsm", ".xls", ".csv")
PDF_EXTS = (".pdf",)
ALLOWED_LABEL = "Excel (.xlsx, .xlsm, .xls, .csv) or PDF (.pdf)"


def _kind_of(filename):
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in EXCEL_EXTS:
        return "excel"
    if ext in PDF_EXTS:
        return "pdf"
    return ""


def _safe_original_name(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    return name[:200] or "file"


def _product_folder(product_id):
    return os.path.join(g.data_dir, "uploads", "validation", str(product_id))


def _store_upload(product_id, file_storage, orig_name):
    ext = os.path.splitext(orig_name)[1].lower()
    stored = uuid.uuid4().hex + ext
    folder = _product_folder(product_id)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, stored)
    file_storage.save(path)
    return stored, os.path.getsize(path)


def _file_out(r):
    d = dict(r)
    d["kind"] = _kind_of(d.get("original_name", ""))
    return d


def _product_out(conn, row, files=None):
    if files is None:
        files = conn.execute(
            "SELECT id, product_id, original_name, stored_name, size, uploaded_by_name, uploaded_at"
            " FROM validation_files WHERE product_id=? ORDER BY id DESC",
            (row["id"],),
        ).fetchall()
    files = [_file_out(f) for f in files]
    d = dict(row)
    d["files"] = files
    d["file_count"] = len(files)
    d["excel_count"] = sum(1 for f in files if f["kind"] == "excel")
    d["pdf_count"] = sum(1 for f in files if f["kind"] == "pdf")
    return d


def _get_product(conn, pid):
    return conn.execute("SELECT * FROM validation_products WHERE id=?", (pid,)).fetchone()


def _clean_name(data, conn, exclude_id=None):
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("Product name is required")
    if len(name) > 200:
        raise ValueError("Product name is too long")
    dup = conn.execute(
        "SELECT id FROM validation_products WHERE name=? COLLATE NOCASE AND id<>?", (name, exclude_id or 0)
    ).fetchone()
    if dup:
        raise ValueError(f"A product named '{name}' is already registered")
    return name


@validation_bp.route("/api/validation/products", methods=["GET"])
@auth_required
def list_products():
    if not has_perm("validation.view"):
        return err("You do not have permission to open the Excel Sheet Validation section", 403)
    conn = get_conn()
    q = (request.args.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        rows = conn.execute(
            "SELECT * FROM validation_products WHERE name LIKE ? ORDER BY name COLLATE NOCASE, id",
            (like,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM validation_products ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
    pids = [r["id"] for r in rows]
    by_product = {pid: [] for pid in pids}
    if pids:
        marks = ",".join("?" for _ in pids)
        for f in conn.execute(
            "SELECT id, product_id, original_name, stored_name, size, uploaded_by_name, uploaded_at"
            f" FROM validation_files WHERE product_id IN ({marks}) ORDER BY id DESC",
            pids,
        ):
            by_product[f["product_id"]].append(f)
    products = [_product_out(conn, r, by_product.get(r["id"], [])) for r in rows]
    return jsonify({
        "products": products,
        "total_products": len(products),
        "total_files": sum(p["file_count"] for p in products),
    })


@validation_bp.route("/api/validation/products", methods=["POST"])
@auth_required
def create_product():
    if not has_perm("validation.upload"):
        return err("You do not have permission to register validation products", 403)
    conn = get_conn()
    try:
        name = _clean_name(body(), conn)
    except ValueError as ex:
        return err(str(ex))
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO validation_products(name,created_by,created_by_name,created_at,updated_at) VALUES(?,?,?,?,?)",
            (name, g.user["id"], g.user["username"], now_str(), now_str()),
        )
        pid = cur.lastrowid
        audit_row(conn, g.user, "validation_product_create", "validation", pid,
                  f"Registered validation product: {name}", "Product Name", "", name)
    row = _get_product(conn, pid)
    return jsonify({"ok": True, "product": _product_out(conn, row, [])})


@validation_bp.route("/api/validation/products/<int:pid>", methods=["PUT"])
@auth_required
def rename_product(pid):
    if not has_perm("validation.upload"):
        return err("You do not have permission to edit validation products", 403)
    conn = get_conn()
    row = _get_product(conn, pid)
    if not row:
        return err("Product not found", 404)
    try:
        name = _clean_name(body(), conn, exclude_id=pid)
    except ValueError as ex:
        return err(str(ex))
    if name != row["name"]:
        with tx(conn):
            conn.execute("UPDATE validation_products SET name=?, updated_at=? WHERE id=?", (name, now_str(), pid))
            audit_row(conn, g.user, "validation_product_edit", "validation", pid,
                      f"Renamed validation product: {row['name']} -> {name}", "Product Name", row["name"], name)
    return jsonify({"ok": True, "product": _product_out(conn, _get_product(conn, pid))})


@validation_bp.route("/api/validation/products/<int:pid>", methods=["DELETE"])
@auth_required
def delete_product(pid):
    if not has_perm("validation.delete"):
        return err("You do not have permission to delete validation products", 403)
    conn = get_conn()
    row = _get_product(conn, pid)
    if not row:
        return err("Product not found", 404)
    files = conn.execute("SELECT original_name FROM validation_files WHERE product_id=?", (pid,)).fetchall()
    with tx(conn):
        conn.execute("DELETE FROM validation_files WHERE product_id=?", (pid,))
        conn.execute("DELETE FROM validation_products WHERE id=?", (pid,))
        audit_row(conn, g.user, "validation_product_delete", "validation", pid,
                  f"Deleted validation product: {row['name']} ({len(files)} file(s))", "Product Name", row["name"], "")
    shutil.rmtree(_product_folder(pid), ignore_errors=True)
    return jsonify({"ok": True})


@validation_bp.route("/api/validation/products/<int:pid>/files", methods=["POST"])
@auth_required
def upload_files(pid):
    if not has_perm("validation.upload"):
        return err("You do not have permission to upload validation files", 403)
    files = request.files.getlist("files")
    if not files:
        return err("No files were selected")
    conn = get_conn()
    row = _get_product(conn, pid)
    if not row:
        return err("Product not found", 404)
    saved, errors = [], []
    staged = []
    for fs in files:
        name = _safe_original_name(fs.filename)
        kind = _kind_of(name)
        if not kind:
            errors.append({"name": name, "error": f"Only {ALLOWED_LABEL} files are allowed"})
            continue
        stored, size = _store_upload(pid, fs, name)
        staged.append((name, stored, size))
    try:
        with tx(conn):
            for name, stored, size in staged:
                kind = _kind_of(name)
                cur = conn.execute(
                    "INSERT INTO validation_files(product_id,original_name,stored_name,size,uploaded_by,uploaded_by_name,uploaded_at)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (pid, name, stored, size, g.user["id"], g.user["username"], now_str()),
                )
                saved.append({"id": cur.lastrowid, "product_id": pid, "original_name": name, "kind": kind, "size": size})
                audit_row(conn, g.user, "validation_file_upload", "validation", pid,
                          f"Uploaded validation file for {row['name']}: {name}", "Validation File", "", name)
            if saved:
                conn.execute("UPDATE validation_products SET updated_at=? WHERE id=?", (now_str(), pid))
    except Exception:
        for s in staged:
            try:
                os.remove(os.path.join(_product_folder(pid), s[1]))
            except Exception:
                pass
        raise
    return jsonify({"saved": saved, "errors": errors})


@validation_bp.route("/api/validation/files/<int:fid>/replace", methods=["POST"])
@auth_required
def replace_file(fid):
    if not has_perm("validation.replace"):
        return err("You do not have permission to replace validation files", 403)
    conn = get_conn()
    f = conn.execute("SELECT * FROM validation_files WHERE id=?", (fid,)).fetchone()
    if not f:
        return err("File not found", 404)
    prod = _get_product(conn, f["product_id"])
    if not prod:
        return err("Product not found", 404)
    fs = request.files.get("file")
    if not fs:
        return err("No file was selected")
    name = _safe_original_name(fs.filename)
    kind = _kind_of(name)
    if not kind:
        return err(f"Only {ALLOWED_LABEL} files are allowed")
    old_stored = f["stored_name"]
    stored, size = _store_upload(f["product_id"], fs, name)
    try:
        with tx(conn):
            conn.execute(
                "UPDATE validation_files SET original_name=?, stored_name=?, size=?, uploaded_by=?, uploaded_by_name=?, uploaded_at=?"
                " WHERE id=?",
                (name, stored, size, g.user["id"], g.user["username"], now_str(), fid),
            )
            conn.execute("UPDATE validation_products SET updated_at=? WHERE id=?", (now_str(), f["product_id"]))
            audit_row(conn, g.user, "validation_file_replace", "validation", f["product_id"],
                      f"Replaced validation file for {prod['name']}: {f['original_name']} -> {name}",
                      "Validation File", f["original_name"], name)
    except Exception:
        try:
            os.remove(os.path.join(_product_folder(f["product_id"]), stored))
        except Exception:
            pass
        raise
    if old_stored and old_stored != stored:
        try:
            os.remove(os.path.join(_product_folder(f["product_id"]), old_stored))
        except Exception:
            pass
    return jsonify({"ok": True, "file": {"id": fid, "product_id": f["product_id"], "original_name": name, "kind": kind, "size": size}})


@validation_bp.route("/api/validation/files/<int:fid>", methods=["DELETE"])
@auth_required
def delete_file(fid):
    if not has_perm("validation.delete"):
        return err("You do not have permission to delete validation files", 403)
    conn = get_conn()
    f = conn.execute("SELECT * FROM validation_files WHERE id=?", (fid,)).fetchone()
    if not f:
        return err("File not found", 404)
    prod = _get_product(conn, f["product_id"])
    with tx(conn):
        conn.execute("DELETE FROM validation_files WHERE id=?", (fid,))
        conn.execute("UPDATE validation_products SET updated_at=? WHERE id=?", (now_str(), f["product_id"]))
        audit_row(conn, g.user, "validation_file_delete", "validation", f["product_id"],
                  f"Deleted validation file for {prod['name'] if prod else f['product_id']}: {f['original_name']}",
                  "Validation File", f["original_name"], "")
    try:
        os.remove(os.path.join(_product_folder(f["product_id"]), f["stored_name"]))
    except Exception:
        pass
    return jsonify({"ok": True})


def _get_file(fid):
    conn = get_conn()
    f = conn.execute("SELECT * FROM validation_files WHERE id=?", (fid,)).fetchone()
    if not f:
        return None, err("File not found", 404)
    path = os.path.join(_product_folder(f["product_id"]), f["stored_name"])
    if not os.path.exists(path):
        return None, err("The file is missing from storage", 404)
    return (f, path), None


@validation_bp.route("/api/validation/files/<int:fid>/download", methods=["GET"])
@auth_required
def download_file(fid):
    if not has_perm("validation.download"):
        return err("You do not have permission to download validation files", 403)
    res, e = _get_file(fid)
    if e:
        return e
    f, path = res
    inline = request.args.get("inline") == "1"
    return send_file(path, download_name=f["original_name"], as_attachment=not inline)
