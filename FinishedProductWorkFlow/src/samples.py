import datetime
import io
import json
import os
import uuid

from flask import Blueprint, g, jsonify, request, send_file

import db
from db import audit_row, now_str, today_str, tx
from perms import EDIT_FIELD_PERMS
from security import auth_required, body, err, get_conn, has_perm

samples_bp = Blueprint("samples", __name__)

FIELD_LABELS = {
    "product_name": "Product Name",
    "batch_no": "Batch Number",
    "received_date": "Received Date",
    "received_time": "Received Time",
    "stage": "Stage",
    "sample_type": "Sample Type",
    "subtype": "Sample Type Detail",
    "comment": "Comment",
    "custom": "Custom Fields",
    "assignee_id": "Assigned Analyst",
}

COA_EXTS = (".xlsx", ".xlsm", ".xls", ".csv")
CHART_EXTS = (".pdf",)

SAMPLE_SELECT = """
SELECT s.*,
  ua.full_name AS assignee_name, ua.username AS assignee_username,
  ub.username AS assigned_by_name,
  ur.username AS reviewed_by_name,
  up.username AS approved_by_name,
  uc.username AS created_by_name,
  ud.username AS deleted_by_name,
  st.name AS status_name, st.color AS status_color,
  (SELECT COUNT(*) FROM sample_files f WHERE f.sample_id=s.id AND f.kind='coa' AND f.active=1 AND f.deleted=0) AS coa_count,
  (SELECT COUNT(*) FROM sample_files f WHERE f.sample_id=s.id AND f.kind='chart' AND f.active=1 AND f.deleted=0) AS chart_count
FROM samples s
LEFT JOIN users ua ON ua.id = s.assignee_id
LEFT JOIN users ub ON ub.id = s.assigned_by
LEFT JOIN users ur ON ur.id = s.reviewed_by
LEFT JOIN users up ON up.id = s.approved_by
LEFT JOIN users uc ON uc.id = s.created_by
LEFT JOIN users ud ON ud.id = s.deleted_by
LEFT JOIN statuses st ON st.key = s.status_key
"""


def _sample_out(r):
    d = dict(r)
    try:
        d["custom"] = json.loads(d.get("custom") or "{}")
    except Exception:
        d["custom"] = {}
    d["assignee_name"] = d.get("assignee_name") or ""
    return d


def _get_sample(conn, sid, include_deleted=False):
    sql = SAMPLE_SELECT + " WHERE s.id=?"
    if not include_deleted:
        sql += " AND s.deleted=0"
    return conn.execute(sql, (sid,)).fetchone()


def _can_view(sample):
    if has_perm("samples.view.all"):
        return True
    uid = g.user["id"]
    return sample["assignee_id"] == uid or sample["created_by"] == uid


def _scope_sql():
    if has_perm("samples.view.all"):
        return "", []
    return " AND (s.assignee_id=? OR s.created_by=?)", [g.user["id"], g.user["id"]]


def _initial_status(conn):
    row = conn.execute("SELECT * FROM statuses ORDER BY is_initial DESC, sort, key LIMIT 1").fetchone()
    return row


def _normalize_date(val):
    val = (val or "").strip()
    try:
        return datetime.datetime.strptime(val[:10], "%Y-%m-%d").strftime("%Y-%m-%d")
    except Exception:
        return None


def _normalize_time(val):
    val = (val or "").strip()
    if not val:
        return ""
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.datetime.strptime(val, fmt).strftime("%H:%M")
        except Exception:
            pass
    return None


def _validate_sample_fields(conn, data, current=None):
    """Validate and normalize sample fields present in data. Raises ValueError."""
    cur = current or {}
    out = {}
    if "product_name" in data:
        v = str(data.get("product_name") or "").strip()
        if not v:
            raise ValueError("Product Name is required")
        if len(v) > 200:
            raise ValueError("Product Name is too long")
        out["product_name"] = v
    if "batch_no" in data:
        v = str(data.get("batch_no") or "").strip()
        if not v:
            raise ValueError("Batch Number is required")
        if len(v) > 120:
            raise ValueError("Batch Number is too long")
        out["batch_no"] = v
    if "received_date" in data:
        v = _normalize_date(data.get("received_date"))
        if not v:
            raise ValueError("Received Date must be a valid date (YYYY-MM-DD)")
        out["received_date"] = v
    if "received_time" in data:
        v = _normalize_time(data.get("received_time"))
        if v is None:
            raise ValueError("Received Time must be a valid time (HH:MM)")
        out["received_time"] = v
    if "stage" in data:
        v = str(data.get("stage") or "").strip()
        ok = conn.execute("SELECT 1 FROM stages WHERE name=? AND (active=1 OR name=?)", (v, cur.get("stage", ""))).fetchone()
        if not v or not ok:
            raise ValueError("Stage is not valid or is disabled")
        out["stage"] = v
    if "sample_type" in data or "subtype" in data:
        stype = str(data.get("sample_type", cur.get("sample_type", "")) or "").strip()
        trow = conn.execute(
            "SELECT * FROM sample_types WHERE name=? AND (active=1 OR name=?)", (stype, cur.get("sample_type", ""))
        ).fetchone()
        if not trow:
            raise ValueError("Sample Type is not valid or is disabled")
        if "sample_type" in data:
            out["sample_type"] = stype
        subtype = str(data.get("subtype", cur.get("subtype", "")) or "").strip()
        subs = [
            r["name"]
            for r in conn.execute("SELECT name FROM subtypes WHERE type_id=? AND active=1", (trow["id"],))
        ]
        if subs:
            if not subtype:
                raise ValueError(f"Select the detail for {stype}: {', '.join(subs)}")
            if subtype not in subs and subtype != cur.get("subtype", ""):
                raise ValueError(f"Detail for {stype} must be one of: {', '.join(subs)}")
        else:
            if subtype and subtype != cur.get("subtype", ""):
                subtype = ""
        if "subtype" in data or "sample_type" in data:
            out["subtype"] = subtype
    if "comment" in data:
        v = str(data.get("comment") or "").strip()
        if len(v) > 4000:
            raise ValueError("Comment is too long")
        out["comment"] = v
    if "custom" in data and isinstance(data.get("custom"), dict):
        cols = {r["key"]: r for r in conn.execute("SELECT * FROM custom_columns")}
        cleaned = dict(cur.get("custom") or {})
        for k, v in data["custom"].items():
            if k not in cols:
                continue
            col = cols[k]
            val = "" if v is None else str(v).strip()
            if col["field_type"] == "number" and val:
                try:
                    float(val)
                except Exception:
                    raise ValueError(f"Custom column '{col['label']}' must be a number")
            if col["field_type"] == "date" and val:
                nv = _normalize_date(val)
                if not nv:
                    raise ValueError(f"Custom column '{col['label']}' must be a valid date")
                val = nv
            if col["field_type"] == "select" and val:
                opts = json.loads(col["options"] or "[]")
                if opts and val not in opts:
                    raise ValueError(f"Custom column '{col['label']}' value must be one of: {', '.join(opts)}")
            cleaned[k] = val
        out["custom"] = cleaned
    if "assignee_id" in data:
        v = data.get("assignee_id")
        if v in (None, "", 0, "0"):
            out["assignee_id"] = None
        else:
            u = conn.execute("SELECT id FROM users WHERE id=? AND active=1 AND deleted=0", (int(v),)).fetchone()
            if not u:
                raise ValueError("Assigned analyst is not a valid active user")
            out["assignee_id"] = u["id"]
    return out


