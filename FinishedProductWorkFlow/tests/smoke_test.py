"""End-to-end API smoke test. Run against a dev server started with --server-only."""
import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

BASE = os.environ.get("FPWF_URL", "http://127.0.0.1:8765")
FAILS = []
PASSES = 0


def check(cond, label, extra=""):
    global PASSES
    if cond:
        PASSES += 1
        print("  PASS", label)
    else:
        FAILS.append(label + (" :: " + str(extra)[:400] if extra != "" else ""))
        print("  FAIL", label, (":: " + str(extra)[:400]) if extra != "" else "")


def req(method, path, token=None, payload=None, raw=None, ctype=None, expect=None):
    url = BASE + path
    headers = {}
    data = None
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
        headers["Content-Type"] = ctype or "application/octet-stream"
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            body = resp.read()
            code = resp.status
            hdrs = dict(resp.headers)
    except urllib.error.HTTPError as e:
        body = e.read()
        code = e.code
        hdrs = dict(e.headers)
    parsed = None
    ctype_out = hdrs.get("Content-Type", "")
    if "application/json" in ctype_out:
        try:
            parsed = json.loads(body.decode("utf-8"))
        except Exception:
            parsed = None
    if expect is not None and code != expect:
        check(False, f"{method} {path} expected {expect} got {code}", parsed if parsed is not None else body[:300])
    return code, parsed, body, hdrs


def multipart(fields, files):
    """fields: dict str->str; files: list of (fieldname, filename, bytes, content_type)"""
    boundary = "----fpwf" + uuid.uuid4().hex
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(("--" + boundary + "\r\n").encode())
        out.write(f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode())
        out.write(str(v).encode("utf-8") + b"\r\n")
    for fname, filename, content, ct in files:
        out.write(("--" + boundary + "\r\n").encode())
        out.write(f'Content-Disposition: form-data; name="{fname}"; filename="{filename}"\r\n'.encode())
        out.write(f"Content-Type: {ct}\r\n\r\n".encode())
        out.write(content + b"\r\n")
    out.write(("--" + boundary + "--\r\n").encode())
    return out.getvalue(), "multipart/form-data; boundary=" + boundary


def login(username, password):
    code, r, _, _ = req("POST", "/api/login", payload={"username": username, "password": password})
    if code != 200 or not r or "token" not in r:
        raise SystemExit(f"login failed for {username}: {code} {r}")
    return r["token"], r["user"]


