import io
import json
import os
import xml.sax.saxutils as saxutils

from flask import Blueprint, g, jsonify, request, send_file

import db
import protect
import samples as samples_mod
from db import audit_row, now_str, tx
from security import auth_required, body, err, get_conn, has_perm

reports_bp = Blueprint("reports", __name__)

REPORT_COLUMNS = [
    ("id", "Sample #"),
    ("product_name", "Product Name"),
    ("batch_no", "Batch No"),
    ("received_date", "Received Date"),
    ("received_time", "Time"),
    ("stage", "Stage"),
    ("sample_type", "Sample Type"),
    ("subtype", "Type Detail"),
    ("status_name", "Status"),
    ("assignee_name", "Analyst"),
    ("assigned_by_name", "Assigned By"),
    ("assigned_at", "Assigned At"),
    ("reviewed_by_name", "Reviewed By"),
    ("reviewed_at", "Reviewed At"),
    ("approved_by_name", "Approved By"),
    ("approved_at", "Approved At"),
    ("comment", "Comment"),
    ("coa_count", "COA"),
    ("chart_count", "Charts"),
    ("created_by_name", "Registered By"),
    ("created_at", "Registered At"),
    ("updated_at", "Updated At"),
]

WEIGHTS = {
    "id": 0.5, "product_name": 1.9, "batch_no": 1.1, "received_date": 1.0, "received_time": 0.7,
    "stage": 1.35, "sample_type": 1.35, "subtype": 1.35, "status_name": 0.9, "comment": 2.8,
    "coa_count": 0.55, "chart_count": 0.55, "assignee_name": 1.2, "created_at": 1.1, "updated_at": 1.1,
}

PAPERS = {}
_RL_READY = False
colors = ParagraphStyle = mm = Image = Paragraph = SimpleDocTemplate = Spacer = Table = TableStyle = NumberedCanvas = None
A3 = A4 = letter = landscape = portrait = None


def _rl():
    """Import reportlab lazily so application start-up does not pay for it."""
    global _RL_READY, colors, ParagraphStyle, mm, Image, Paragraph, SimpleDocTemplate
    global Spacer, Table, TableStyle, PAPERS, NumberedCanvas
    global A3, A4, letter, landscape, portrait
    if _RL_READY:
        return
    from reportlab.lib import colors as _colors
    from reportlab.lib.pagesizes import A3 as _A3, A4 as _A4, landscape as _landscape, letter as _letter, portrait as _portrait
    from reportlab.lib.styles import ParagraphStyle as _ParagraphStyle
    from reportlab.lib.units import mm as _mm
    from reportlab.pdfgen import canvas as _rl_canvas
    from reportlab.platypus import (
        Image as _Image, Paragraph as _Paragraph, SimpleDocTemplate as _SimpleDocTemplate,
        Spacer as _Spacer, Table as _Table, TableStyle as _TableStyle,
    )
    colors = _colors
    A3, A4, letter, landscape, portrait = _A3, _A4, _letter, _landscape, _portrait
    ParagraphStyle = _ParagraphStyle
    mm = _mm
    Image = _Image
    Paragraph = _Paragraph
    SimpleDocTemplate = _SimpleDocTemplate
    Spacer = _Spacer
    Table = _Table
    TableStyle = _TableStyle
    PAPERS = {"A4": A4, "A3": A3, "Letter": letter}

    class _NumberedCanvas(_rl_canvas.Canvas):
        def __init__(self, *args, footer_text="", header_left="", header_right="", **kwargs):
            self._footer_text = footer_text
            self._header_left = header_left
            self._header_right = header_right
            self._saved = []
            _rl_canvas.Canvas.__init__(self, *args, **kwargs)

        def showPage(self):
            self._saved.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._saved)
            for state in self._saved:
                self.__dict__.update(state)
                self._draw_decor(total)
                _rl_canvas.Canvas.showPage(self)
            _rl_canvas.Canvas.save(self)

        def _draw_decor(self, total):
            w, h = self._pagesize
            self.saveState()
            self.setStrokeColor(colors.HexColor("#64748b"))
            self.setLineWidth(0.5)
            self.setFillColor(colors.black)
            self.setFont("Helvetica-Bold", 7.5)
            y_top = h - 18
            if self._header_left:
                self.drawString(20, y_top, self._header_left[:120])
            if self._header_right:
                self.drawRightString(w - 20, y_top, self._header_right[:120])
            self.line(20, y_top - 4, w - 20, y_top - 4)
            self.line(20, 26, w - 20, 26)
            if self._footer_text:
                self.drawString(20, 15, self._footer_text[:140])
            self.drawRightString(w - 20, 15, f"Page {self._pageNumber} of {total}")
            self.restoreState()

    NumberedCanvas = _NumberedCanvas
    _RL_READY = True