def _duplicate_of(conn, fields, exclude_id=None):
    sql = (
        "SELECT id FROM samples WHERE deleted=0 AND product_name=? AND batch_no=? AND stage=?"
        " AND sample_type=? AND subtype=?"
    )
    params = [fields["product_name"], fields["batch_no"], fields["stage"], fields["sample_type"], fields["subtype"]]
    if exclude_id:
        sql += " AND id<>?"
        params.append(exclude_id)
    return conn.execute(sql, params).fetchone()


def _check_fields_perm(fields):
    if not has_perm("samples.edit"):
        return "You do not have permission to edit sample data"
    for f in fields:
        if f not in EDIT_FIELD_PERMS:
            return f"Field '{f}' cannot be edited"
        if not has_perm(EDIT_FIELD_PERMS[f]):
            return f"You do not have permission to edit: {FIELD_LABELS.get(f, f)}"
    return None


def _apply_edit(conn, sample, data, user, perms=None):
    cur = _sample_out(sample)
    fields = {k: v for k, v in data.items() if k in EDIT_FIELD_PERMS}
    if not fields:
        return False
    msg = _check_fields_perm(fields)
    if msg:
        raise PermissionError(msg)
    cleaned = _validate_sample_fields(conn, fields, cur)
    changes = {}
    for k, v in cleaned.items():
        old = cur.get(k)
        if k == "custom":
            old = json.dumps(cur.get("custom") or {}, ensure_ascii=False, sort_keys=True)
            new = json.dumps(v, ensure_ascii=False, sort_keys=True)
            if old != new:
                changes[k] = (v, old, new)
        else:
            if old is None:
                old = ""
            if str(old) != str(v if v is not None else ""):
                changes[k] = (v, old, v)
    if not changes:
        return False

    candidate = {k: cur.get(k) for k in ("product_name", "batch_no", "stage", "sample_type", "subtype")}
    for k, (v, _, _) in changes.items():
        if k in candidate:
            candidate[k] = v
    dup = _duplicate_of(conn, candidate, exclude_id=cur["id"])
    if dup:
        raise ValueError(
            f"Duplicate: Sample #{dup['id']} already has the same Product, Batch, Stage and Type"
        )

    sets = []
    args = []
    ts = now_str()
    for k, (v, old, new) in changes.items():
        if k == "custom":
            sets.append("custom=?")
            args.append(json.dumps(v, ensure_ascii=False))
            try:
                old_d = json.loads(old)
                new_d = json.loads(new)
            except Exception:
                old_d, new_d = {}, {}
            cols = {r["key"]: r["label"] for r in conn.execute("SELECT key,label FROM custom_columns")}
            for ck in set(old_d) | set(new_d):
                if str(old_d.get(ck, "")) != str(new_d.get(ck, "")):
                    audit_row(
                        conn, user, "edit", "sample", cur["id"],
                        f"Changed Custom: {cols.get(ck, ck)}", cols.get(ck, ck),
                        old_d.get(ck, ""), new_d.get(ck, ""),
                    )
            continue
        if k == "assignee_id":
            if v is None:
                sets.append("assignee_id=NULL")
            else:
                sets.append("assignee_id=?")
                args.append(v)
            sets.append("assigned_by=?")
            args.append(user["id"])
            sets.append("assigned_at=?")
            args.append(ts)
            new_name = ""
            if v is not None:
                u = conn.execute("SELECT full_name, username FROM users WHERE id=?", (v,)).fetchone()
                new_name = (u["full_name"] or u["username"]) if u else ""
            old_name = cur.get("assignee_name") or "Unassigned"
            audit_row(conn, user, "assign", "sample", cur["id"], f"Assigned analyst: {old_name} -> {new_name or 'Unassigned'}",
                      "Assigned Analyst", old_name, new_name or "Unassigned")
        else:
            sets.append(f"{k}=?")
            args.append(v)
            audit_row(conn, user, "edit", "sample", cur["id"], f"Changed {FIELD_LABELS[k]}: {old} -> {v}",
                      FIELD_LABELS[k], old, v)
    sets.append("updated_by=?")
    args.append(user["id"])
    sets.append("updated_at=?")
    args.append(ts)
    args.append(cur["id"])
    conn.execute(f"UPDATE samples SET {', '.join(sets)} WHERE id=?", args)
    return True


def _coa_count(conn, sid):
    return conn.execute(
        "SELECT COUNT(*) AS c FROM sample_files WHERE sample_id=? AND kind='coa' AND active=1 AND deleted=0", (sid,)
    ).fetchone()["c"]