def make_xlsx_bytes(text="COA"):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Results"
    ws.append(["Batch", "Parameter", "Result"])
    ws.append([text, "Assay", "99.5%"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def make_pdf_bytes(text="CHART"):
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.showPage()
    c.save()
    return buf.getvalue()


def pdf_stream_text(pdf_bytes):
    """Return decoded (ASCII85 + Flate) PDF content streams concatenated, for text checks."""
    import base64
    import re
    import zlib
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, re.S):
        raw = m.group(1).rstrip(b"\r\n")
        data = None
        if raw.endswith(b"~>"):
            try:
                data = base64.a85decode(raw[:-2])
            except Exception:
                data = None
        if data is None:
            data = raw
        try:
            data = zlib.decompress(data)
        except Exception:
            pass
        out.append(data)
    return b"\n".join(out)


def main():
    print("== public + login ==")
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(code == 200 and cfg.get("copyright") == "\u00a9 Abdo", "public config copyright Abdo", cfg)
    code, r, _, _ = req("POST", "/api/login", payload={"username": "admin", "password": "wrong"})
    check(code in (400, 401), "bad password rejected", (code, r))
    tok, admin = login("admin", "admin123")
    check(admin["role_is_admin"] is True and len(admin["permissions"]) > 10, "admin login payload", admin.get("role_name"))

    print("== meta ==")
    code, meta, _, _ = req("GET", "/api/meta", tok, expect=200)
    check(len(meta["statuses"]) >= 7, "meta statuses", len(meta.get("statuses", [])))
    check(len(meta["stages"]) >= 4, "meta stages", meta.get("stages"))
    check(len(meta["types"]) >= 3 and any(len(t["subtypes"]) >= 2 for t in meta["types"]), "meta types with subtypes")
    check(len(meta["transitions"]) >= 10, "meta transitions", len(meta.get("transitions", [])))
    trans = meta["transitions"]
    statuses = meta["statuses"]

    def find_trans(from_key, to_key):
        for t in trans:
            if t["from_status"] == from_key and t["to_status"] == to_key:
                return t
        return None

    def status_by_name(sub):
        for s in statuses:
            if sub.lower() in s["name"].lower():
                return s
        return None

    st_registered = next(s for s in statuses if s["is_initial"])
    st_received = status_by_name("received")
    st_pending = status_by_name("pending")
    st_ongoing = status_by_name("ongoing")
    st_completed = status_by_name("completed")
    st_reviewed = status_by_name("reviewed")
    st_approved = status_by_name("approved")
    st_oos = status_by_name("oos")
    st_awaiting = status_by_name("awaiting")
    print("  statuses:", [s["key"] for s in statuses])

    print("== admin: users & roles ==")
    code, r, _, _ = req("GET", "/api/admin/roles", tok, expect=200)
    roles = {x["name"]: x for x in r["roles"]}
    check("Receiving Analyst" in roles and "Finished Product Supervisor" in roles and "Analyst" in roles and "Section Head" in roles, "builtin roles exist", list(roles))
    role_recv = roles["Receiving Analyst"]["id"]
    role_sup = roles["Finished Product Supervisor"]["id"]
    role_ana = roles["Analyst"]["id"]
    role_head = roles["Section Head"]["id"]

    def mkuser(username, full, role_id, password="pass1234"):
        c, rr, _, _ = req("POST", "/api/admin/users", tok, payload={"username": username, "full_name": full, "password": password, "role_id": role_id, "avatar_color": "#0d9488"}, expect=200)
        return rr["id"]

    u_recv = mkuser("recv1", "Rania Receiving", role_recv)
    u_sup = mkuser("sup1", "Sami Supervisor", role_sup)
    u_ana = mkuser("ana1", "Ali Analyst", role_ana)
    u_head = mkuser("head1", "Hana Head", role_head)
    # duplicate username rejected
    c, rr, _, _ = req("POST", "/api/admin/users", tok, payload={"username": "recv1", "full_name": "dup", "password": "pass1234", "role_id": role_recv})
    check(c == 400, "duplicate username rejected", (c, rr))
    c, rr, _, _ = req("POST", "/api/admin/users", tok, payload={"username": "x", "full_name": "short", "password": "pass1234", "role_id": role_recv})
    check(c == 400, "invalid username rejected", (c, rr))
    t_recv, p_recv = login("recv1", "pass1234")
    t_sup, p_sup = login("sup1", "pass1234")
    t_ana, p_ana = login("ana1", "pass1234")
    t_head, p_head = login("head1", "pass1234")
    check(len(p_recv["permissions"]) > 0 and not p_recv["role_is_admin"], "recv perms loaded", len(p_recv["permissions"]))
    check("samples.create" in p_recv["permissions"], "recv can create", p_recv["permissions"])
    check("admin.users" not in p_recv["permissions"], "recv cannot admin users")
    c, rr, _, _ = req("GET", "/api/admin/users", t_recv)
    check(c == 403, "recv forbidden admin users", (c, rr))

    stg0 = meta["stages"][0]["name"]
    stg1 = meta["stages"][1]["name"]
    print("== register samples: single + range ==")
    today = time.strftime("%Y-%m-%d")
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Paracetamol 500mg", "stage": stg0, "sample_type": meta["types"][0]["name"], "subtype": "", "date": today, "time": "09:30",
        "comment": "first batch", "batches": ["PN-0001"]}, expect=200)
    check(len(r["created"]) == 1 and not r["skipped"], "register single", r)
    sid1 = r["created"][0]["id"]
    # range expand on client-side: pass serials PN-0002..PN-0004
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Paracetamol 500mg", "stage": stg0, "sample_type": meta["types"][0]["name"], "subtype": "", "date": today, "time": "09:35",
        "comment": "range", "batches": ["PN-0002", "PN-0003", "PN-0004"]}, expect=200)
    check(len(r["created"]) == 3 and not r["skipped"], "register range of 3", r)
    ids_range = [x["id"] for x in r["created"]]
    # duplicate same stage/type skipped
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Paracetamol 500mg", "stage": stg0, "sample_type": meta["types"][0]["name"], "subtype": "", "date": today, "time": "09:36",
        "comment": "", "batches": ["PN-0001", "PN-0005"]}, expect=200)
    check(len(r["created"]) == 1 and len(r["skipped"]) == 1 and r["created"][0]["batch_no"] == "PN-0005", "duplicate skipped, new accepted", r)
    sid5 = r["created"][0]["id"]
    # same batch different type allowed
    hold_type = next((t for t in meta["types"] if "hold" in t["name"].lower()), None)
    if hold_type is None:
        code, r, _, _ = req("POST", "/api/admin/sample-types", tok, payload={"name": "Hold Time Study"}, expect=200)
        tid_hold = r["id"]
        req("POST", "/api/admin/subtypes", tok, payload={"type_id": tid_hold, "name": "Initial Sample"}, expect=200)
        req("POST", "/api/admin/subtypes", tok, payload={"type_id": tid_hold, "name": "Final Sample"}, expect=200)
        meta = req("GET", "/api/meta", tok)[1]
        hold_type = next(t for t in meta["types"] if t["id"] == tid_hold)
    sub0 = hold_type["subtypes"][0]["name"]
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Paracetamol 500mg", "stage": stg0, "sample_type": hold_type["name"], "subtype": sub0, "date": today, "time": "10:00",
        "comment": "hold", "batches": ["PN-0001"]}, expect=200)
    check(len(r["created"]) == 1, "same batch different type allowed", r)
    sid_hold = r["created"][0]["id"]
    # invalid type without subtype should fail
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Paracetamol 500mg", "stage": stg0, "sample_type": hold_type["name"], "subtype": "", "date": today, "time": "10:01",
        "comment": "", "batches": ["PN-0100"]})
    check(code == 400, "subtype required for hold type", (code, r))

    print("== filters & list ==")
    code, r, _, _ = req("GET", "/api/samples?q=Paracetamol", t_recv, expect=200)
    check(r["total"] >= 6, "list total", r.get("total"))
    check("status_counts" in r and isinstance(r["status_counts"], dict), "status_counts")
    row0 = r["rows"][0]
    for f in ("id", "product_name", "batch_no", "status_name", "status_color", "coa_count", "chart_count"):
        check(f in row0, "row field " + f)
    code, r, _, _ = req("GET", "/api/samples?q=PN-0003", t_recv, expect=200)
    check(r["total"] == 1 and r["rows"][0]["batch_no"] == "PN-0003", "search by batch", r.get("total"))
    code, r, _, _ = req("GET", "/api/samples?date_from=" + today + "&date_to=" + today, t_recv, expect=200)
    check(r["total"] >= 6, "date filter", r.get("total"))
    code, r, _, _ = req("GET", "/api/samples?date_from=2000-01-01&date_to=2000-01-02", t_recv, expect=200)
    check(r["total"] == 0, "date filter excludes", r.get("total"))
    code, r, _, _ = req("GET", "/api/samples?statuses=" + st_registered["key"], t_recv, expect=200)
    check(r["total"] >= 6, "status filter", r.get("total"))

    print("== detail + edit (recv) ==")
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_recv, expect=200)
    check(d["sample"]["batch_no"] == "PN-0001" and "comments" in d and "history" in d and "perms" in d, "detail shape", list(d.keys()))
    check(len(d["history"]) >= 1, "history has creation row", d["history"][:1])
    editable = d["perms"]["editable_fields"]
    check("product_name" in editable and "batch_no" in editable, "recv editable fields", editable)
    code, r, _, _ = req("PUT", f"/api/samples/{sid1}", t_recv, payload={"fields": {"product_name": "Paracetamol 500mg New", "received_time": "11:15"}}, expect=200)
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_recv, expect=200)
    check(d["sample"]["product_name"] == "Paracetamol 500mg New" and d["sample"]["received_time"] == "11:15", "recv edit applied", d["sample"]["product_name"])
    hist = d["history"]
    check(any(h["field"] == "Product Name" and h["old_value"] == "Paracetamol 500mg" and h["new_value"] == "Paracetamol 500mg New" for h in hist), "audit old/new recorded", [(h["field"], h["old_value"], h["new_value"]) for h in hist[:6]])
    # restore name
    req("PUT", f"/api/samples/{sid1}", t_recv, payload={"fields": {"product_name": "Paracetamol 500mg"}}, expect=200)
    # recv cannot transition
    tr_recv = find_trans(st_registered["key"], st_received["key"])
    check(tr_recv is not None, "Registered->Received transition exists")
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/transition", t_recv, payload={"transition_id": tr_recv["id"], "comment": ""})
    check(code == 403, "recv cannot receive sample", (code, r))

    print("== workflow flow on sid1 ==")
    def do_transition(tok_, sid, tr_id, comment=""):
        return req("POST", f"/api/samples/{sid}/transition", tok_, payload={"transition_id": tr_id, "comment": comment})

    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_sup, expect=200)
    sup_trans = d["transitions"]
    tr_receive = next((x for x in sup_trans if x["to_status"] == st_received["key"]), None)
    check(tr_receive is not None and tr_receive["ok"], "supervisor sees Receive transition", sup_trans)
    code, r, _, _ = do_transition(t_sup, sid1, tr_receive["id"])
    check(code == 200, "supervisor receive", (code, r))
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_sup, expect=200)
    check(d["sample"]["status_key"] == st_received["key"], "status now Received", d["sample"]["status_key"])

    def available_trans(tok_, sid):
        dd = req("GET", f"/api/samples/{sid}", tok_)[1]
        return dd

    d = available_trans(t_sup, sid1)
    tr_pending = next((x for x in d["transitions"] if x["to_status"] == st_pending["key"]), None)
    check(tr_pending is not None and tr_pending["ok"], "Pending transition available", d["transitions"])
    if tr_pending:
        code, r, _, _ = do_transition(t_sup, sid1, tr_pending["id"])
        check(code == 200, "supervisor move to Pending", (code, r))
    d = available_trans(t_sup, sid1)
    tr_assign = next((x for x in d["transitions"] if x["to_status"] == st_ongoing["key"]), None)
    check(tr_assign is not None, "Ongoing transition exists")
    if tr_assign:
        # requires assignee -> should fail without assignment
        code, r, _, _ = do_transition(t_sup, sid1, tr_assign["id"])
        check(code == 400 and "assign" in (r.get("error", "").lower() if isinstance(r, dict) else ""), "Ongoing blocked without analyst", (code, r))
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/assign", t_sup, payload={"user_id": u_ana}, expect=200)
    d = available_trans(t_sup, sid1)
    tr_assign = next((x for x in d["transitions"] if x["to_status"] == st_ongoing["key"]), None)
    code, r, _, _ = do_transition(t_sup, sid1, tr_assign["id"])
    check(code == 200, "move to Ongoing after assign", (code, r))
    # analyst sees it via assignee=me filter
    code, r, _, _ = req("GET", "/api/samples?assignee=me", t_ana, expect=200)
    check(any(x["id"] == sid1 for x in r["rows"]), "analyst sees assigned sample", r.get("total"))
    # analyst uploads COA (xlsx) and chart (pdf)
    xlsx = make_xlsx_bytes("PN-0001")
    pdfb = make_pdf_bytes("PN-0001 chart")
    body, ct = multipart({"kind": "coa"}, [("files", "coa_pn1.xlsx", xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")])
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/files", t_ana, raw=body, ctype=ct, expect=200)
    check(len(r["saved"]) == 1 and r["saved"][0]["kind"] == "coa", "upload COA xlsx", r)
    fid_coa = r["saved"][0]["id"]
    body, ct = multipart({"kind": "coa"}, [("files", "coa_pn1_v2.xlsx", make_xlsx_bytes("v2"), "application/octet-stream")])
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/files", t_ana, raw=body, ctype=ct, expect=200)
    check(len(r["saved"]) == 1, "upload second COA (multiple allowed)", r)
    fid_coa2 = r["saved"][0]["id"]
    body, ct = multipart({"kind": "chart"}, [("files", "chart_pn1.pdf", pdfb, "application/pdf")])
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/files", t_ana, raw=body, ctype=ct, expect=200)
    check(len(r["saved"]) == 1 and r["saved"][0]["kind"] == "chart", "upload chart pdf", r)
    fid_chart = r["saved"][0]["id"]
    # wrong ext rejected
    body, ct = multipart({"kind": "coa"}, [("files", "bad.pdf", b"xx", "application/pdf")])
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/files", t_ana, raw=body, ctype=ct)
    check(code == 200 and r.get("errors") or code == 400, "reject non-excel COA", (code, r))
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_ana, expect=200)
    check(len(d["files"]["coa"]) >= 2 and len(d["files"]["chart"]) >= 1, "detail lists files", {k: len(v) for k, v in d["files"].items()})
    check(d["sample"]["coa_count"] >= 2 and d["sample"]["chart_count"] >= 1, "counts updated", (d["sample"]["coa_count"], d["sample"]["chart_count"]))
    code, prev, _, _ = req("GET", f"/api/files/{fid_coa}/preview", t_ana, expect=200)
    check(prev and len(prev.get("sheets", [])) >= 1 and len(prev["sheets"][0]["rows"]) >= 2, "COA excel preview sheets", prev)
    code, _, raw_dl, hdr = req("GET", f"/api/files/{fid_chart}/download", t_ana, expect=200)
    check(raw_dl[:4] == b"%PDF", "chart download bytes", raw_dl[:8])
    code, _, raw_dl, _ = req("GET", f"/api/files/{fid_coa}/download", t_sup, expect=200)
    check(len(raw_dl) > 1000, "supervisor can download COA")
    # replace chart with new pdf and delete second coa
    body, ct = multipart({}, [("file", "chart_pn1_rev.pdf", make_pdf_bytes("rev"), "application/pdf")])
    code, r, _, _ = req("POST", f"/api/files/{fid_chart}/replace", t_ana, raw=body, ctype=ct, expect=200)
    check(code == 200, "replace chart", r)
    code, r, _, _ = req("DELETE", f"/api/files/{fid_coa2}", t_ana, expect=200)
    check(code == 200, "delete second COA", r)
    # recv can upload coa too (anyone can upload COA)
    body, ct = multipart({"kind": "coa"}, [("files", "coa_from_recv.xlsx", make_xlsx_bytes("recv"), "application/octet-stream")])
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/files", t_recv, raw=body, ctype=ct, expect=200)
    check(len(r.get("saved", [])) == 1, "receiving can upload COA", r)

    # analyst moves Ongoing -> Completed
    d = available_trans(t_ana, sid1)
    tr_complete = next((x for x in d["transitions"] if x["to_status"] == st_completed["key"]), None)
    check(tr_complete is not None, "Completed transition exists for analyst", [(x["label"], x["ok"], x["reason"]) for x in d["transitions"]])
    if tr_complete:
        code, r, _, _ = do_transition(t_ana, sid1, tr_complete["id"])
        check(code == 200, "analyst completes", (code, r))
    # supervisor review: Completed -> Reviewed records reviewer
    d = available_trans(t_sup, sid1)
    tr_review = next((x for x in d["transitions"] if x["to_status"] == st_reviewed["key"]), None) or next((x for x in d["transitions"] if x.get("records_reviewer")), None)
    check(tr_review is not None and tr_review["ok"], "Review transition available for supervisor", [(x["label"], x["ok"], x["reason"]) for x in d["transitions"]])
    if tr_review:
        code, r, _, _ = do_transition(t_sup, sid1, tr_review["id"], comment="checked")
        check(code == 200, "supervisor review", (code, r))
    d = available_trans(t_sup, sid1)
    check(d["sample"]["reviewed_by_name"] and d["sample"]["reviewed_at"], "reviewer recorded", (d["sample"].get("reviewed_by_name"), d["sample"].get("reviewed_at")))
    # section head approves
    d = available_trans(t_head, sid1)
    tr_appr = next((x for x in d["transitions"] if x["to_status"] == st_approved["key"]), None)
    check(tr_appr is not None and tr_appr["ok"], "Approve available for head", [(x["label"], x["ok"], x["reason"]) for x in d["transitions"]])
    if tr_appr:
        code, r, _, _ = do_transition(t_head, sid1, tr_appr["id"], comment="approved ok")
        check(code == 200, "head approves", (code, r))
    d = available_trans(t_head, sid1)
    check(d["sample"]["status_key"] == st_approved["key"] and d["sample"]["approved_by_name"] and d["sample"]["approved_at"], "approved + approver recorded", (d["sample"]["status_key"], d["sample"].get("approved_by_name")))
    # supervisor cannot approve (403)
    if tr_appr:
        code, r, _, _ = do_transition(t_sup, sid1, tr_appr["id"])
        check(code in (400, 403), "supervisor cannot approve", (code, r))

    print("== OOS / Awaiting (comment required) ==")
    code, r, _, _ = req("POST", "/api/samples/bulk/edit", t_sup, payload={"ids": [sid5], "fields": {"comment": "bulk note"}}, expect=200)
    check(len(r.get("updated", [])) == 1, "bulk edit comment", r)
    d = available_trans(t_sup, sid5)
    tr_oos = next((x for x in d["transitions"] if x["to_status"] == st_oos["key"]), None)
    check(tr_oos is not None, "OOS transition from any status", [(x["label"], x["to_status"]) for x in d["transitions"]])
    if tr_oos:
        code, r, _, _ = do_transition(t_sup, sid5, tr_oos["id"], comment="")
        check(code == 400, "OOS requires comment", (code, r))
        code, r, _, _ = do_transition(t_sup, sid5, tr_oos["id"], comment="Out of spec assay")
        check(code == 200, "OOS with comment", (code, r))
    code, d, _, _ = req("GET", f"/api/samples/{sid5}", t_sup, expect=200)
    check(d["sample"]["status_key"] == st_oos["key"], "sid5 OOS", d["sample"]["status_key"])
    tr_aw = next((x for x in d["transitions"] if x["to_status"] == st_awaiting["key"]), None)
    if tr_aw:
        code, r, _, _ = do_transition(t_sup, sid5, tr_aw["id"], comment="waiting docs")
        check(code == 200, "Awaiting with comment", (code, r))

    print("== bulk ops ==")
    bulk_ids = ids_range + [sid_hold]
    code, r, _, _ = req("POST", "/api/samples/allowed-transitions", t_sup, payload={"ids": bulk_ids}, expect=200)
    check(len(r["transitions"]) >= 1, "allowed transitions for bulk", r.get("transitions"))
    tr_bulk_recv = next((x for x in r["transitions"] if x["to_status"] == st_received["key"]), None)
    check(tr_bulk_recv is not None, "bulk receive transition available")
    if tr_bulk_recv:
        code, r, _, _ = req("POST", "/api/samples/bulk/status", t_sup, payload={"ids": bulk_ids, "transition_id": tr_bulk_recv["id"], "comment": "bulk receive"}, expect=200)
        check(len(r.get("updated", [])) == len(bulk_ids), "bulk status receive", r)
    code, r, _, _ = req("POST", "/api/samples/bulk/assign", t_sup, payload={"ids": bulk_ids, "user_id": u_ana}, expect=200)
    check(len(r.get("updated", [])) == len(bulk_ids), "bulk assign", r)
    code, r, _, _ = req("POST", "/api/samples/bulk/comment", t_sup, payload={"ids": bulk_ids, "text": "bulk comment line"}, expect=200)
    check(len(r.get("updated", [])) == len(bulk_ids), "bulk comment", r)
    code, r, _, _ = req("POST", "/api/samples/bulk/edit", t_sup, payload={"ids": bulk_ids, "fields": {"comment": "bulk edited comment", "stage": stg1}}, expect=200)
    check(len(r.get("updated", [])) == len(bulk_ids) and not r.get("errors"), "bulk edit fields", r)
    code, d, _, _ = req("GET", f"/api/samples/{ids_range[0]}", t_sup, expect=200)
    check(d["sample"]["comment"] == "bulk edited comment" and len(d["comments"]) >= 1, "bulk values visible in detail", (d["sample"]["comment"], len(d["comments"])))
    code, r, _, _ = req("GET", f"/api/samples?q=PN-0003", t_sup, expect=200)
    check(r["rows"][0]["assignee_name"] == "Ali Analyst" and r["rows"][0]["status_key"] == st_received["key"], "bulk assign/status applied", (r["rows"][0].get("assignee_name"), r["rows"][0].get("status_key")))

    print("== single comment + perms ==")
    code, r, _, _ = req("POST", f"/api/samples/{sid1}/comment", t_sup, payload={"text": "supervisor comment"}, expect=200)
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", t_sup, expect=200)
    check(any(c["text"] == "supervisor comment" and c["username"] == "sup1" for c in d["comments"]), "single comment added")
    # receiving edit perms individually controlled: deny recv1 product_name edit
    code, r, _, _ = req("PUT", f"/api/admin/users/{u_recv}", tok, payload={"extra_permissions": [], "denied_permissions": ["samples.edit.product_name"]}, expect=200)
    code, r, _, _ = req("PUT", f"/api/samples/{sid5}", t_recv, payload={"fields": {"product_name": "SHOULD FAIL"}})
    check(code == 403, "denied field edit blocked", (code, r))
    code, r, _, _ = req("PUT", f"/api/samples/{sid5}", t_recv, payload={"fields": {"received_time": "09:59"}}, expect=200)
    check(code == 200, "other field edit still allowed", r)
    # role extra permission: give recv status.to.received (cross-role)
    code, r, _, _ = req("PUT", f"/api/admin/users/{u_recv}", tok, payload={"extra_permissions": ["status.receive"], "denied_permissions": []}, expect=200)
    t_recv, p_recv = login("recv1", "pass1234")
    check("status.receive" in p_recv["permissions"], "extra permission effective", [x for x in p_recv["permissions"] if x.startswith("status")])
    # recv now can receive a freshly registered sample
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={
        "product_name": "Override Test Product", "stage": stg0, "sample_type": meta["types"][0]["name"], "subtype": "", "date": today, "time": "11:45",
        "comment": "", "batches": ["OVR-0001"]}, expect=200)
    sid_ovr = r["created"][0]["id"]
    d = req("GET", f"/api/samples/{sid_ovr}", t_recv)[1]
    tr_r2 = next((x for x in d["transitions"] if x["to_status"] == st_received["key"] and x["ok"]), None)
    check(tr_r2 is not None, "recv sees Receive transition after override", [(x["label"], x["ok"], x["reason"]) for x in d["transitions"]])
    if tr_r2:
        code, r, _, _ = do_transition(t_recv, sid_ovr, tr_r2["id"])
        check(code == 200, "recv receives with granted override", (code, r))
    req("PUT", f"/api/admin/users/{u_recv}", tok, payload={"extra_permissions": [], "denied_permissions": []}, expect=200)
    t_recv, _ = login("recv1", "pass1234")

    print("== custom roles and role CRUD ==")
    code, r, _, _ = req("POST", "/api/admin/roles", tok, payload={"name": "QA Reviewer", "description": "Custom role", "permissions": ["samples.view.all", "audit.view"]}, expect=200)
    rid_custom = r["id"]
    code, r, _, _ = req("GET", "/api/admin/roles", tok, expect=200)
    cr = next(x for x in r["roles"] if x["id"] == rid_custom)
    check(cr["name"] == "QA Reviewer" and sorted(cr["permissions"]) == ["audit.view", "samples.view.all"] and cr["user_count"] == 0, "custom role created", cr)
    code, r, _, _ = req("PUT", f"/api/admin/roles/{rid_custom}", tok, payload={"name": "QA Reviewer 2", "permissions": ["samples.view"]}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/roles/{rid_custom}", tok, expect=200)
    check(code == 200, "custom role deleted")
    # builtin cannot be deleted
    code, r, _, _ = req("DELETE", f"/api/admin/roles/{role_recv}", tok)
    check(code == 400, "builtin role delete rejected", (code, r))

    print("== statuses & transitions admin ==")
    code, r, _, _ = req("POST", "/api/admin/statuses", tok, payload={"name": "Archived", "color": "#334155", "is_initial": False}, expect=200)
    key_arch = r["key"]
    check(r["permission"].startswith("status.to."), "new status permission", r)
    # grant to admin role? admin bypasses; create transition from '*' to Archived
    code, r, _, _ = req("POST", "/api/admin/transitions", tok, payload={"from_status": "*", "to_status": key_arch, "label": "Archive", "permission": "status.to." + key_arch, "requires_comment": True, "requires_assignee": False, "requires_coa": False, "records_reviewer": False, "records_approver": False, "sort": 90, "active": True}, expect=200)
    tid_arch = r["id"]
    code, d, _, _ = req("GET", f"/api/samples/{sid_hold}", tok, expect=200)
    tr_arch = next((x for x in d["transitions"] if x["to_status"] == key_arch), None)
    check(tr_arch is not None, "new status action appears", [(x["label"]) for x in d["transitions"]])
    code, r, _, _ = do_transition(tok, sid_hold, tid_arch, comment="")
    check(code == 400, "new action requires comment", (code, r))
    code, r, _, _ = do_transition(tok, sid_hold, tid_arch, comment="archiving")
    check(code == 200, "admin uses new action", (code, r))
    # cannot delete status in use
    code, r, _, _ = req("DELETE", f"/api/admin/statuses/{key_arch}", tok)
    check(code == 400, "delete status in use rejected", (code, r))
    # back out: transition Archived -> Received is not defined; add one then delete status after freeing
    code, r, _, _ = req("POST", "/api/admin/transitions", tok, payload={"from_status": key_arch, "to_status": st_received["key"], "label": "Unarchive", "permission": "status.receive", "sort": 91, "active": True}, expect=200)
    tid_unarch = r["id"]
    code, r, _, _ = do_transition(tok, sid_hold, tid_unarch)
    check(code == 200, "unarchive", (code, r))
    code, r, _, _ = req("PUT", f"/api/admin/transitions/{tid_unarch}", tok, payload={"active": False, "label": "Unarchive (off)"}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/transitions/{tid_unarch}", tok, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/statuses/{key_arch}", tok, expect=200)
    check(code == 200, "delete unused status after removing actions")

    print("== stages / types / subtypes / custom columns ==")
    code, r, _, _ = req("POST", "/api/admin/stages", tok, payload={"name": "Stability Study"}, expect=200)
    stg = r["id"]
    code, r, _, _ = req("PUT", f"/api/admin/stages/{stg}", tok, payload={"name": "Stability Study 2", "active": True}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/stages/{stg}", tok, expect=200)
    code, r, _, _ = req("POST", "/api/admin/sample-types", tok, payload={"name": "Stability Sample"}, expect=200)
    typ = r["id"]
    code, r, _, _ = req("POST", "/api/admin/subtypes", tok, payload={"type_id": typ, "name": "Month 3"}, expect=200)
    sbt = r["id"]
    code, r, _, _ = req("PUT", f"/api/admin/subtypes/{sbt}", tok, payload={"name": "Month 3 (25C)", "active": True}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/sample-types/{typ}", tok, expect=200)
    code, r, _, _ = req("POST", "/api/admin/custom-columns", tok, payload={"label": "Sampling Point", "field_type": "select", "options": ["Line 1", "Line 2"], "show_in_table": True}, expect=200)
    ccol = r["id"]
    ckey = r["key"]
    code, meta, _, _ = req("GET", "/api/meta", tok, expect=200)
    check(any(c["key"] == ckey and c["options"] == ["Line 1", "Line 2"] for c in meta["custom_columns"]), "custom col in meta", meta.get("custom_columns"))
    code, r, _, _ = req("PUT", f"/api/samples/{sid1}", tok, payload={"fields": {"custom": {ckey: "Line 2"}}}, expect=200)
    check(code == 200, "set custom value", r)
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", tok, expect=200)
    check(d["sample"]["custom"].get(ckey) == "Line 2", "custom value stored", d["sample"]["custom"])
    code, r, _, _ = req("PUT", f"/api/admin/custom-columns/{ccol}", tok, payload={"label": "Sampling Point X", "field_type": "select", "options": ["Line 1", "Line 2", "Line 3"], "show_in_table": False}, expect=200)
    check(code == 200, "custom col updated")
    # in-use stage delete -> disabled message or error
    stg_used = next(s for s in meta["stages"] if s["name"] == stg0)
    code, r, _, _ = req("DELETE", f"/api/admin/stages/{stg_used['id']}", tok)
    check(code == 200 and r.get("disabled") is True, "in-use stage delete disables instead", (code, r))
    code, r, _, _ = req("PUT", f"/api/admin/stages/{stg_used['id']}", tok, payload={"name": stg_used["name"], "active": True}, expect=200)

    print("== chat + poll ==")
    code, r, _, _ = req("GET", "/api/chat/conversations", t_recv, expect=200)
    check(any(c["peer"] == "general" for c in r["conversations"]), "general conversation exists", r)
    code, r, _, _ = req("GET", "/api/chat/messages?peer=general", t_recv, expect=200)
    code, r, _, _ = req("POST", "/api/chat/send", t_recv, payload={"peer": "general", "body": "Hello general from recv"}, expect=200)
    check(code == 200, "send general message", r)
    code, poll_sup, _, _ = req("GET", "/api/poll?after_chat_id=-1", t_sup, expect=200)
    check(poll_sup["unread_total"] >= 1 and poll_sup["unread_by_conv"].get("general") == 1, "supervisor poll shows unread general", poll_sup)
    code, poll_sup_in, _, _ = req("GET", "/api/poll?after_chat_id=0", t_sup, expect=200)
    check(any(m["body"] == "Hello general from recv" for m in poll_sup_in["incoming"]), "supervisor poll receives incoming general message", poll_sup_in.get("incoming"))
    code, r, _, _ = req("GET", "/api/chat/messages?peer=general&after_id=0", t_sup, expect=200)
    check(any(m["body"] == "Hello general from recv" for m in r["messages"]), "supervisor reads general messages")
    code, poll_sup2, _, _ = req("GET", f"/api/poll?after_chat_id={poll_sup['chat_max_id']}", t_sup, expect=200)
    check(poll_sup2["unread_total"] == 0, "unread cleared after read", poll_sup2["unread_total"])
    # private chat recv -> sup
    code, r, _, _ = req("POST", "/api/chat/send", t_recv, payload={"peer": f"u:{u_sup}", "body": "Private hi supervisor"}, expect=200)
    code, r2, _, _ = req("GET", "/api/chat/conversations", t_sup, expect=200)
    conv = next((c for c in r2["conversations"] if c["peer"] == f"u:{u_recv}"), None)
    check(conv is not None and conv["unread"] == 1 and conv["last_message"]["body"] == "Private hi supervisor", "private conversation unread", conv)
    code, r3, _, _ = req("GET", f"/api/chat/messages?peer=u:{u_recv}&after_id=0", t_sup, expect=200)
    check(len(r3["messages"]) == 1, "private messages fetched")
    code, r4, _, _ = req("GET", "/api/chat/conversations", t_ana, expect=200)
    check(not any(c["peer"] == f"u:{u_recv}" for c in r4["conversations"] if c.get("last_message")), "other user does not see private chat")
    code, r5, _, _ = req("POST", "/api/chat/send", t_recv, payload={"peer": "general", "body": "to delete"}, expect=200)
    code, msgs, _, _ = req("GET", "/api/chat/messages?peer=general", t_recv, expect=200)
    mid = msgs["messages"][-1]["id"]
    code, r, _, _ = req("DELETE", f"/api/chat/messages/{mid}", t_recv, expect=200)
    check(code == 200, "delete own message")
    code, r, _, _ = req("GET", f"/api/chat/messages?peer=general", t_recv, expect=200)
    check(not any(m["id"] == mid for m in r["messages"]), "deleted message gone")

    print("== report templates + PDF export ==")
    code, r, _, _ = req("GET", "/api/report-templates", t_sup, expect=200)
    check(len(r["templates"]) >= 1 and len(r["columns"]) >= 15, "templates + columns", (len(r.get("templates", [])), len(r.get("columns", []))))
    tpl = r["templates"][0]
    code, r, _, _ = req("POST", "/api/report-templates", t_sup, payload={"name": "My Custom Report", "config": {"title": "Custom Title", "orientation": "landscape", "columns": ["batch_no", "product_name", "status_name"], "show_detail": True, "detail_comments": True, "detail_files": True, "detail_history": True}}, expect=200)
    tid_tpl = r["id"]
    code, r, _, _ = req("PUT", f"/api/report-templates/{tid_tpl}", t_sup, payload={"name": "My Custom Report 2", "config": {"title": "Custom Title 2", "columns": ["batch_no"], "show_summary": True}}, expect=200)
    check(code == 200, "template updated", r)
    # export viewed
    code, _, pdf1, hdrs = req("POST", "/api/export/pdf", t_sup, payload={"template_id": tid_tpl, "scope": "viewed", "filters": {"q": "Paracetamol"}}, expect=200)
    check(pdf1[:4] == b"%PDF" and len(pdf1) > 1500, "export viewed PDF", (len(pdf1), hdrs.get("Content-Type")))
    check(b"Abdo" in pdf_stream_text(pdf1), "exported PDF footer carries the copyright Abdo")
    code, _, pdf3, _ = req("POST", "/api/export/pdf", t_sup, payload={"config": {"title": "Footer test", "columns": ["batch_no"], "footer": "Custom Footer"}, "scope": "viewed", "filters": {"q": "Paracetamol"}}, expect=200)
    st3 = pdf_stream_text(pdf3)
    check(pdf3[:4] == b"%PDF" and b"Custom Footer" in st3 and b"Abdo" in st3, "custom report footer keeps the permanent copyright Abdo", (len(pdf3), b"Custom Footer" in st3, b"Abdo" in st3))
    code, _, pdf2, hdrs = req("POST", "/api/export/pdf", t_head, payload={"template_id": tid_tpl, "scope": "selected", "ids": [sid1, sid5]}, expect=200)
    check(pdf2[:4] == b"%PDF", "export selected PDF", len(pdf2))
    check("inline" in hdrs.get("Content-Disposition", "") or "pdf" in hdrs.get("Content-Disposition", "").lower(), "pdf disposition header", hdrs.get("Content-Disposition"))
    code, r, _, _ = req("POST", "/api/export/pdf", t_sup, payload={"config": {"title": "Inline cfg", "columns": ["batch_no", "custom:" + ckey]}, "scope": "selected", "ids": [sid1]}, expect=200)
    check(r[:4] == b"%PDF" if isinstance(r, bytes) else True, "export with inline config + custom col")
    code, r, _, _ = req("DELETE", f"/api/report-templates/{tid_tpl}", t_sup, expect=200)
    code, r, _, _ = req("DELETE", f"/api/report-templates/{tpl['id']}", t_sup)
    check(code == 400, "builtin template protected", (code, r))

    print("== audit ==")
    code, r, _, _ = req("GET", "/api/audit?page=1", t_sup, expect=200)
    check(r["total"] > 20 and len(r["rows"]) > 0, "audit rows", (r.get("total"), len(r.get("rows", []))))
    check(any(row["action"] == "transition" or row["action"] == "status" for row in r["rows"]), "audit has transitions", sorted(set(x["action"] for x in r["rows"])))
    code, r, _, _ = req("GET", "/api/audit?q=PN-0001", t_sup, expect=200)
    check(r["total"] >= 1, "audit search", r.get("total"))
    code, r, _, _ = req("GET", "/api/audit?username=sup1&action=transition", t_sup, expect=200)
    check(all(x["username"] == "sup1" for x in r["rows"]), "audit filter username/action", r.get("total"))
    code, r, _, _ = req("GET", "/api/audit", t_ana)
    check(code in (200, 403), "audit access for analyst", (code, r.get("error") if isinstance(r, dict) else ""))

    print("== recycle bin ==")
    code, r, _, _ = req("DELETE", f"/api/samples/{ids_range[2]}", t_sup)
    check(code in (200, 403), "delete sample single (perm)", (code, r))
    if code != 200:
        code, r, _, _ = req("POST", "/api/samples/bulk/delete", tok, payload={"ids": [ids_range[2]]}, expect=200)
        deleter = tok
    else:
        deleter = t_sup
    code, r, _, _ = req("GET", "/api/samples?deleted=1", tok, expect=200)
    check(any(x["id"] == ids_range[2] for x in r["rows"]), "deleted sample in recycle list", r.get("total"))
    code, d, _, _ = req("GET", f"/api/samples/{ids_range[2]}", tok, expect=200)
    check(d["perms"]["can_restore"] and d["perms"]["can_purge"], "restore/purge perms in detail", d["perms"])
    code, r, _, _ = req("POST", f"/api/samples/{ids_range[2]}/restore", tok, expect=200)
    code, r, _, _ = req("GET", "/api/samples?q=PN-0004", tok, expect=200)
    check(any(x["id"] == ids_range[2] for x in r["rows"]), "restored sample back in list", r.get("total"))
    # bulk delete + bulk restore
    code, r, _, _ = req("POST", "/api/samples/bulk/delete", tok, payload={"ids": ids_range[:2]}, expect=200)
    code, r, _, _ = req("POST", "/api/samples/bulk/restore", tok, payload={"ids": ids_range[:2]}, expect=200)
    check(len(r.get("updated", [])) == 2, "bulk restore", r)
    # purge one sample
    code, r, _, _ = req("POST", "/api/samples/bulk/delete", tok, payload={"ids": [sid5]}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/samples/{sid5}/purge", tok, expect=200)
    check(code == 200, "purge sample", r)
    code, r, _, _ = req("GET", f"/api/samples/{sid5}", tok)
    check(code == 404, "purged sample gone", (code, r))
    code, r, _, _ = req("GET", "/api/audit?q=PN-0005", tok, expect=200)
    check(any(row["action"] == "purge" and row["entity_type"] == "recycle" for row in r["rows"]), "purge leaves recycle audit row", sorted(set(x["action"] for x in r["rows"])))

    print("== appearance ==")
    from PIL import Image
    ib = io.BytesIO()
    Image.new("RGB", (128, 128), (20, 120, 220)).save(ib, "PNG")
    png = ib.getvalue()
    body, ct = multipart({"app_name": "FP Samples Flow (Test)"}, [("logo", "logo.png", png, "image/png"), ("background", "bg.png", png, "image/png")])
    code, r, _, _ = req("POST", "/api/admin/appearance", tok, raw=body, ctype=ct, expect=200)
    check(code == 200, "appearance upload", r)
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg["app_name"] == "FP Samples Flow (Test)" and cfg["has_custom_logo"] and cfg["background_url"], "branding updated in public config", cfg)
    code, _, raw_logo, hdr = req("GET", "/api/branding/logo", expect=200)
    check(raw_logo[:4] == b"\x89PNG", "custom logo served", hdr.get("Content-Type"))
    code, _, raw_bg, hdr = req("GET", "/api/branding/background", expect=200)
    check(raw_bg[:4] == b"\x89PNG", "background served", hdr.get("Content-Type"))
    body, ct = multipart({"remove_logo": "1", "remove_background": "1", "app_name": "Finished Product Samples Work Flow"}, [])
    code, r, _, _ = req("POST", "/api/admin/appearance", tok, raw=body, ctype=ct, expect=200)
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(not cfg["has_custom_logo"] and not cfg["background_url"], "branding reset", cfg)

    print("== avatars ==")
    body, ct = multipart({}, [("photo", "me.png", png, "image/png")])
    code, r, _, _ = req("POST", f"/api/admin/users/{u_ana}/avatar", tok, raw=body, ctype=ct, expect=200)
    check(code == 200, "upload avatar photo", r)
    code, r, _, _ = req("GET", "/api/admin/users", tok, expect=200)
    ana = next(x for x in r["users"] if x["id"] == u_ana)
    check(bool(ana["avatar_photo"]), "avatar_photo set", ana.get("avatar_photo"))
    code, _, raw_av, _ = req("GET", f"/api/media/avatar/{ana['avatar_photo']}", t_sup, expect=200)
    check(raw_av[:4] == b"\x89PNG", "avatar served")
    code, r, _, _ = req("DELETE", f"/api/admin/users/{u_ana}/avatar", tok, expect=200)
    check(code == 200, "remove avatar photo")

    print("== backup / restore ==")
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"interval_hours": 12, "keep": 5}, expect=200)
    code, r, _, _ = req("POST", "/api/admin/backup-now", tok, payload={}, expect=200)
    check(r.get("ok") and r["name"].startswith("fpwf_backup_") and r["size"] > 1000, "backup now", r)
    bname = r["name"]
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["interval_hours"] == 12 and data["keep"] == 5 and any(b["name"] == bname for b in data["backups"]), "data endpoint lists backup", data.get("backups"))
    # backup period units: hours / days / weeks / months / years
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "weeks", "period_value": 2, "keep": 5}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_unit"] == "weeks" and data["period_value"] == 2 and data["interval_hours"] == 336 and data["period_text"] == "Every 2 weeks", "backup period in weeks", {k: data.get(k) for k in ("period_unit", "period_value", "interval_hours", "period_text")})
    check(bool(data["next_backup_at"]), "next automatic backup time shown", data.get("next_backup_at"))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "months", "period_value": 1, "keep": 10}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_unit"] == "months" and data["period_value"] == 1 and data["period_text"] == "Every 1 month", "backup period in months", data.get("period_text"))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "days", "period_value": 7, "keep": 10}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_unit"] == "days" and data["period_text"] == "Every 7 days", "backup period in days", data.get("period_text"))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "years", "period_value": 1, "keep": 10}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_unit"] == "years" and data["period_value"] == 1 and data["period_text"] == "Every 1 year", "backup period in years", data.get("period_text"))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "fortnights", "period_value": 1, "keep": 10})
    check(code == 400, "invalid backup period unit rejected", (code, r))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "months", "period_value": 1.5, "keep": 10})
    check(code == 400, "fractional months/years rejected", (code, r))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "hours", "period_value": 0, "keep": 10}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_value"] == 0 and not data["next_backup_at"] and data["period_text"].startswith("Off"), "backup period 0 = off", data.get("period_text"))
    code, r, _, _ = req("PUT", "/api/admin/backup-settings", tok, payload={"period_unit": "hours", "period_value": 24, "keep": 10}, expect=200)
    code, data, _, _ = req("GET", "/api/admin/data", tok, expect=200)
    check(data["period_unit"] == "hours" and data["period_value"] == 24 and data["period_text"] == "Every 24 hours", "backup period back to hours", data.get("period_text"))
    check(data["data_dir"] and os.path.isdir(data["data_dir"]), "data dir exists", data.get("data_dir"))
    code, _, raw_zip, hdr = req("GET", f"/api/admin/backups/{bname}/download", tok, expect=200)
    check(raw_zip[:2] == b"PK", "backup download zip")
    # mutate data then restore backup
    code, r, _, _ = req("POST", "/api/samples/register", t_recv, payload={"product_name": "Temp Product After Backup", "stage": stg1, "sample_type": meta["types"][0]["name"], "subtype": "", "date": today, "time": "12:00", "comment": "", "batches": ["TMP-9999"]}, expect=200)
    sid_tmp = r["created"][0]["id"]
    code, r, _, _ = req("POST", f"/api/admin/backups/{bname}/restore", tok, payload={}, expect=200)
    check(code == 200, "restore backup", r)
    code, r, _, _ = req("GET", f"/api/samples/{sid_tmp}", tok)
    check(code == 404, "post-backup sample removed after restore", (code, r))
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", tok)
    check(code == 200 and d["sample"]["status_key"] == st_approved["key"], "restored data intact", code)
    # import archive upload
    body, ct = multipart({}, [("file", "imported_backup.zip", raw_zip, "application/zip")])
    code, r, _, _ = req("POST", "/api/admin/backups/upload", tok, raw=body, ctype=ct, expect=200)
    check(r.get("ok") and r["name"] in data["backups"][0]["name"] or r.get("ok"), "import archive upload", r)
    imp_name = r.get("name")
    if imp_name and imp_name != bname:
        code, r, _, _ = req("DELETE", f"/api/admin/backups/{imp_name}", tok, expect=200)
        check(code == 200, "delete backup archive")
    # restore from uploaded archive file
    body, ct = multipart({}, [("file", "upload_restore.zip", raw_zip, "application/zip")])
    code, r, _, _ = req("POST", "/api/admin/backups/restore-upload", tok, raw=body, ctype=ct, expect=200)
    check(code == 200, "restore from archive upload", r)

    print("== users admin: password, deactivate, delete modes ==")
    code, r, _, _ = req("POST", f"/api/admin/users/{u_ana}/password", tok, payload={"password": "newpass99"}, expect=200)
    c, _, _, _ = req("POST", "/api/login", payload={"username": "ana1", "password": "newpass99"})
    check(c == 200, "password changed + login with new")
    # old token dropped
    c, _, _, _ = req("GET", "/api/me", t_ana)
    check(c == 401, "old session dropped after password change", c)
    t_ana, p_ana = login("ana1", "newpass99")
    # deactivate
    code, r, _, _ = req("PUT", f"/api/admin/users/{u_ana}", tok, payload={"active": False}, expect=200)
    c, _, _, _ = req("GET", "/api/me", t_ana)
    check(c == 401, "deactivated user session rejected", c)
    c, _, _, _ = req("POST", "/api/login", payload={"username": "ana1", "password": "newpass99"})
    check(c in (400, 401, 403), "deactivated user cannot login", c)
    code, r, _, _ = req("PUT", f"/api/admin/users/{u_ana}", tok, payload={"active": True}, expect=200)
    t_ana, _ = login("ana1", "newpass99")
    # create temp user, assign sample to them, delete keep -> username history stays
    u_tmp = mkuser("temp1", "Temp One", role_ana)
    t_tmp, _ = login("temp1", "pass1234")
    req("POST", f"/api/samples/{sid1}/assign", tok, payload={"user_id": u_tmp}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/users/{u_tmp}?mode=keep&erase_audit=0", tok, expect=200)
    check(code == 200, "delete user keep mode", r)
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", tok, expect=200)
    check(d["sample"]["assignee_name"] in ("Temp One", "temp1"), "history kept after keep-delete", d["sample"].get("assignee_name"))
    # create temp2, delete purge mode
    u_tmp2 = mkuser("temp2", "Temp Two", role_ana)
    req("POST", f"/api/samples/{sid1}/assign", tok, payload={"user_id": u_tmp2}, expect=200)
    code, r, _, _ = req("DELETE", f"/api/admin/users/{u_tmp2}?mode=purge&erase_audit=1", tok, expect=200)
    check(code == 200, "delete user purge mode", r)
    code, d, _, _ = req("GET", f"/api/samples/{sid1}", tok, expect=200)
    check(not d["sample"].get("assignee_id"), "assignee cleared after purge-delete", d["sample"].get("assignee_id"))
    code, r, _, _ = req("GET", "/api/admin/users", tok, expect=200)
    check(any(x["username"] == "temp1" and x["deleted"] for x in r["users"]) or not any(x["username"] == "temp1" for x in r["users"]), "keep-deleted user flagged deleted or listed", [(x["username"], x["deleted"], x["active"]) for x in r["users"]])
    # username reusable after purge, not after keep
    c, r, _, _ = req("POST", "/api/admin/users", tok, payload={"username": "temp1", "full_name": "again", "password": "pass1234", "role_id": role_ana})
    check(c == 400, "username still reserved after keep-delete", (c, r))
    # cannot delete self / last admin
    c, r, _, _ = req("DELETE", f"/api/admin/users/{admin['id']}?mode=keep", tok)
    check(c == 400, "cannot delete self/last admin", (c, r))
    c, r, _, _ = req("PUT", f"/api/admin/users/{admin['id']}", tok, payload={"active": False})
    check(c == 400, "cannot deactivate last admin", (c, r))

    print("== admin endpoints forbidden for non-admin ==")
    for path in ("/api/admin/roles", "/api/admin/data", "/api/admin/users", "/api/admin/backups"):
        c, rr, _, _ = req("GET", path, t_sup)
        check(c in (403, 404, 405), "GET " + path + " forbidden for supervisor", (c, rr if c != 403 else ""))

    print("== Excel Sheet Validation ==")
    VKEYS = {"validation.view", "validation.download", "validation.upload", "validation.replace", "validation.delete"}
    code, r, _, _ = req("GET", "/api/admin/permissions", tok, expect=200)
    perm_keys = {p["key"] for g_ in r["groups"] for p in g_["permissions"]}
    check(VKEYS <= perm_keys, "validation permissions seeded", sorted(VKEYS - perm_keys))
    check(any(g_["group"] == "Validation" and {p["key"] for p in g_["permissions"]} == VKEYS for g_ in r["groups"]), "validation permission group exposed to admin role editor")
    code, roles2, _, _ = req("GET", "/api/admin/roles", tok, expect=200)
    rmap = {x["name"]: x for x in roles2["roles"]}
    check(VKEYS <= set(rmap["Finished Product Supervisor"]["permissions"]), "Finished Product Supervisor has validation perms by default")
    check(VKEYS <= set(rmap["Section Head"]["permissions"]), "Section Head has validation perms by default")
    check(not any(k.startswith("validation.") for k in rmap["Analyst"]["permissions"]), "Analyst has no validation perms by default")
    check(not any(k.startswith("validation.") for k in rmap["Receiving Analyst"]["permissions"]), "Receiving Analyst has no validation perms by default")
    check(VKEYS <= set(p_sup["permissions"]) and VKEYS <= set(p_head["permissions"]), "supervisor & section head effective perms include validation")
    check(not any(k.startswith("validation.") for k in p_recv["permissions"]) and not any(k.startswith("validation.") for k in p_ana["permissions"]), "recv & analyst effective perms exclude validation")

    c, r, _, _ = req("GET", "/api/validation/products", t_recv)
    check(c == 403, "recv forbidden validation list", c)
    c, r, _, _ = req("GET", "/api/validation/products", t_ana)
    check(c == 403, "analyst forbidden validation list", c)
    c, r, _, _ = req("GET", "/api/validation/products", t_sup, expect=200)
    check(c == 200 and isinstance(r.get("products"), list), "supervisor can open validation", r)
    c, r, _, _ = req("GET", "/api/validation/products", t_head, expect=200)
    check(c == 200, "section head can open validation")
    c, r, _, _ = req("GET", "/api/validation/products", tok, expect=200)
    check(c == 200, "admin can open validation")

    c, r, _, _ = req("POST", "/api/validation/products", t_sup, payload={"name": "  "})
    check(c == 400, "empty validation product name rejected", c)
    c, r, _, _ = req("POST", "/api/validation/products", t_sup, payload={"name": "Atorvastatin 20 mg Tablets"}, expect=200)
    vp1 = r["product"]["id"]
    check(r["product"]["name"] == "Atorvastatin 20 mg Tablets" and r["product"]["file_count"] == 0, "supervisor registers validation product", r)
    c, r, _, _ = req("POST", "/api/validation/products", t_sup, payload={"name": "atorvastatin 20 mg tablets"})
    check(c == 400 and "already" in (r or {}).get("error", "").lower(), "duplicate validation product rejected (case-insensitive)", (c, r))
    c, r, _, _ = req("POST", "/api/validation/products", t_head, payload={"name": "Metformin 500 mg Tablets"}, expect=200)
    vp2 = r["product"]["id"]
    c, r, _, _ = req("POST", "/api/validation/products", t_recv, payload={"name": "Should Not Register"})
    check(c == 403, "recv cannot register validation product", c)
    c, r, _, _ = req("POST", "/api/validation/products", t_ana, payload={"name": "Should Not Register"})
    check(c == 403, "analyst cannot register validation product", c)

    print("== Validation files: upload / download / replace / delete ==")
    XLSX_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    body, ct = multipart({}, [
        ("files", "Validation Protocol.xlsx", make_xlsx_bytes("VALIDATION"), XLSX_CT),
        ("files", "Method Validation.pdf", make_pdf_bytes("VALIDATION PDF"), "application/pdf"),
        ("files", "Notes.txt", b"not allowed", "text/plain"),
    ])
    c, r, _, _ = req("POST", f"/api/validation/products/{vp1}/files", t_sup, raw=body, ctype=ct, expect=200)
    check(len(r.get("saved", [])) == 2 and len(r.get("errors", [])) == 1, "multi upload: Excel + PDF saved, .txt rejected", r)
    check({x["kind"] for x in r.get("saved", [])} == {"excel", "pdf"}, "file kinds detected (excel / pdf)", r.get("saved"))
    vf_xlsx = next(x["id"] for x in r["saved"] if x["kind"] == "excel")
    vf_pdf = next(x["id"] for x in r["saved"] if x["kind"] == "pdf")
    body, ct = multipart({}, [("files", "Calibration Report.pdf", make_pdf_bytes("CALIB"), "application/pdf")])
    c, r, _, _ = req("POST", f"/api/validation/products/{vp1}/files", t_head, raw=body, ctype=ct, expect=200)
    check(len(r.get("saved", [])) == 1, "section head uploads another PDF to same product", r)
    vf_pdf2 = r["saved"][0]["id"]
    body, ct = multipart({}, [("files", "bad.exe", b"MZ", "application/octet-stream")])
    c, r, _, _ = req("POST", f"/api/validation/products/{vp1}/files", t_sup, raw=body, ctype=ct, expect=200)
    check(not r.get("saved") and len(r.get("errors", [])) == 1, "invalid extension rejected on validation upload", r)
    c, r, _, _ = req("POST", f"/api/validation/products/{vp1}/files", t_recv, raw=body, ctype=ct)
    check(c == 403, "recv cannot upload validation files", c)
    c, r, _, _ = req("POST", "/api/validation/products/999999/files", t_sup, raw=body, ctype=ct)
    check(c == 404, "upload to unknown validation product 404", c)

    c, r, _, _ = req("GET", "/api/validation/products", t_sup, expect=200)
    p1 = next(p for p in r["products"] if p["id"] == vp1)
    check(p1["file_count"] == 3 and p1["excel_count"] == 1 and p1["pdf_count"] == 2 and len(p1["files"]) == 3, "product lists its files with counts", p1)
    check(all(f["kind"] in ("excel", "pdf") and f["original_name"] for f in p1["files"]), "validation files include kind and name")
    check(r["total_files"] == 3 and r["total_products"] == 2, "validation totals", (r.get("total_files"), r.get("total_products")))
    c, r, _, _ = req("GET", "/api/validation/products?q=Metformin", t_sup, expect=200)
    check(len(r["products"]) == 1 and r["products"][0]["name"] == "Metformin 500 mg Tablets", "search validation products by name", r)

    c, _, raw_dl, hdr = req("GET", f"/api/validation/files/{vf_xlsx}/download", t_sup, expect=200)
    check(raw_dl[:2] == b"PK", "download Excel validation file", raw_dl[:8])
    check("attachment" in (hdr.get("Content-Disposition", "").lower()), "validation download is attachment", hdr.get("Content-Disposition"))
    c, _, raw_dl, hdr = req("GET", f"/api/validation/files/{vf_pdf}/download", t_head, expect=200)
    check(raw_dl[:4] == b"%PDF" and "Method Validation.pdf" in hdr.get("Content-Disposition", ""), "download PDF validation file with original name", hdr.get("Content-Disposition"))
    c, r, _, _ = req("GET", f"/api/validation/files/{vf_xlsx}/download", t_recv)
    check(c == 403, "recv cannot download validation file", c)

    body, ct = multipart({}, [("file", "Validation Protocol v2.xlsx", make_xlsx_bytes("VALIDATION V2"), XLSX_CT)])
    c, r, _, _ = req("POST", f"/api/validation/files/{vf_xlsx}/replace", t_sup, raw=body, ctype=ct, expect=200)
    check(c == 200 and r["file"]["original_name"] == "Validation Protocol v2.xlsx", "replace validation file", r)
    c, _, raw_dl, _ = req("GET", f"/api/validation/files/{vf_xlsx}/download", t_sup, expect=200)
    check(raw_dl[:2] == b"PK", "replaced validation file downloads")
    bad_body, bad_ct = multipart({}, [("file", "bad.exe", b"MZ", "application/octet-stream")])
    c, r, _, _ = req("POST", f"/api/validation/files/{vf_xlsx}/replace", t_sup, raw=bad_body, ctype=bad_ct)
    check(c == 400, "replace validation file rejects invalid extension", c)
    c, r, _, _ = req("POST", f"/api/validation/files/{vf_xlsx}/replace", t_ana, raw=body, ctype=ct)
    check(c == 403, "analyst cannot replace validation file", c)
    c, r, _, _ = req("DELETE", f"/api/validation/files/{vf_pdf}", t_ana)
    check(c == 403, "analyst cannot delete validation file", c)

    c, r, _, _ = req("PUT", f"/api/validation/products/{vp2}", t_head, payload={"name": "Metformin 500 mg Film Coated Tablets"}, expect=200)
    check(c == 200 and r["product"]["name"] == "Metformin 500 mg Film Coated Tablets", "rename validation product", r)
    c, r, _, _ = req("PUT", f"/api/validation/products/{vp2}", t_head, payload={"name": "atorvastatin 20 mg tablets"})
    check(c == 400, "rename validation product to existing name rejected", (c, r))

    c, r, _, _ = req("DELETE", f"/api/validation/files/{vf_pdf2}", t_sup, expect=200)
    check(c == 200, "delete validation file", r)
    c, r, _, _ = req("GET", f"/api/validation/files/{vf_pdf2}/download", t_sup)
    check(c == 404, "deleted validation file is gone", c)

    # backup archives include validation files
    c, r, _, _ = req("POST", "/api/admin/backup-now", tok, payload={}, expect=200)
    bname_v = r["name"]
    c, _, zip_bytes, _ = req("GET", f"/api/admin/backups/{bname_v}/download", tok, expect=200)
    import zipfile as _zf
    with _zf.ZipFile(io.BytesIO(zip_bytes)) as z:
        zn = z.namelist()
    check(any(n.startswith("uploads/validation/") for n in zn), "backup archive includes validation files", [n for n in zn if "validation" in n][:5])
    req("DELETE", f"/api/admin/backups/{bname_v}", tok, expect=200)

    # role assignment by administrator
    print("== Validation permissions assigned to roles by admin ==")
    code, roles3, _, _ = req("GET", "/api/admin/roles", tok, expect=200)
    rmap = {x["name"]: x for x in roles3["roles"]}
    ana_perms = list(rmap["Analyst"]["permissions"]) + ["validation.view", "validation.download"]
    c, r, _, _ = req("PUT", f"/api/admin/roles/{role_ana}", tok, payload={"permissions": ana_perms}, expect=200)
    check(c == 200, "admin grants validation perms to Analyst role", r)
    c, r, _, _ = req("GET", "/api/validation/products", t_ana)
    check(c == 200, "analyst can open validation after role change", (c, r))
    c, r, _, _ = req("GET", f"/api/validation/files/{vf_pdf}/download", t_ana)
    check(c == 200, "analyst can download validation file after role grant", c)
    c, r, _, _ = req("POST", "/api/validation/products", t_ana, payload={"name": "Analyst Product"})
    check(c == 403, "analyst still cannot upload without validation.upload", c)
    head_perms = [p for p in rmap["Section Head"]["permissions"] if not p.startswith("validation.")]
    c, r, _, _ = req("PUT", f"/api/admin/roles/{role_head}", tok, payload={"permissions": head_perms}, expect=200)
    check(c == 200, "admin revokes validation perms from Section Head role", r)
    c, r, _, _ = req("GET", "/api/validation/products", t_head)
    check(c == 403, "section head loses validation access when role perms revoked", c)
    c, r, _, _ = req("GET", "/api/validation/products", t_sup, expect=200)
    check(c == 200, "supervisor keeps validation access", c)
    c, r, _, _ = req("PUT", f"/api/admin/roles/{role_head}", tok, payload={"permissions": rmap["Section Head"]["permissions"]}, expect=200)
    c, r, _, _ = req("GET", "/api/validation/products", t_head, expect=200)
    check(c == 200, "section head access restored", c)
    c, r, _, _ = req("PUT", f"/api/admin/roles/{role_ana}", tok, payload={"permissions": rmap["Analyst"]["permissions"]}, expect=200)
    c, r, _, _ = req("GET", "/api/validation/products", t_ana)
    check(c == 403, "analyst access removed when role perms restored", c)
    # per-user override
    c, r, _, _ = req("PUT", f"/api/admin/users/{u_recv}", tok, payload={"extra_permissions": ["validation.view", "validation.download"]}, expect=200)
    c, r, _, _ = req("GET", "/api/validation/products", t_recv)
    check(c == 200, "per-user override grants validation.view", (c, r))
    c, r, _, _ = req("POST", "/api/validation/products", t_recv, payload={"name": "nope"})
    check(c == 403, "per-user override does not grant validation.upload", c)
    c, r, _, _ = req("PUT", f"/api/admin/users/{u_recv}", tok, payload={"extra_permissions": []}, expect=200)
    c, r, _, _ = req("GET", "/api/validation/products", t_recv)
    check(c == 403, "per-user override removed", c)

    # delete product with files
    body, ct = multipart({}, [("files", "Temp.pdf", make_pdf_bytes("TMP"), "application/pdf")])
    c, r, _, _ = req("POST", f"/api/validation/products/{vp2}/files", t_sup, raw=body, ctype=ct, expect=200)
    vf_tmp = r["saved"][0]["id"]
    c, r, _, _ = req("DELETE", f"/api/validation/products/{vp2}", t_ana)
    check(c == 403, "analyst cannot delete validation product", c)
    c, r, _, _ = req("DELETE", f"/api/validation/products/{vp2}", t_sup, expect=200)
    check(c == 200, "delete validation product with its files", r)
    c, r, _, _ = req("GET", "/api/validation/products", t_sup, expect=200)
    check(not any(p["id"] == vp2 for p in r["products"]), "deleted validation product no longer listed")
    c, r, _, _ = req("GET", f"/api/validation/files/{vf_tmp}/download", t_sup)
    check(c == 404, "files of deleted validation product are gone", c)

    c, r, _, _ = req("GET", "/api/audit?entity_type=validation&page=1", tok, expect=200)
    vacts = {row["action"] for row in r["rows"]}
    check({"validation_product_create", "validation_product_edit", "validation_product_delete", "validation_file_upload", "validation_file_replace", "validation_file_delete"} <= vacts, "validation actions recorded in audit trail", sorted(vacts))

    print("== Factory Reset (administrators only, verified) ==")
    c, r, _, _ = req("POST", "/api/admin/factory-reset", t_sup, payload={"confirm": "DELETE ALL DATA", "password": "pass1234"})
    check(c == 403, "factory reset forbidden for supervisor", (c, r))
    # even with admin.backup granted, a non-admin role is refused
    code, roles4, _, _ = req("GET", "/api/admin/roles", tok, expect=200)
    rmap4 = {x["name"]: x for x in roles4["roles"]}
    req("PUT", f"/api/admin/roles/{role_sup}", tok, payload={"permissions": list(rmap4["Finished Product Supervisor"]["permissions"]) + ["admin.backup"]}, expect=200)
    c, r, _, _ = req("POST", "/api/admin/factory-reset", t_sup, payload={"confirm": "DELETE ALL DATA", "password": "pass1234"})
    check(c == 403 and "administrator" in (r or {}).get("error", "").lower(), "factory reset refused for non-admin even with admin.backup permission", (c, r))
    req("PUT", f"/api/admin/roles/{role_sup}", tok, payload={"permissions": rmap4["Finished Product Supervisor"]["permissions"]}, expect=200)

    c, r, _, _ = req("POST", "/api/admin/factory-reset", tok, payload={"confirm": "yes", "password": "admin123"})
    check(c == 400, "factory reset requires confirmation phrase", (c, r))
    c, r, _, _ = req("POST", "/api/admin/factory-reset", tok, payload={"confirm": "DELETE ALL DATA", "password": "wrongpass"})
    check(c == 403, "factory reset requires correct administrator password", (c, r))
    c, r, _, _ = req("GET", "/api/validation/products", t_sup, expect=200)
    check(c == 200 and r["total_products"] == 1, "data intact after failed factory reset attempts", r.get("total_products"))
    c, r, _, _ = req("POST", "/api/admin/factory-reset", tok, payload={"confirm": "DELETE ALL DATA", "password": "admin123"}, expect=200)
    check(c == 200 and r.get("ok"), "factory reset succeeds with phrase + admin password", r)
    c, _, _, _ = req("GET", "/api/me", tok)
    check(c == 401, "admin session cleared after factory reset", c)
    c, _, _, _ = req("GET", "/api/validation/products", t_sup)
    check(c == 401, "other users signed out after factory reset", c)
    tok2, admin2 = login("admin", "admin123")
    check(admin2.get("role_is_admin") and admin2["username"] == "admin", "default admin/admin123 works after reset")
    c, r, _, _ = req("GET", "/api/samples", tok2, expect=200)
    check(r["total"] == 0 and not r["rows"], "samples erased by factory reset", r.get("total"))
    c, r, _, _ = req("GET", "/api/validation/products", tok2, expect=200)
    check(r["total_products"] == 0 and r["total_files"] == 0, "validation products & files erased by factory reset", r)
    c, r, _, _ = req("GET", "/api/admin/users", tok2, expect=200)
    check(len(r["users"]) == 1 and r["users"][0]["username"] == "admin", "only default admin remains after reset", [u["username"] for u in r["users"]])
    c, r, _, _ = req("GET", "/api/admin/roles", tok2, expect=200)
    rnames = sorted(x["name"] for x in r["roles"])
    check(rnames == sorted(["Administrator", "Receiving Analyst", "Finished Product Supervisor", "Analyst", "Section Head"]), "default roles restored after reset", rnames)
    c, r, _, _ = req("GET", "/api/admin/data", tok2, expect=200)
    check(not r["backups"], "backups erased by factory reset", r.get("backups"))
    dd = r["data_dir"]
    leftovers = []
    for sub in ("coa", "charts", "validation", "avatars", "branding"):
        for root, dirs, files in os.walk(os.path.join(dd, "uploads", sub)):
            for f in files:
                fp = os.path.join(root, f).replace("\\", "/")
                if not fp.endswith("uploads/branding/logo.png"):
                    leftovers.append(fp)
    check(not leftovers, "uploaded files erased from disk by factory reset", leftovers[:5])
    c, _, _, _ = req("POST", "/api/login", payload={"username": "sup1", "password": "pass1234"})
    check(c in (400, 401, 404), "old users removed by factory reset", c)
    c, r, _, _ = req("GET", "/api/admin/permissions", tok2, expect=200)
    check(VKEYS <= {p["key"] for g_ in r["groups"] for p in g_["permissions"]}, "validation permissions re-seeded after reset")

    print("== Audit Trail: clear option (permission audit.clear) + admin enable/disable ==")
    ACP = "CLEAR AUDIT TRAIL"
    c, r, _, _ = req("GET", "/api/admin/permissions", tok2, expect=200)
    gperm = {p["key"] for g_ in r["groups"] if g_["group"] == "Governance" for p in g_["permissions"]}
    check("audit.clear" in gperm and "audit.view" in gperm, "audit.clear permission seeded in Governance group", sorted(gperm))
    check(any(p["key"] == "audit.clear" for g_ in r["groups"] if g_["group"] == "Governance" for p in g_["permissions"]), "audit.clear exposed to the admin role/permission editors")
    c, r, _, _ = req("GET", "/api/admin/roles", tok2, expect=200)
    rmap_ao = {x["name"]: x for x in r["roles"]}
    check(not any("audit.clear" in x["permissions"] for x in r["roles"] if not x["is_admin"]), "audit.clear not granted to non-admin roles by default")
    check(rmap_ao["Administrator"]["is_admin"] == 1, "Administrator role remains admin")

    # a role with audit.view only (no audit.clear) and one user with that role
    c, r, _, _ = req("POST", "/api/admin/roles", tok2, payload={"name": "Audit Officer", "description": "Views the audit trail", "permissions": ["audit.view"]}, expect=200)
    rid_ao = r["id"]
    c, r, _, _ = req("POST", "/api/admin/users", tok2, payload={"username": "audit1", "full_name": "Audit Officer One", "password": "pass1234", "role_id": rid_ao}, expect=200)
    uid_ao = r["id"]
    t_aud, p_aud = login("audit1", "pass1234")
    check("audit.view" in p_aud["permissions"] and "audit.clear" not in p_aud["permissions"], "audit officer has audit.view but not audit.clear by default", p_aud["permissions"])

    c, r, _, _ = req("GET", "/api/audit?page=1", t_aud, expect=200)
    check(c == 200 and r["total"] >= 1 and r.get("enabled") is True, "audit officer views audit trail; recording enabled reported", (r.get("total"), r.get("enabled")))

    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": ACP, "password": "pass1234"})
    check(c == 403 and "permission" in (r or {}).get("error", "").lower(), "clear audit trail forbidden without audit.clear", (c, r))
    c, r, _, _ = req("PUT", "/api/audit/setting", t_aud, payload={"enabled": False})
    check(c == 403 and "administrator" in (r or {}).get("error", "").lower(), "audit on/off switch forbidden for non-administrator", (c, r))

    # grant audit.clear to the role
    req("PUT", f"/api/admin/roles/{rid_ao}", tok2, payload={"permissions": ["audit.view", "audit.clear"]}, expect=200)
    tot_before = req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"]
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": "nope", "password": "pass1234"})
    check(c == 400, "clear audit trail requires confirmation phrase", (c, r))
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": ACP, "password": "wrongpass"})
    check(c == 403, "clear audit trail requires correct password", (c, r))
    check(req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"] == tot_before, "audit trail intact after failed clear attempts")
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": "clear audit trail", "password": "pass1234"}, expect=200)
    check(c == 200 and r.get("ok") and r.get("deleted") == tot_before, "role-granted audit.clear clears the audit trail", (c, r, tot_before))
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r["total"] == 1 and r["rows"][0]["action"] == "audit_clear" and r["rows"][0]["username"] == "audit1" and r["rows"][0]["entity_type"] == "audit", "clear action itself is recorded in the audit trail", (r.get("total"), [(x["action"], x["username"]) for x in r.get("rows", [])]))
    check(r.get("actions") == ["audit_clear"], "audit action filter refreshed after clear", r.get("actions"))

    # revoke from role -> forbidden again
    req("PUT", f"/api/admin/roles/{rid_ao}", tok2, payload={"permissions": ["audit.view"]}, expect=200)
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": ACP, "password": "pass1234"})
    check(c == 403, "revoking audit.clear from role blocks clearing", (c, r))

    # per-person allow override
    req("PUT", f"/api/admin/users/{uid_ao}", tok2, payload={"extra_permissions": ["audit.clear"], "denied_permissions": []}, expect=200)
    t_aud, p_aud = login("audit1", "pass1234")
    check("audit.clear" in p_aud["permissions"], "per-person extra audit.clear granted", "audit.clear" in p_aud["permissions"])
    tot_p = req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"]
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": ACP, "password": "pass1234"}, expect=200)
    check(c == 200 and r.get("deleted") == tot_p, "per-person allowed user clears the audit trail", (c, r, tot_p))
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r["total"] == 1 and r["rows"][0]["username"] == "audit1" and r["rows"][0]["action"] == "audit_clear", "per-person clear recorded", (r.get("total"), [(x["action"], x["username"]) for x in r.get("rows", [])]))

    # per-person deny overrides a role grant
    req("PUT", f"/api/admin/roles/{rid_ao}", tok2, payload={"permissions": ["audit.view", "audit.clear"]}, expect=200)
    req("PUT", f"/api/admin/users/{uid_ao}", tok2, payload={"extra_permissions": [], "denied_permissions": ["audit.clear"]}, expect=200)
    t_aud, p_aud = login("audit1", "pass1234")
    check("audit.clear" not in p_aud["permissions"], "per-person deny removes audit.clear even when the role grants it")
    c, r, _, _ = req("POST", "/api/audit/clear", t_aud, payload={"confirm": ACP, "password": "pass1234"})
    check(c == 403, "per-person denied user cannot clear the audit trail", (c, r))
    req("PUT", f"/api/admin/users/{uid_ao}", tok2, payload={"extra_permissions": ["audit.clear"], "denied_permissions": []}, expect=200)
    req("PUT", f"/api/admin/roles/{rid_ao}", tok2, payload={"permissions": ["audit.view"]}, expect=200)
    c, r, _, _ = req("PUT", "/api/audit/setting", t_aud, payload={"enabled": False})
    check(c == 403, "non-administrator with audit.clear still cannot toggle the audit trail", (c, r))
    req("PUT", f"/api/admin/users/{uid_ao}", tok2, payload={"extra_permissions": [], "denied_permissions": []}, expect=200)

    # administrator turns the audit trail off
    tot_before = req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"]
    c, r, _, _ = req("PUT", "/api/audit/setting", tok2, payload={"enabled": False}, expect=200)
    check(c == 200 and r.get("enabled") is False and r.get("ok"), "administrator disables audit trail recording", r)
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r.get("enabled") is False and r["total"] == tot_before + 1 and r["rows"][0]["action"] == "audit_toggle" and "disabled" in r["rows"][0]["summary"].lower(), "disable action recorded and status reported as off", (r.get("enabled"), r.get("total"), [(x["action"], x["summary"]) for x in r.get("rows", [])[:2]]))
    c, r, _, _ = req("PUT", "/api/audit/setting", tok2, payload={"enabled": False}, expect=200)
    check(req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"] == tot_before + 1, "disabling again does not add duplicate entries", r.get("message"))
    # while off: logins and data changes work but are not recorded
    c, r, _, _ = req("POST", "/api/login", payload={"username": "admin", "password": "admin123"}, expect=200)
    c2, r2, _, _ = req("POST", "/api/samples/register", tok2, payload={"product_name": "Audit Off Product", "stage": "Finished Product", "sample_type": "Production Batch", "subtype": "", "date": "2026-12-29", "time": "10:00", "comment": "", "batches": ["AUD-OFF-0001"]}, expect=200)
    check(c2 == 200 and r2.get("created"), "samples can still be registered while the audit trail is off", (c2, r2))
    c, r, _, _ = req("POST", "/api/login", payload={"username": "audit1", "password": "pass1234"}, expect=200)
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r["total"] == tot_before + 1 and r.get("enabled") is False, "no new audit records written while recording is off", r.get("total"))
    c, r, _, _ = req("GET", "/api/samples?q=AUD-OFF-0001", tok2, expect=200)
    check(r["total"] == 1, "sample registered while audit off is stored", r.get("total"))

    # clear while recording is off leaves an empty log (no clear row)
    c, r, _, _ = req("POST", "/api/audit/clear", tok2, payload={"confirm": ACP, "password": "admin123"}, expect=200)
    check(c == 200 and r.get("deleted") == tot_before + 1, "administrator clears audit trail while recording is off", (c, r))
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r["total"] == 0 and not r["rows"] and r.get("enabled") is False, "audit trail empty after clear while disabled", (r.get("total"), r.get("enabled")))
    req("POST", "/api/login", payload={"username": "admin", "password": "admin123"}, expect=200)
    check(req("GET", "/api/audit?page=1", tok2, expect=200)[1]["total"] == 0, "logins still not recorded while audit trail is off")

    # administrator turns the audit trail back on
    c, r, _, _ = req("PUT", "/api/audit/setting", tok2, payload={"enabled": True}, expect=200)
    check(c == 200 and r.get("enabled") is True, "administrator re-enables audit trail recording", r)
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r.get("enabled") is True and r["total"] == 1 and r["rows"][0]["action"] == "audit_toggle" and "enabled" in r["rows"][0]["summary"].lower(), "enable action recorded and status reported as on", (r.get("enabled"), r.get("total"), [(x["action"], x["summary"]) for x in r.get("rows", [])[:2]]))
    req("POST", "/api/login", payload={"username": "admin", "password": "admin123"}, expect=200)
    c, r, _, _ = req("GET", "/api/audit?page=1", tok2, expect=200)
    check(r["total"] == 2 and r["rows"][0]["action"] == "login", "new actions are recorded again after re-enabling", (r.get("total"), [x["action"] for x in r.get("rows", [])]))

    print("== Chat: enable/disable for everyone + chat.use per role/person ==")
    c, r, _, _ = req("GET", "/api/admin/permissions", tok2, expect=200)
    gcomm = {p["key"] for g_ in r["groups"] if g_["group"] == "Communication" for p in g_["permissions"]}
    check({"chat.use", "chat.general", "chat.private", "chat.moderate"} <= gcomm, "chat.use and chat permissions seeded in Communication group", sorted(gcomm))
    c, r, _, _ = req("GET", "/api/admin/roles", tok2, expect=200)
    rmap_c = {x["name"]: x for x in r["roles"]}
    chat_roles_ok = all("chat.use" in rmap_c[n]["permissions"] for n in ("Receiving Analyst", "Finished Product Supervisor", "Analyst", "Section Head"))
    check(chat_roles_ok, "builtin non-admin roles include chat.use", {n: [p for p in rmap_c[n]["permissions"] if p.startswith("chat.")] for n in ("Receiving Analyst", "Analyst")})

    # role with general/private but no chat.use (old style) + user chat1
    c, r, _, _ = req("POST", "/api/admin/roles", tok2, payload={"name": "Chat Legacy Role", "description": "chat without chat.use", "permissions": ["chat.general", "chat.private", "samples.view.all"]}, expect=200)
    rid_chat = r["id"]
    c, r, _, _ = req("POST", "/api/admin/users", tok2, payload={"username": "chat1", "full_name": "Chat One", "password": "pass1234", "role_id": rid_chat}, expect=200)
    uid_chat1 = r["id"]
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check("chat.use" not in p_chat1["permissions"] and p_chat1.get("chat_enabled") is True, "chat_enabled True by default; legacy role has no chat.use", (p_chat1.get("chat_enabled"), [x for x in p_chat1["permissions"] if x.startswith("chat.")]))
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1)
    check(c == 403 and "permission" in (r or {}).get("error", "").lower(), "user without chat.use cannot open conversations", (c, r))
    c, r, _, _ = req("GET", "/api/chat/messages?peer=general", t_chat1)
    check(c == 403, "user without chat.use cannot read messages", (c, r))
    c, r, _, _ = req("POST", "/api/chat/send", t_chat1, payload={"peer": "general", "body": "should be blocked"})
    check(c == 403, "user without chat.use cannot send messages", (c, r))
    c, poll1, _, _ = req("GET", "/api/poll?after_chat_id=-1", t_chat1, expect=200)
    check(poll1.get("unread_total") == 0 and not poll1.get("incoming") and poll1.get("chat_enabled") is True, "poll for user without chat.use returns no chat data", (poll1.get("unread_total"), poll1.get("incoming"), poll1.get("chat_enabled")))

    # per-person extra chat.use
    req("PUT", f"/api/admin/users/{uid_chat1}", tok2, payload={"extra_permissions": ["chat.use"], "denied_permissions": []}, expect=200)
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check("chat.use" in p_chat1["permissions"], "per-person extra chat.use granted", [x for x in p_chat1["permissions"] if x.startswith("chat.")])
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1, expect=200)
    check(any(x["peer"] == "general" for x in r["conversations"]) and r.get("enabled") is True and r.get("can_toggle") is False, "per-person granted user can use chat; can_toggle False", (r.get("enabled"), r.get("can_toggle"), [x["peer"] for x in r.get("conversations", [])]))
    c, r, _, _ = req("POST", "/api/chat/send", t_chat1, payload={"peer": "general", "body": "Hello from chat1 before switch off"}, expect=200)
    msg_id = r.get("id") if isinstance(r, dict) else None
    check(c == 200 and r.get("ok") and msg_id, "personally granted user sends a message", r)
    c, r, _, _ = req("GET", "/api/chat/messages?peer=general", t_chat1, expect=200)
    check(any(m["id"] == msg_id and m["body"] == "Hello from chat1 before switch off" for m in r["messages"]), "sent message is readable", r.get("max_id"))

    # role-level chat.use grant works
    req("PUT", f"/api/admin/users/{uid_chat1}", tok2, payload={"extra_permissions": [], "denied_permissions": []}, expect=200)
    req("PUT", f"/api/admin/roles/{rid_chat}", tok2, payload={"permissions": ["chat.use", "chat.general", "chat.private", "samples.view.all"]}, expect=200)
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check("chat.use" in p_chat1["permissions"], "role-granted chat.use applies to its users")
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1, expect=200)
    check(any(x["peer"] == "general" for x in r["conversations"]), "role-granted user can use chat")

    # per-person deny chat.use overrides role grant
    req("PUT", f"/api/admin/users/{uid_chat1}", tok2, payload={"extra_permissions": [], "denied_permissions": ["chat.use"]}, expect=200)
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check("chat.use" not in p_chat1["permissions"] and "chat.general" in p_chat1["permissions"], "per-person deny removes chat.use even when the role grants it")
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1)
    check(c == 403, "per-person denied user cannot open conversations", (c, r))
    c, r, _, _ = req("POST", "/api/chat/send", t_chat1, payload={"peer": "general", "body": "denied"})
    check(c == 403, "per-person denied user cannot send messages", (c, r))
    req("PUT", f"/api/admin/users/{uid_chat1}", tok2, payload={"extra_permissions": [], "denied_permissions": []}, expect=200)
    t_chat1, p_chat1 = login("chat1", "pass1234")

    # non-admin cannot toggle the global switch
    c, r, _, _ = req("PUT", "/api/chat/setting", t_chat1, payload={"enabled": False})
    check(c == 403 and "administrator" in (r or {}).get("error", "").lower(), "non-administrator cannot toggle chat", (c, r))

    # administrator turns chat off for everyone
    c, r, _, _ = req("PUT", "/api/chat/setting", tok2, payload={"enabled": False}, expect=200)
    check(c == 200 and r.get("ok") and r.get("enabled") is False and "disabled" in (r.get("message") or "").lower(), "administrator disables chat for everyone", r)
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check(p_chat1.get("chat_enabled") is False, "login payload reports chat disabled", p_chat1.get("chat_enabled"))
    c, r, _, _ = req("GET", "/api/me", t_chat1, expect=200)
    check(r["user"].get("chat_enabled") is False, "/api/me reports chat disabled", r["user"].get("chat_enabled"))
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1, expect=200)
    check(r.get("enabled") is False and r.get("can_toggle") is False and r.get("conversations") == [], "user conversations returns empty disabled when chat is off", r)
    c, r, _, _ = req("GET", "/api/chat/messages?peer=general", t_chat1)
    check(c == 403 and "disabled" in (r or {}).get("error", "").lower(), "user cannot read messages while chat is off", (c, r))
    c, r, _, _ = req("POST", "/api/chat/send", t_chat1, payload={"peer": "general", "body": "while off"})
    check(c == 403 and "disabled" in (r or {}).get("error", "").lower(), "user cannot send messages while chat is off", (c, r))
    c, r, _, _ = req("DELETE", f"/api/chat/messages/{msg_id}", t_chat1)
    check(c == 403 and "disabled" in (r or {}).get("error", "").lower(), "user cannot delete messages while chat is off", (c, r))
    c, poll_off, _, _ = req("GET", "/api/poll?after_chat_id=0", t_chat1, expect=200)
    check(poll_off.get("chat_enabled") is False and poll_off.get("unread_total") == 0 and poll_off.get("unread_by_conv") == {} and poll_off.get("incoming") == [], "poll reports chat off with no unread/incoming", (poll_off.get("chat_enabled"), poll_off.get("unread_total"), poll_off.get("incoming")))
    c, r, _, _ = req("GET", "/api/chat/conversations", tok2, expect=200)
    check(r.get("enabled") is False and r.get("can_toggle") is True and r.get("conversations") == [], "admin conversations reports disabled and can_toggle", r)
    c, r, _, _ = req("GET", "/api/chat/messages?peer=general", tok2)
    check(c == 403 and "disabled" in (r or {}).get("error", "").lower(), "admin also cannot read chat while it is off", (c, r))

    # audit trail records the toggle
    c, r, _, _ = req("GET", "/api/audit?page=1&action=chat_toggle", tok2, expect=200)
    check(r["total"] == 1 and r["rows"][0]["action"] == "chat_toggle" and r["rows"][0]["username"] == "admin" and "disabled" in r["rows"][0]["summary"].lower(), "chat disable recorded in audit trail", (r.get("total"), [(x["action"], x["summary"]) for x in r.get("rows", [])[:2]]))
    c, r, _, _ = req("PUT", "/api/chat/setting", tok2, payload={"enabled": False}, expect=200)
    check(c == 200 and r.get("enabled") is False and "already disabled" in (r.get("message") or "").lower(), "disabling chat again reports already disabled", r)
    c, r, _, _ = req("GET", "/api/audit?page=1&action=chat_toggle", tok2, expect=200)
    check(r["total"] == 1, "disabling chat again does not add duplicate audit entries", r.get("total"))

    # administrator turns chat back on
    c, r, _, _ = req("PUT", "/api/chat/setting", tok2, payload={"enabled": True}, expect=200)
    check(c == 200 and r.get("enabled") is True and "enabled" in (r.get("message") or "").lower(), "administrator re-enables chat", r)
    c, r, _, _ = req("GET", "/api/audit?page=1&action=chat_toggle", tok2, expect=200)
    check(r["total"] == 2 and r["rows"][0]["action"] == "chat_toggle" and "enabled" in r["rows"][0]["summary"].lower() and r["rows"][0]["username"] == "admin", "chat enable recorded in audit trail", (r.get("total"), [(x["action"], x["summary"]) for x in r.get("rows", [])[:2]]))
    t_chat1, p_chat1 = login("chat1", "pass1234")
    check(p_chat1.get("chat_enabled") is True, "login payload reports chat enabled again", p_chat1.get("chat_enabled"))
    c, r, _, _ = req("GET", "/api/chat/conversations", t_chat1, expect=200)
    check(r.get("enabled") is True and r.get("can_toggle") is False and any(x["peer"] == "general" for x in r["conversations"]), "conversations work again after re-enabling", (r.get("enabled"), [x["peer"] for x in r.get("conversations", [])]))
    c, r, _, _ = req("GET", "/api/chat/messages?peer=general", t_chat1, expect=200)
    check(any(m["id"] == msg_id and m["body"] == "Hello from chat1 before switch off" for m in r["messages"]), "earlier message kept and visible again after re-enabling", r.get("max_id"))
    c, r, _, _ = req("POST", "/api/chat/send", t_chat1, payload={"peer": "general", "body": "Back online"}, expect=200)
    check(c == 200 and r.get("ok"), "user can send messages again after re-enabling", r)
    c, poll_on, _, _ = req("GET", "/api/poll?after_chat_id=-1", tok2, expect=200)
    check(poll_on.get("chat_enabled") is True, "poll reports chat enabled again", poll_on.get("chat_enabled"))

    print("== copyright lock & protection ==")
    tok_end, _adm_end = login("admin", "admin123")
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg.get("copyright") == "\u00a9 Abdo" and cfg.get("copyright_name") == "Abdo" and "Abdo" in (cfg.get("copyright_notice") or ""), "public config exposes the permanent copyright Abdo", cfg.get("copyright"))
    check(cfg.get("copyright_locked") is True, "public config marks the copyright as locked", cfg.get("copyright_locked"))
    body, ct = multipart({"copyright": "\u00a9 Hacker", "app_name": "Should Not Apply"}, [])
    code, r, _, _ = req("POST", "/api/admin/appearance", tok_end, raw=body, ctype=ct)
    check(code == 403 and "locked" in (r or {}).get("error", "").lower(), "appearance rejects any attempt to change the copyright", (code, r))
    code, r, _, _ = req("POST", "/api/admin/appearance", tok_end, payload={"copyright": "\u00a9 Hacker"})
    check(code == 403 and "locked" in (r or {}).get("error", "").lower(), "appearance rejects JSON copyright change", (code, r))
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg.get("copyright") == "\u00a9 Abdo" and cfg.get("app_name") != "Should Not Apply", "copyright and app name unchanged after rejected attempts", (cfg.get("copyright"), cfg.get("app_name")))
    body, ct = multipart({"app_name": "QC Flow Renamed"}, [])
    code, r, _, _ = req("POST", "/api/admin/appearance", tok_end, raw=body, ctype=ct, expect=200)
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg.get("app_name") == "QC Flow Renamed" and cfg.get("copyright") == "\u00a9 Abdo", "app name editable while copyright stays locked", (cfg.get("app_name"), cfg.get("copyright")))
    body, ct = multipart({"app_name": "Finished Product Samples Work Flow"}, [])
    req("POST", "/api/admin/appearance", tok_end, raw=body, ctype=ct, expect=200)
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg.get("app_name") == "Finished Product Samples Work Flow" and cfg.get("copyright") == "\u00a9 Abdo", "app name restored and copyright intact", (cfg.get("app_name"), cfg.get("copyright")))
    code, _, idx, _ = req("GET", "/")
    check(code == 200 and b'id="appCopyright"' in idx and b'id="loginCopyright"' in idx, "index page shows copyright placeholders", code)
    code, _, js, _ = req("GET", "/static/app_admin.js")
    check(code == 200 and "permanently locked" in js.decode("utf-8", "replace"), "appearance UI shows copyright as locked", code)
    code, r, _, _ = req("PUT", "/api/audit/setting", tok_end, payload={"copyright": "x", "enabled": True}, expect=200)
    code, cfg, _, _ = req("GET", "/api/public/config", expect=200)
    check(cfg.get("copyright") == "\u00a9 Abdo", "other settings endpoints cannot alter copyright", cfg.get("copyright"))

    print()
    print(f"RESULT: {PASSES} passed, {len(FAILS)} failed")
    for f in FAILS:
        print("  FAILED:", f)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