def _label_map(conn):
    m = {k: v for k, v in REPORT_COLUMNS}
    for r in conn.execute("SELECT key, label FROM custom_columns"):
        m[f"custom:{r['key']}"] = r["label"]
    return m


def _cell_value(row, key):
    if key.startswith("custom:"):
        return str((row.get("custom") or {}).get(key.split(":", 1)[1], "") or "")
    if key in ("assignee_name", "assigned_by_name", "reviewed_by_name", "approved_by_name", "created_by_name"):
        return row.get(key) or ""
    v = row.get(key)
    return "" if v is None else str(v)


def _esc(text):
    return saxutils.escape(str(text)).replace("\n", "<br/>")


def _build_story(conn, config, rows, meta, detail):
    _rl()
    fs = float(config.get("font_size") or 8)
    fs = max(5.5, min(16, fs))
    black = colors.black
    title_style = ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=max(13, fs + 6), leading=max(16, fs + 9),
                                 textColor=black, alignment=1, spaceAfter=2)
    sub_style = ParagraphStyle("s", fontName="Helvetica-Bold", fontSize=fs + 2, leading=fs + 5, textColor=black,
                               alignment=1, spaceAfter=4)
    meta_style = ParagraphStyle("m", fontName="Helvetica-Bold", fontSize=fs, leading=fs + 3, textColor=black)
    head_style = ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=fs - 0.5, leading=fs + 1.5,
                                textColor=black, alignment=1)
    body_style = ParagraphStyle("b", fontName="Helvetica-Bold", fontSize=fs - 0.5, leading=fs + 1.8,
                                textColor=black)
    sec_style = ParagraphStyle("sec", fontName="Helvetica-Bold", fontSize=fs + 2.5, leading=fs + 5.5,
                               textColor=black, spaceBefore=8, spaceAfter=3)
    detail_style = ParagraphStyle("d", fontName="Helvetica-Bold", fontSize=fs - 0.5, leading=fs + 2.2,
                                  textColor=black, leftIndent=6, spaceAfter=1)

    story = []
    logo_path = None
    if config.get("show_logo"):
        logo_file = db.get_setting(conn, "logo_file", "")
        if logo_file:
            cand = os.path.join(g.data_dir, "uploads", "branding", logo_file)
            if os.path.exists(cand) and cand.lower().endswith((".png", ".jpg", ".jpeg")):
                logo_path = cand
        if not logo_path:
            cand = os.path.join(g.data_dir, "uploads", "branding", "logo.png")
            if os.path.exists(cand):
                logo_path = cand
    title_cells = []
    if logo_path:
        try:
            img = Image(logo_path, width=15 * mm, height=15 * mm, kind="proportional")
            img.hAlign = "LEFT"
            title_cells = [img, Paragraph(_esc(config.get("title") or "Report"), title_style)]
        except Exception:
            title_cells = [Paragraph(_esc(config.get("title") or "Report"), title_style)]
    else:
        title_cells = [Paragraph(_esc(config.get("title") or "Report"), title_style)]
    header_tbl = Table([title_cells], colWidths=[18 * mm, None] if logo_path else [None])
    header_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                    ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(header_tbl)
    if config.get("subtitle"):
        story.append(Paragraph(_esc(config["subtitle"]), sub_style))
    if config.get("show_generated", True):
        story.append(Paragraph(
            f"Generated: {_esc(meta['generated'])} &nbsp;&nbsp;|&nbsp;&nbsp; Generated by: {_esc(meta['user'])}"
            f" &nbsp;&nbsp;|&nbsp;&nbsp; Scope: {_esc(meta['scope_desc'])} &nbsp;&nbsp;|&nbsp;&nbsp; "
            f"Samples in report: {meta['count']}",
            meta_style))
        if meta.get("filters_desc"):
            story.append(Paragraph(f"Filters: {_esc(meta['filters_desc'])}", meta_style))
    if config.get("extra_note"):
        story.append(Spacer(1, 3))
        story.append(Paragraph(_esc(config["extra_note"]), meta_style))
    story.append(Spacer(1, 6))

    if config.get("summary", True):
        counts = meta.get("status_counts") or []
        if counts:
            txt = "Status Summary:  " + "   |   ".join(f"{_esc(n)}: {c}" for n, c in counts)
            story.append(Paragraph(txt, meta_style))
            story.append(Spacer(1, 5))

    labels = _label_map(conn)
    cols = [c for c in (config.get("columns") or []) if c in labels]
    if not cols and meta.get("all_default_columns"):
        cols = [k for k, _ in REPORT_COLUMNS]
    avail = meta["frame_width"]
    weights = [WEIGHTS.get(c, 1.25) for c in cols]
    if weights:
        col_widths = [avail * w / sum(weights) for w in weights]
        data = [[Paragraph(_esc(labels[c]), head_style) for c in cols]]
        for row in rows:
            data.append([Paragraph(_esc(_cell_value(row, c)), body_style) for c in cols])
        tbl = Table(data, colWidths=col_widths, repeatRows=1)
        style = [
            ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#94a3b8")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 2.5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 2.5),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]
        for i in range(1, len(data)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#f1f5f9")))
        tbl.setStyle(TableStyle(style))
        story.append(tbl)

    if config.get("show_detail", True) and detail:
        story.append(Spacer(1, 10))
        story.append(Paragraph("Sample Details", sec_style))
        for row in rows:
            d = detail.get(row["id"])
            if not d:
                continue
            story.append(Paragraph(
                _esc(f"Sample #{row['id']}  |  {row['product_name']}  |  Batch {row['batch_no']}  |  "
                      f"{row['status_name'] or row['status_key']}"), detail_style))
            line = (f"Stage: {row['stage']} | Type: {row['sample_type']}"
                    + (f" ({row['subtype']})" if row.get("subtype") else "")
                    + f" | Received: {row['received_date']} {row.get('received_time') or ''}"
                    + f" | Assigned: {row.get('assignee_name') or '-'}")
            if row.get("reviewed_by_name"):
                line += f" | Reviewed by: {row['reviewed_by_name']} ({row.get('reviewed_at') or ''})"
            if row.get("approved_by_name"):
                line += f" | Approved by: {row['approved_by_name']} ({row.get('approved_at') or ''})"
            story.append(Paragraph(_esc(line), detail_style))
            for ck, cv in (row.get("custom") or {}).items():
                if cv:
                    story.append(Paragraph(_esc(f"{labels.get('custom:' + ck, ck)}: {cv}"), detail_style))
            if row.get("comment"):
                story.append(Paragraph(_esc(f"Latest comment: {row['comment']}"), detail_style))
            if config.get("detail_files", True):
                coa = ", ".join(f["original_name"] for f in d["files"]["coa"]) or "-"
                charts = ", ".join(f["original_name"] for f in d["files"]["chart"]) or "-"
                story.append(Paragraph(_esc(f"COA files: {coa}  |  Sample Chart files: {charts}"), detail_style))
            if config.get("detail_comments", True) and d["comments"]:
                for c in d["comments"]:
                    story.append(Paragraph(_esc(f"[{c['created_at']}] {c['username']}: {c['text']}"), detail_style))
            if config.get("detail_history", True) and d["history"]:
                for h in d["history"][:60]:
                    story.append(Paragraph(_esc(f"[{h['ts']}] {h['username']}: {h['summary']}"), detail_style))
            story.append(Spacer(1, 3))
    return story


@reports_bp.route("/api/report-templates", methods=["GET"])
@auth_required
def list_templates():
    conn = get_conn()
    out = []
    for r in conn.execute("SELECT * FROM report_templates ORDER BY builtin DESC, name"):
        out.append({"id": r["id"], "name": r["name"], "config": json.loads(r["config"]), "builtin": r["builtin"],
                    "updated_at": r["updated_at"], "created_by": r["created_by"]})
    labels = _label_map(conn)
    cols = [{"key": k, "label": v} for k, v in REPORT_COLUMNS]
    for r in conn.execute("SELECT key, label FROM custom_columns ORDER BY sort, id"):
        cols.append({"key": f"custom:{r['key']}", "label": r["label"]})
    return jsonify({"templates": out, "columns": cols})


def _clean_config(cfg):
    _rl()
    base = dict(json.loads(json.dumps(cfg or {})))
    allowed = ["title", "subtitle", "paper", "orientation", "font_size", "show_logo", "header_left", "header_right",
               "footer", "show_generated", "summary", "show_detail", "detail_comments", "detail_files",
               "detail_history", "extra_note", "columns"]
    out = {k: base.get(k) for k in allowed if k in base}
    if out.get("paper") not in PAPERS:
        out["paper"] = "A4"
    if out.get("orientation") not in ("portrait", "landscape"):
        out["orientation"] = "landscape"
    if not isinstance(out.get("columns"), list):
        out["columns"] = []
    return out


@reports_bp.route("/api/report-templates", methods=["POST"])
@auth_required
def create_template():
    if not has_perm("report.designer"):
        return err("You do not have permission to use the report designer", 403)
    data = body()
    name = str(data.get("name") or "").strip()
    if not name:
        return err("Template name is required")
    cfg = _clean_config(data.get("config"))
    conn = get_conn()
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO report_templates(name,config,builtin,created_by,updated_at) VALUES(?,?,0,?,?)",
            (name, json.dumps(cfg), g.user["username"], now_str()),
        )
        audit_row(conn, g.user, "template_create", "report_template", cur.lastrowid, f"Report template created: {name}")
    return jsonify({"id": cur.lastrowid})


@reports_bp.route("/api/report-templates/<int:tid>", methods=["PUT"])
@auth_required
def update_template(tid):
    data = body()
    conn = get_conn()
    with tx(conn):
        t = conn.execute("SELECT * FROM report_templates WHERE id=?", (tid,)).fetchone()
        if not t:
            return err("Template not found", 404)
        if t["builtin"] and not has_perm("report.designer"):
            return err("You do not have permission to edit this template", 403)
        if not has_perm("report.designer") and not has_perm("report.export"):
            return err("You do not have permission to edit report templates", 403)
        name = str(data.get("name") or t["name"]).strip() or t["name"]
        cfg = _clean_config(data.get("config") if "config" in data else json.loads(t["config"]))
        conn.execute("UPDATE report_templates SET name=?, config=?, updated_at=? WHERE id=?",
                     (name, json.dumps(cfg), now_str(), tid))
        audit_row(conn, g.user, "template_edit", "report_template", tid, f"Report template updated: {name}")
    return jsonify({"ok": True})


@reports_bp.route("/api/report-templates/<int:tid>", methods=["DELETE"])
@auth_required
def delete_template(tid):
    if not has_perm("report.designer"):
        return err("You do not have permission to delete report templates", 403)
    conn = get_conn()
    with tx(conn):
        t = conn.execute("SELECT * FROM report_templates WHERE id=?", (tid,)).fetchone()
        if not t:
            return err("Template not found", 404)
        if t["builtin"]:
            return err("The built-in template cannot be deleted (you can edit it)")
        conn.execute("DELETE FROM report_templates WHERE id=?", (tid,))
        audit_row(conn, g.user, "template_delete", "report_template", tid, f"Report template deleted: {t['name']}")
    return jsonify({"ok": True})


def _describe_filters(f):
    parts = []
    if f.get("q"):
        parts.append(f"Search '{f['q']}'")
    if f.get("date_from"):
        parts.append(f"From {f['date_from']}")
    if f.get("date_to"):
        parts.append(f"To {f['date_to']}")
    if f.get("statuses"):
        parts.append("Status: " + ", ".join(samples_mod_status_names(f["statuses"])))
    if f.get("stage"):
        parts.append(f"Stage: {f['stage']}")
    if f.get("sample_type"):
        parts.append(f"Type: {f['sample_type']}")
    if f.get("assignee"):
        a = f["assignee"]
        parts.append("Assigned: " + ("Me" if a == "me" else "Unassigned" if a == "unassigned" else f"User #{a}"))
    return "; ".join(parts) if parts else "None (all visible samples)"


def samples_mod_status_names(csv_statuses):
    conn = get_conn()
    out = []
    for k in str(csv_statuses or "").split(","):
        if not k:
            continue
        r = conn.execute("SELECT name FROM statuses WHERE key=?", (k,)).fetchone()
        out.append(r["name"] if r else k)
    return out


@reports_bp.route("/api/export/pdf", methods=["POST"])
@auth_required
def export_pdf():
    if not has_perm("report.export"):
        return err("You do not have permission to export reports", 403)
    _rl()
    data = body()
    conn = get_conn()
    cfg = None
    if data.get("config"):
        cfg = _clean_config(data["config"])
    elif data.get("template_id"):
        t = conn.execute("SELECT * FROM report_templates WHERE id=?", (int(data["template_id"]),)).fetchone()
        if not t:
            return err("Template not found", 404)
        cfg = _clean_config(json.loads(t["config"]))
    else:
        t = conn.execute("SELECT * FROM report_templates ORDER BY builtin DESC, id LIMIT 1").fetchone()
        cfg = _clean_config(json.loads(t["config"])) if t else _clean_config({})

    scope = data.get("scope") or "viewed"
    if scope == "selected":
        ids = [int(x) for x in (data.get("ids") or [])]
        if not ids:
            return err("No samples selected for export")
        rows = []
        for sid in ids:
            r = samples_mod.get_sample_for_export(sid)
            if r:
                rows.append(r)
        scope_desc = f"Selected samples ({len(rows)})"
        filters_desc = ""
    else:
        filters = data.get("filters") or {}
        rows = samples_mod.query_for_export(filters)
        scope_desc = f"Viewed samples ({len(rows)})"
        filters_desc = _describe_filters(filters)

    detail = {}
    if cfg.get("show_detail", True):
        for r in rows:
            sid = r["id"]
            files = {"coa": [], "chart": []}
            for fr in conn.execute(
                "SELECT * FROM sample_files WHERE sample_id=? AND active=1 AND deleted=0 ORDER BY id DESC", (sid,)
            ):
                files[fr["kind"]].append(dict(fr))
            comments = [dict(c) for c in conn.execute(
                "SELECT * FROM sample_comments WHERE sample_id=? ORDER BY id ASC", (sid,))]
            history = [dict(h) for h in conn.execute(
                "SELECT * FROM audit_log WHERE entity_type='sample' AND entity_id=? ORDER BY id DESC LIMIT 60", (sid,))]
            detail[sid] = {"files": files, "comments": comments, "history": history}

    page = PAPERS.get(cfg.get("paper"), A4)
    if cfg.get("orientation") == "landscape":
        page = landscape(page)
    else:
        page = portrait(page)
    margin = 14 * mm
    doc = SimpleDocTemplate(
        io.BytesIO(), pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=24, bottomMargin=32,
        title=cfg.get("title") or "Report", author=g.user["username"],
    )
    counts = {}
    for r in rows:
        n = r.get("status_name") or r["status_key"]
        counts[n] = counts.get(n, 0) + 1
    meta = {
        "generated": now_str(),
        "user": g.user["username"],
        "scope_desc": scope_desc,
        "filters_desc": filters_desc,
        "count": len(rows),
        "frame_width": doc.width,
        "status_counts": sorted(counts.items(), key=lambda x: -x[1]),
        "all_default_columns": not cfg.get("columns"),
    }
    story = _build_story(conn, cfg, rows, meta, detail)
    footer = (cfg.get("footer") or "Finished Product Samples Work Flow").strip()
    if protect.COPYRIGHT not in footer:
        footer = f"{protect.COPYRIGHT}  |  {footer}"
    header_left = cfg.get("header_left") or ""
    header_right = cfg.get("header_right") or ""
    doc.build(story, canvasmaker=lambda *a, **kw: NumberedCanvas(
        *a, footer_text=footer, header_left=header_left, header_right=header_right, **kw))
    pdf_bytes = doc.filename.getvalue()
    return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=False,
                     download_name=f"Sample_Flow_Report_{now_str().replace(':', '').replace(' ', '_')}.pdf")