def _allowed_transitions(conn, sample, perms):
    rows = conn.execute(
        "SELECT t.*, st.name AS to_name, st.color AS to_color, sf.name AS from_name"
        " FROM transitions t"
        " LEFT JOIN statuses st ON st.key=t.to_status"
        " LEFT JOIN statuses sf ON sf.key=t.from_status"
        " WHERE t.active=1 ORDER BY t.sort, t.id"
    ).fetchall()
    out = []
    for t in rows:
        if t["from_status"] not in ("*", sample["status_key"]):
            continue
        if t["to_status"] == sample["status_key"]:
            continue
        if t["permission"] not in perms:
            continue
        okflag = True
        reason = ""
        if t["requires_assignee"] and not sample["assignee_id"]:
            okflag, reason = False, "Assign an analyst first"
        if t["requires_coa"] and okflag and _coa_count(conn, sample["id"]) == 0:
            okflag, reason = False, "Upload at least one COA first"
        out.append(
            {
                "id": t["id"],
                "label": t["label"],
                "from_status": t["from_status"],
                "to_status": t["to_status"],
                "to_name": t["to_name"] or t["to_status"],
                "to_color": t["to_color"] or "#64748b",
                "requires_comment": bool(t["requires_comment"]),
                "records_reviewer": bool(t["records_reviewer"]),
                "records_approver": bool(t["records_approver"]),
                "ok": okflag,
                "reason": reason,
            }
        )
    return out


def _apply_transition(conn, sample, transition, user, comment=""):
    comment = (comment or "").strip()
    if transition["from_status"] != "*" and transition["from_status"] != sample["status_key"]:
        raise ValueError(f"Transition '{transition['label']}' is not allowed from the current status")
    if transition["requires_assignee"] and not sample["assignee_id"]:
        raise ValueError("Assign an analyst before changing to this status")
    if transition["requires_coa"] and _coa_count(conn, sample["id"]) == 0:
        raise ValueError("At least one COA file must be uploaded before this status change")
    if transition["requires_comment"] and not comment:
        raise ValueError(f"A comment is required for '{transition['label']}'")
    old_status = conn.execute("SELECT name FROM statuses WHERE key=?", (sample["status_key"],)).fetchone()
    new_status = conn.execute("SELECT name FROM statuses WHERE key=?", (transition["to_status"],)).fetchone()
    old_name = old_status["name"] if old_status else sample["status_key"]
    new_name = new_status["name"] if new_status else transition["to_status"]
    ts = now_str()
    sets = ["status_key=?", "updated_by=?", "updated_at=?"]
    args = [transition["to_status"], user["id"], ts]
    if transition["records_reviewer"]:
        sets += ["reviewed_by=?", "reviewed_at=?"]
        args += [user["id"], ts]
    if transition["records_approver"]:
        sets += ["approved_by=?", "approved_at=?"]
        args += [user["id"], ts]
    if comment:
        sets.append("comment=?")
        args.append(comment)
    args.append(sample["id"])
    conn.execute(f"UPDATE samples SET {', '.join(sets)} WHERE id=?", args)
    summary = f"Status changed: {old_name} -> {new_name} ({transition['label']})"
    if transition["records_reviewer"]:
        summary += f" - Reviewed by {user['username']}"
    if transition["records_approver"]:
        summary += f" - Approved by {user['username']}"
    if comment:
        summary += f" | Comment: {comment}"
    audit_row(conn, user, "status", "sample", sample["id"], summary, "Status", old_name, new_name)
    if comment:
        conn.execute(
            "INSERT INTO sample_comments(sample_id,user_id,username,text,created_at) VALUES(?,?,?,?,?)",
            (sample["id"], user["id"], user["username"], comment, ts),
        )
    return {"to_status": transition["to_status"], "to_name": new_name, "to_color": ""}


# ------------------------------------------------------------------ routes


@samples_bp.route("/api/samples", methods=["GET"])
@auth_required
def list_samples():
    conn = get_conn()
    deleted = request.args.get("deleted", "0") == "1"
    if deleted and not (
        has_perm("samples.restore") or has_perm("samples.purge") or has_perm("samples.delete")
    ):
        return err("You do not have permission to view the Recycle Bin", 403)

    base = " FROM samples s LEFT JOIN users ua ON ua.id=s.assignee_id"
    base += " LEFT JOIN statuses st ON st.key=s.status_key"
    where = " WHERE s.deleted=" + ("1" if deleted else "0")
    args = []
    if not deleted:
        scope_sql, scope_args = _scope_sql()
        where += scope_sql
        args += scope_args
    else:
        if not has_perm("samples.view.all"):
            where += " AND (s.assignee_id=? OR s.created_by=?)"
            args += [g.user["id"], g.user["id"]]

    def build(filter_statuses=True):
        w = where
        a = list(args)
        q = (request.args.get("q") or "").strip()
        if q:
            like = f"%{q}%"
            w += (
                " AND (s.product_name LIKE ? OR s.batch_no LIKE ? OR s.comment LIKE ? OR st.name LIKE ?"
                " OR s.stage LIKE ? OR s.sample_type LIKE ? OR s.subtype LIKE ? OR ua.username LIKE ?"
                " OR ua.full_name LIKE ? OR s.received_date LIKE ? OR CAST(s.id AS TEXT) LIKE ?)"
            )
            a += [like] * 11
        date_from = (request.args.get("date_from") or "").strip()
        date_to = (request.args.get("date_to") or "").strip()
        if date_from:
            w += " AND s.received_date >= ?"
            a.append(date_from)
        if date_to:
            w += " AND s.received_date <= ?"
            a.append(date_to)
        if filter_statuses:
            statuses = [x for x in (request.args.get("statuses") or "").split(",") if x]
            if statuses:
                w += " AND s.status_key IN (" + ",".join("?" * len(statuses)) + ")"
                a += statuses
        stage = (request.args.get("stage") or "").strip()
        if stage:
            w += " AND s.stage=?"
            a.append(stage)
        stype = (request.args.get("sample_type") or "").strip()
        if stype:
            w += " AND s.sample_type=?"
            a.append(stype)
        assignee = (request.args.get("assignee") or "").strip()
        if assignee == "me":
            w += " AND s.assignee_id=?"
            a.append(g.user["id"])
        elif assignee == "unassigned":
            w += " AND s.assignee_id IS NULL"
        elif assignee:
            w += " AND s.assignee_id=?"
            a.append(int(assignee))
        return w, a

    try:
        page = max(1, int(request.args.get("page") or 1))
    except Exception:
        page = 1
    try:
        page_size = int(request.args.get("page_size") or 100)
    except Exception:
        page_size = 100
    page_size = max(1, min(page_size, 500))

    w, a = build(True)
    q_present = bool((request.args.get("q") or "").strip())
    if q_present:
        total = conn.execute("SELECT COUNT(*) AS c" + base + w, a).fetchone()["c"]
    else:
        total = conn.execute("SELECT COUNT(*) AS c FROM samples s" + w, a).fetchone()["c"]
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > total_pages:
        page = total_pages
    rows = conn.execute(
        SAMPLE_SELECT + w + " ORDER BY s.id DESC LIMIT ? OFFSET ?", a + [page_size, (page - 1) * page_size]
    ).fetchall()
    out_rows = [_sample_out(r) for r in rows]
    w2, a2 = build(False)
    counts = {}
    count_sql = (
        "SELECT s.status_key AS k, COUNT(*) AS c" + (base if q_present else " FROM samples s") + w2
        + " GROUP BY s.status_key"
    )
    for r in conn.execute(count_sql, a2):
        counts[r["k"]] = r["c"]
    return jsonify(
        {
            "rows": out_rows,
            "status_counts": counts,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
        }
    )


@samples_bp.route("/api/samples/<int:sid>", methods=["GET"])
@auth_required
def sample_detail(sid):
    conn = get_conn()
    s = _get_sample(conn, sid, include_deleted=True)
    if not s:
        return err("Sample not found", 404)
    if not _can_view(s):
        return err("You do not have permission to view this sample", 403)
    out = _sample_out(s)
    comments = [
        dict(r) for r in conn.execute("SELECT * FROM sample_comments WHERE sample_id=? ORDER BY id ASC", (sid,))
    ]
    files = {"coa": [], "chart": []}
    for r in conn.execute(
        "SELECT * FROM sample_files WHERE sample_id=? AND active=1 AND deleted=0 ORDER BY id DESC", (sid,)
    ):
        files[r["kind"]].append(dict(r))
    history = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM audit_log WHERE entity_type='sample' AND entity_id=? ORDER BY id DESC LIMIT 300", (sid,)
        )
    ]
    transitions = _allowed_transitions(conn, s, g.perms) if not s["deleted"] else []
    editable = [f for f in EDIT_FIELD_PERMS if has_perm("samples.edit") and has_perm(EDIT_FIELD_PERMS[f])]
    perms = {
        "editable_fields": editable,
        "can_assign": has_perm("assign.analyst") and not s["deleted"],
        "can_delete": has_perm("samples.delete") and not s["deleted"],
        "can_restore": has_perm("samples.restore") and bool(s["deleted"]),
        "can_purge": has_perm("samples.purge") and bool(s["deleted"]),
        "can_upload_coa": has_perm("files.upload.coa") and not s["deleted"],
        "can_upload_chart": has_perm("files.upload.chart") and not s["deleted"],
        "can_download": has_perm("files.download"),
        "can_replace": has_perm("files.replace") and not s["deleted"],
        "can_delete_file": has_perm("files.delete") and not s["deleted"],
        "can_comment": has_perm("samples.edit") and has_perm("samples.edit.comment") and not s["deleted"],
    }
    return jsonify(
        {"sample": out, "comments": comments, "files": files, "history": history, "transitions": transitions, "perms": perms}
    )


@samples_bp.route("/api/samples/register", methods=["POST"])
@auth_required
def register_samples():
    if not has_perm("samples.create"):
        return err("You do not have permission to register samples", 403)
    conn = get_conn()
    data = body()
    batches = data.get("batches") or []
    if not isinstance(batches, list) or not batches:
        return err("Add at least one batch number")
    if len(batches) > 1000:
        return err("Too many batches in one registration (maximum 1000)")
    comment = str(data.get("comment") or "").strip()
    time_val = data.get("time")
    if time_val in (None, ""):
        time_val = datetime.datetime.now().strftime("%H:%M")
    try:
        cleaned = _validate_sample_fields(
            conn,
            {
                "product_name": data.get("product_name"),
                "stage": data.get("stage"),
                "sample_type": data.get("sample_type"),
                "subtype": data.get("subtype", ""),
                "received_date": data.get("date") or today_str(),
                "received_time": time_val,
                "comment": comment,
            },
        )
    except ValueError as ex:
        return err(str(ex))
    initial = _initial_status(conn)
    if not initial:
        return err("No sample status is configured")
    created, skipped, seen = [], [], set()
    ts = now_str()
    with tx(conn):
        for raw in batches:
            batch = str(raw).strip()
            if not batch:
                continue
            if len(batch) > 120:
                skipped.append({"batch": batch[:40], "reason": "Batch number is too long"})
                continue
            if batch in seen:
                skipped.append({"batch": batch, "reason": "Repeated in this registration"})
                continue
            seen.add(batch)
            fields = dict(cleaned)
            fields["batch_no"] = batch
            dup = _duplicate_of(conn, fields)
            if dup:
                skipped.append({"batch": batch, "reason": f"Already registered as Sample #{dup['id']}"})
                continue
            cur = conn.execute(
                "INSERT INTO samples(product_name,batch_no,received_date,received_time,stage,sample_type,subtype,"
                "status_key,comment,custom,created_by,created_at,updated_by,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    fields["product_name"], batch, fields["received_date"], fields["received_time"],
                    fields["stage"], fields["sample_type"], fields["subtype"], initial["key"],
                    comment, "{}", g.user["id"], ts, g.user["id"], ts,
                ),
            )
            sid = cur.lastrowid
            created.append({"id": sid, "batch_no": batch})
            desc = f"{fields['product_name']} | Batch {batch} | {fields['stage']} | {fields['sample_type']}"
            if fields["subtype"]:
                desc += f" ({fields['subtype']})"
            audit_row(conn, g.user, "create", "sample", sid, f"Sample registered: {desc}")
            if comment:
                conn.execute(
                    "INSERT INTO sample_comments(sample_id,user_id,username,text,created_at) VALUES(?,?,?,?,?)",
                    (sid, g.user["id"], g.user["username"], comment, ts),
                )
    return jsonify({"created": created, "skipped": skipped})


@samples_bp.route("/api/samples/<int:sid>", methods=["PUT"])
@auth_required
def edit_sample(sid):
    conn = get_conn()
    data = body().get("fields") or {}
    with tx(conn):
        s = _get_sample(conn, sid)
        if not s:
            return err("Sample not found", 404)
        if not _can_view(s):
            return err("You do not have permission to edit this sample", 403)
        try:
            changed = _apply_edit(conn, s, data, g.user)
        except PermissionError as ex:
            return err(str(ex), 403)
        except ValueError as ex:
            return err(str(ex))
    return jsonify({"ok": True, "changed": changed})


@samples_bp.route("/api/samples/bulk/edit", methods=["POST"])
@auth_required
def bulk_edit():
    data = body()
    ids = [int(x) for x in (data.get("ids") or [])]
    fields = data.get("fields") or {}
    if not ids:
        return err("No samples selected")
    conn = get_conn()
    updated, errors = [], []
    with tx(conn):
        for sid in ids:
            s = _get_sample(conn, sid)
            if not s:
                errors.append({"id": sid, "error": "Sample not found"})
                continue
            if not _can_view(s):
                errors.append({"id": sid, "error": "Not permitted"})
                continue
            try:
                if _apply_edit(conn, s, fields, g.user):
                    updated.append(sid)
            except (ValueError, PermissionError) as ex:
                errors.append({"id": sid, "error": str(ex)})
    return jsonify({"updated": updated, "errors": errors})


@samples_bp.route("/api/samples/<int:sid>/transition", methods=["POST"])
@auth_required
def transition_sample(sid):
    data = body()
    conn = get_conn()
    with tx(conn):
        s = _get_sample(conn, sid)
        if not s:
            return err("Sample not found", 404)
        if not _can_view(s):
            return err("You do not have permission to change this sample", 403)
        t = conn.execute("SELECT * FROM transitions WHERE id=?", (int(data.get("transition_id") or 0),)).fetchone()
        if not t or not t["active"]:
            return err("This workflow action does not exist")
        if t["permission"] not in g.perms:
            return err("You do not have permission for this workflow action", 403)
        try:
            _apply_transition(conn, s, t, g.user, data.get("comment") or "")
        except ValueError as ex:
            return err(str(ex))
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/status", methods=["POST"])
@auth_required
def bulk_status():
    data = body()
    ids = [int(x) for x in (data.get("ids") or [])]
    if not ids:
        return err("No samples selected")
    conn = get_conn()
    t = conn.execute("SELECT * FROM transitions WHERE id=?", (int(data.get("transition_id") or 0),)).fetchone()
    if not t or not t["active"]:
        return err("This workflow action does not exist")
    if t["permission"] not in g.perms:
        return err("You do not have permission for this workflow action", 403)
    updated, errors = [], []
    with tx(conn):
        for sid in ids:
            s = _get_sample(conn, sid)
            if not s:
                errors.append({"id": sid, "error": "Sample not found"})
                continue
            if not _can_view(s):
                errors.append({"id": sid, "error": "Not permitted"})
                continue
            try:
                _apply_transition(conn, s, t, g.user, data.get("comment") or "")
                updated.append(sid)
            except ValueError as ex:
                errors.append({"id": sid, "error": str(ex)})
    return jsonify({"updated": updated, "errors": errors})


@samples_bp.route("/api/samples/allowed-transitions", methods=["POST"])
@auth_required
def allowed_transitions_for_selection():
    ids = [int(x) for x in (body().get("ids") or [])]
    conn = get_conn()
    common = None
    for sid in ids:
        s = _get_sample(conn, sid)
        if not s:
            continue
        trs = [t for t in _allowed_transitions(conn, s, g.perms) if t["ok"]]
        ids_here = {t["id"] for t in trs}
        common = ids_here if common is None else (common & ids_here)
        if common is not None and not common:
            break
    if not ids:
        return jsonify({"transitions": []})
    out = []
    if common:
        first = _get_sample(conn, ids[0])
        out = [t for t in _allowed_transitions(conn, first, g.perms) if t["id"] in common]
    return jsonify({"transitions": out})


@samples_bp.route("/api/samples/<int:sid>/assign", methods=["POST"])
@auth_required
def assign_sample(sid):
    if not has_perm("assign.analyst"):
        return err("You do not have permission to assign samples", 403)
    conn = get_conn()
    data = body()
    uid = data.get("user_id")
    with tx(conn):
        s = _get_sample(conn, sid)
        if not s:
            return err("Sample not found", 404)
        _validate_sample_fields(conn, {"assignee_id": uid})
        try:
            _apply_edit(conn, s, {"assignee_id": uid}, g.user)
        except (ValueError, PermissionError) as ex:
            return err(str(ex))
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/assign", methods=["POST"])
@auth_required
def bulk_assign():
    if not has_perm("assign.analyst"):
        return err("You do not have permission to assign samples", 403)
    data = body()
    ids = [int(x) for x in (data.get("ids") or [])]
    uid = data.get("user_id")
    conn = get_conn()
    updated, errors = [], []
    with tx(conn):
        for sid in ids:
            s = _get_sample(conn, sid)
            if not s:
                errors.append({"id": sid, "error": "Sample not found"})
                continue
            try:
                if _apply_edit(conn, s, {"assignee_id": uid}, g.user):
                    updated.append(sid)
            except (ValueError, PermissionError) as ex:
                errors.append({"id": sid, "error": str(ex)})
    return jsonify({"updated": updated, "errors": errors})


@samples_bp.route("/api/samples/<int:sid>/comment", methods=["POST"])
@auth_required
def add_comment(sid):
    if not (has_perm("samples.edit") and has_perm("samples.edit.comment")):
        return err("You do not have permission to comment on samples", 403)
    text = str(body().get("text") or "").strip()
    if not text:
        return err("Comment text is empty")
    if len(text) > 4000:
        return err("Comment is too long")
    conn = get_conn()
    with tx(conn):
        s = _get_sample(conn, sid)
        if not s:
            return err("Sample not found", 404)
        if not _can_view(s):
            return err("You do not have permission to comment on this sample", 403)
        ts = now_str()
        conn.execute(
            "INSERT INTO sample_comments(sample_id,user_id,username,text,created_at) VALUES(?,?,?,?,?)",
            (sid, g.user["id"], g.user["username"], text, ts),
        )
        conn.execute("UPDATE samples SET comment=?, updated_by=?, updated_at=? WHERE id=?", (text, g.user["id"], ts, sid))
        audit_row(conn, g.user, "comment", "sample", sid, f"Comment added: {text}", "Comment", "", text)
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/comment", methods=["POST"])
@auth_required
def bulk_comment():
    if not (has_perm("samples.edit") and has_perm("samples.edit.comment")):
        return err("You do not have permission to comment on samples", 403)
    data = body()
    ids = [int(x) for x in (data.get("ids") or [])]
    text = str(data.get("text") or "").strip()
    if not ids:
        return err("No samples selected")
    if not text:
        return err("Comment text is empty")
    conn = get_conn()
    updated, errors = [], []
    ts = now_str()
    with tx(conn):
        for sid in ids:
            s = _get_sample(conn, sid)
            if not s or not _can_view(s):
                errors.append({"id": sid, "error": "Not permitted"})
                continue
            conn.execute(
                "INSERT INTO sample_comments(sample_id,user_id,username,text,created_at) VALUES(?,?,?,?,?)",
                (sid, g.user["id"], g.user["username"], text, ts),
            )
            conn.execute("UPDATE samples SET comment=?, updated_by=?, updated_at=? WHERE id=?", (text, g.user["id"], ts, sid))
            audit_row(conn, g.user, "comment", "sample", sid, f"Comment added: {text}", "Comment", "", text)
            updated.append(sid)
    return jsonify({"updated": updated, "errors": errors})


@samples_bp.route("/api/samples/<int:sid>", methods=["DELETE"])
@auth_required
def delete_sample(sid):
    if not has_perm("samples.delete"):
        return err("You do not have permission to delete samples", 403)
    conn = get_conn()
    with tx(conn):
        s = _get_sample(conn, sid)
        if not s:
            return err("Sample not found", 404)
        if not _can_view(s):
            return err("You do not have permission to delete this sample", 403)
        ts = now_str()
        conn.execute("UPDATE samples SET deleted=1, deleted_by=?, deleted_at=?, updated_by=?, updated_at=? WHERE id=?",
                     (g.user["id"], ts, g.user["id"], ts, sid))
        audit_row(conn, g.user, "delete", "sample", sid,
                  f"Sample deleted (moved to Recycle Bin): {s['product_name']} | Batch {s['batch_no']}")
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/delete", methods=["POST"])
@auth_required
def bulk_delete():
    if not has_perm("samples.delete"):
        return err("You do not have permission to delete samples", 403)
    ids = [int(x) for x in (body().get("ids") or [])]
    conn = get_conn()
    updated, errors = [], []
    ts = now_str()
    with tx(conn):
        for sid in ids:
            s = _get_sample(conn, sid)
            if not s:
                errors.append({"id": sid, "error": "Sample not found"})
                continue
            if not _can_view(s):
                errors.append({"id": sid, "error": "Not permitted"})
                continue
            conn.execute("UPDATE samples SET deleted=1, deleted_by=?, deleted_at=?, updated_by=?, updated_at=? WHERE id=?",
                         (g.user["id"], ts, g.user["id"], ts, sid))
            audit_row(conn, g.user, "delete", "sample", sid,
                      f"Sample deleted (moved to Recycle Bin): {s['product_name']} | Batch {s['batch_no']}")
            updated.append(sid)
    return jsonify({"updated": updated, "errors": errors})


def _restore_one(conn, sid, user):
    s = _get_sample(conn, sid, include_deleted=True)
    if not s:
        raise ValueError("Sample not found")
    if not s["deleted"]:
        raise ValueError("Sample is not in the Recycle Bin")
    fields = {k: s[k] for k in ("product_name", "batch_no", "stage", "sample_type", "subtype")}
    dup = _duplicate_of(conn, fields, exclude_id=sid)
    if dup:
        raise ValueError(f"Cannot restore: Sample #{dup['id']} already has the same Product, Batch, Stage and Type")
    conn.execute("UPDATE samples SET deleted=0, deleted_by=NULL, deleted_at=NULL, updated_by=?, updated_at=? WHERE id=?",
                 (user["id"], now_str(), sid))
    audit_row(conn, user, "restore", "sample", sid,
              f"Sample restored from Recycle Bin: {s['product_name']} | Batch {s['batch_no']}")


@samples_bp.route("/api/samples/<int:sid>/restore", methods=["POST"])
@auth_required
def restore_sample(sid):
    if not has_perm("samples.restore"):
        return err("You do not have permission to restore samples", 403)
    conn = get_conn()
    try:
        with tx(conn):
            _restore_one(conn, sid, g.user)
    except ValueError as ex:
        return err(str(ex))
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/restore", methods=["POST"])
@auth_required
def bulk_restore():
    if not has_perm("samples.restore"):
        return err("You do not have permission to restore samples", 403)
    ids = [int(x) for x in (body().get("ids") or [])]
    conn = get_conn()
    updated, errors = [], []
    with tx(conn):
        for sid in ids:
            try:
                _restore_one(conn, sid, g.user)
                updated.append(sid)
            except ValueError as ex:
                errors.append({"id": sid, "error": str(ex)})
    return jsonify({"updated": updated, "errors": errors})


def _purge_one(conn, sid, user, data_dir):
    s = _get_sample(conn, sid, include_deleted=True)
    if not s:
        raise ValueError("Sample not found")
    if not s["deleted"]:
        raise ValueError("Only samples in the Recycle Bin can be permanently deleted")
    paths = []
    for f in conn.execute("SELECT * FROM sample_files WHERE sample_id=?", (sid,)):
        paths.append(os.path.join(data_dir, "uploads", f["kind"], str(sid), f["stored_name"]))
    conn.execute("DELETE FROM sample_files WHERE sample_id=?", (sid,))
    conn.execute("DELETE FROM sample_comments WHERE sample_id=?", (sid,))
    conn.execute("DELETE FROM audit_log WHERE entity_type='sample' AND entity_id=?", (sid,))
    conn.execute("DELETE FROM samples WHERE id=?", (sid,))
    audit_row(conn, user, "purge", "recycle", sid,
              f"Permanently deleted Sample #{sid}: {s['product_name']} | Batch {s['batch_no']} and its history")
    return paths


def _remove_paths(paths):
    # Disk cleanup runs after the database commit so a write lock never waits on file I/O.
    for p in paths:
        try:
            os.remove(p)
        except Exception:
            pass


@samples_bp.route("/api/samples/<int:sid>/purge", methods=["DELETE"])
@auth_required
def purge_sample(sid):
    if not has_perm("samples.purge"):
        return err("You do not have permission to permanently delete samples", 403)
    conn = get_conn()
    try:
        with tx(conn):
            paths = _purge_one(conn, sid, g.user, g.data_dir)
    except ValueError as ex:
        return err(str(ex))
    _remove_paths(paths)
    return jsonify({"ok": True})


@samples_bp.route("/api/samples/bulk/purge", methods=["POST"])
@auth_required
def bulk_purge():
    if not has_perm("samples.purge"):
        return err("You do not have permission to permanently delete samples", 403)
    ids = [int(x) for x in (body().get("ids") or [])]
    conn = get_conn()
    updated, errors, paths = [], [], []
    with tx(conn):
        for sid in ids:
            try:
                paths.extend(_purge_one(conn, sid, g.user, g.data_dir))
                updated.append(sid)
            except ValueError as ex:
                errors.append({"id": sid, "error": str(ex)})
    _remove_paths(paths)
    return jsonify({"updated": updated, "errors": errors})


@samples_bp.route("/api/recycle/empty", methods=["POST"])
@auth_required
def empty_recycle():
    if not has_perm("samples.purge"):
        return err("You do not have permission to permanently delete samples", 403)
    conn = get_conn()
    ids = [r["id"] for r in conn.execute("SELECT id FROM samples WHERE deleted=1")]
    paths = []
    with tx(conn):
        for sid in ids:
            try:
                paths.extend(_purge_one(conn, sid, g.user, g.data_dir))
            except ValueError:
                pass
    _remove_paths(paths)
    return jsonify({"ok": True, "purged": len(ids)})


# ------------------------------------------------------------------ files


def _file_out(r):
    return dict(r)


def _ext_ok(kind, filename):
    ext = os.path.splitext(filename or "")[1].lower()
    if kind == "coa":
        return ext in COA_EXTS
    if kind == "chart":
        return ext in CHART_EXTS
    return False


def _store_upload(sample_id, kind, file_storage, data_dir):
    ext = os.path.splitext(file_storage.filename or "")[1].lower()
    stored = uuid.uuid4().hex + ext
    folder = os.path.join(data_dir, "uploads", kind, str(sample_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, stored)
    file_storage.save(path)
    size = os.path.getsize(path)
    return stored, size


def _safe_original_name(name):
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    return name[:200] or "file"


@samples_bp.route("/api/samples/<int:sid>/files", methods=["POST"])
@auth_required
def upload_files(sid):
    kind = request.form.get("kind", "")
    if kind not in ("coa", "chart"):
        return err("Invalid file kind")
    if kind == "coa" and not has_perm("files.upload.coa"):
        return err("You do not have permission to upload COA files", 403)
    if kind == "chart" and not has_perm("files.upload.chart"):
        return err("You do not have permission to upload Sample Chart files", 403)
    files = request.files.getlist("files")
    if not files:
        return err("No files were selected")
    conn = get_conn()
    s = _get_sample(conn, sid)
    if not s:
        return err("Sample not found", 404)
    if not _can_view(s):
        return err("You do not have permission to upload files to this sample", 403)
    saved, errors = [], []
    staged = []
    for fs in files:
        name = _safe_original_name(fs.filename)
        if not _ext_ok(kind, name):
            allowed = "Excel (.xlsx, .xlsm, .xls, .csv)" if kind == "coa" else "PDF (.pdf)"
            errors.append({"name": name, "error": f"Only {allowed} files are allowed"})
            continue
        stored, size = _store_upload(sid, kind, fs, g.data_dir)
        staged.append((name, stored, size))
    try:
        with tx(conn):
            for name, stored, size in staged:
                cur = conn.execute(
                    "INSERT INTO sample_files(sample_id,kind,original_name,stored_name,size,version,active,deleted,"
                    "uploaded_by,uploaded_by_name,uploaded_at) VALUES(?,?,?,?,?,1,1,0,?,?,?)",
                    (sid, kind, name, stored, size, g.user["id"], g.user["username"], now_str()),
                )
                saved.append({"id": cur.lastrowid, "kind": kind, "original_name": name})
                label = "COA" if kind == "coa" else "Sample Chart"
                audit_row(conn, g.user, "file_upload", "sample", sid, f"Uploaded {label} file: {name}", label, "", name)
    except Exception:
        _remove_paths([os.path.join(g.data_dir, "uploads", kind, str(sid), s[1]) for s in staged])
        raise
    return jsonify({"saved": saved, "errors": errors})


@samples_bp.route("/api/files/<int:fid>/replace", methods=["POST"])
@auth_required
def replace_file(fid):
    if not has_perm("files.replace"):
        return err("You do not have permission to replace files", 403)
    conn = get_conn()
    f = conn.execute("SELECT * FROM sample_files WHERE id=? AND deleted=0", (fid,)).fetchone()
    if not f:
        return err("File not found", 404)
    s = _get_sample(conn, f["sample_id"])
    if not s:
        return err("Sample not found", 404)
    fs = request.files.get("file")
    if not fs:
        return err("No file was selected")
    name = _safe_original_name(fs.filename)
    if not _ext_ok(f["kind"], name):
        allowed = "Excel (.xlsx, .xlsm, .xls, .csv)" if f["kind"] == "coa" else "PDF (.pdf)"
        return err(f"Only {allowed} files are allowed")
    stored, size = _store_upload(f["sample_id"], f["kind"], fs, g.data_dir)
    try:
        with tx(conn):
            conn.execute("UPDATE sample_files SET active=0 WHERE id=?", (fid,))
            cur = conn.execute(
                "INSERT INTO sample_files(sample_id,kind,original_name,stored_name,size,version,active,deleted,"
                "uploaded_by,uploaded_by_name,uploaded_at) VALUES(?,?,?,?,?,?,1,0,?,?,?)",
                (f["sample_id"], f["kind"], name, stored, size, (f["version"] or 1) + 1,
                 g.user["id"], g.user["username"], now_str()),
            )
            label = "COA" if f["kind"] == "coa" else "Sample Chart"
            audit_row(conn, g.user, "file_replace", "sample", f["sample_id"],
                      f"Replaced {label} file: {f['original_name']} -> {name}", label, f["original_name"], name)
    except Exception:
        _remove_paths([os.path.join(g.data_dir, "uploads", f["kind"], str(f["sample_id"]), stored)])
        raise
    return jsonify({"ok": True, "id": cur.lastrowid})


@samples_bp.route("/api/files/<int:fid>", methods=["DELETE"])
@auth_required
def delete_file(fid):
    if not has_perm("files.delete"):
        return err("You do not have permission to delete files", 403)
    conn = get_conn()
    f = conn.execute("SELECT * FROM sample_files WHERE id=? AND deleted=0", (fid,)).fetchone()
    if not f:
        return err("File not found", 404)
    with tx(conn):
        conn.execute("UPDATE sample_files SET active=0, deleted=1 WHERE id=?", (fid,))
        try:
            os.remove(os.path.join(g.data_dir, "uploads", f["kind"], str(f["sample_id"]), f["stored_name"]))
        except Exception:
            pass
        label = "COA" if f["kind"] == "coa" else "Sample Chart"
        audit_row(conn, g.user, "file_delete", "sample", f["sample_id"],
                  f"Deleted {label} file: {f['original_name']}", label, f["original_name"], "")
    return jsonify({"ok": True})


def _get_file_for_access(fid):
    conn = get_conn()
    f = conn.execute("SELECT * FROM sample_files WHERE id=?", (fid,)).fetchone()
    if not f:
        return None, err("File not found", 404)
    s = _get_sample(conn, f["sample_id"], include_deleted=True)
    if not s or not _can_view(s):
        return None, err("You do not have permission to access this file", 403)
    path = os.path.join(g.data_dir, "uploads", f["kind"], str(f["sample_id"]), f["stored_name"])
    if not os.path.exists(path):
        return None, err("The file is missing from storage", 404)
    return (f, path), None


@samples_bp.route("/api/files/<int:fid>/download", methods=["GET"])
@auth_required
def download_file(fid):
    if not has_perm("files.download"):
        return err("You do not have permission to download files", 403)
    res, e = _get_file_for_access(fid)
    if e:
        return e
    f, path = res
    inline = request.args.get("inline") == "1"
    return send_file(path, download_name=f["original_name"], as_attachment=not inline)


@samples_bp.route("/api/files/<int:fid>/preview", methods=["GET"])
@auth_required
def preview_coa(fid):
    if not has_perm("files.download"):
        return err("You do not have permission to preview files", 403)
    res, e = _get_file_for_access(fid)
    if e:
        return e
    f, path = res
    if f["kind"] != "coa":
        return err("Preview is only available for COA spreadsheets")
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = []
        for ws in wb.worksheets[:5]:
            rows = []
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 250:
                    rows.append(["... (truncated)"] + [""] * 3)
                    break
                vals = []
                for v in row[:30]:
                    if v is None:
                        vals.append("")
                    elif isinstance(v, (datetime.datetime, datetime.date)):
                        vals.append(v.strftime("%Y-%m-%d"))
                    else:
                        vals.append(str(v))
                while vals and vals[-1] == "":
                    vals.pop()
                rows.append(vals)
            sheets.append({"name": ws.title, "rows": rows})
        try:
            wb.close()
        except Exception:
            pass
        return jsonify({"sheets": sheets})
    except Exception as ex:
        return err(f"Could not read this spreadsheet: {ex}")


def query_for_export(params):
    """Return non-deleted samples matching the same filters as the list view."""
    conn = get_conn()
    where = " WHERE s.deleted=0"
    args = []
    scope_sql, scope_args = _scope_sql()
    where += scope_sql
    args += scope_args
    q = (params.get("q") or "").strip()
    if q:
        like = f"%{q}%"
        where += (
            " AND (s.product_name LIKE ? OR s.batch_no LIKE ? OR s.comment LIKE ? OR st.name LIKE ?"
            " OR s.stage LIKE ? OR s.sample_type LIKE ? OR s.subtype LIKE ? OR ua.username LIKE ?"
            " OR ua.full_name LIKE ? OR s.received_date LIKE ? OR CAST(s.id AS TEXT) LIKE ?)"
        )
        args += [like] * 11
    if params.get("date_from"):
        where += " AND s.received_date >= ?"
        args.append(params["date_from"])
    if params.get("date_to"):
        where += " AND s.received_date <= ?"
        args.append(params["date_to"])
    statuses = [x for x in (params.get("statuses") or "").split(",") if x]
    if statuses:
        where += " AND s.status_key IN (" + ",".join("?" * len(statuses)) + ")"
        args += statuses
    if params.get("stage"):
        where += " AND s.stage=?"
        args.append(params["stage"])
    if params.get("sample_type"):
        where += " AND s.sample_type=?"
        args.append(params["sample_type"])
    assignee = (params.get("assignee") or "").strip()
    if assignee == "me":
        where += " AND s.assignee_id=?"
        args.append(g.user["id"])
    elif assignee == "unassigned":
        where += " AND s.assignee_id IS NULL"
    elif assignee:
        where += " AND s.assignee_id=?"
        args.append(int(assignee))
    rows = conn.execute(SAMPLE_SELECT + where + " ORDER BY s.id DESC LIMIT 5000", args).fetchall()
    return [_sample_out(r) for r in rows]


def get_sample_for_export(sid):
    conn = get_conn()
    r = _get_sample(conn, sid)
    if not r:
        return None
    if not _can_view(r):
        return None
    return _sample_out(r)
