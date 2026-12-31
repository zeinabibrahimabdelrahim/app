PERMISSIONS = [
    ("samples.view.all", "View all samples (otherwise only samples assigned to or created by the user)", "Samples", 1),
    ("samples.create", "Register new samples", "Samples", 2),
    ("samples.delete", "Delete samples (move to Recycle Bin)", "Samples", 3),
    ("samples.restore", "Restore samples from Recycle Bin", "Samples", 4),
    ("samples.purge", "Permanently delete samples and their history", "Samples", 5),
    ("assign.analyst", "Assign samples to an analyst", "Samples", 6),
    ("samples.edit", "Edit sample data (master switch)", "Sample Fields", 10),
    ("samples.edit.product_name", "Edit Product Name", "Sample Fields", 11),
    ("samples.edit.batch_no", "Edit Batch Number", "Sample Fields", 12),
    ("samples.edit.datetime", "Edit Received Date / Time", "Sample Fields", 13),
    ("samples.edit.stage", "Edit Stage", "Sample Fields", 14),
    ("samples.edit.sample_type", "Edit Sample Type", "Sample Fields", 15),
    ("samples.edit.subtype", "Edit Sample Type Detail", "Sample Fields", 16),
    ("samples.edit.comment", "Edit / add sample comment", "Sample Fields", 17),
    ("samples.edit.custom_fields", "Edit custom column values", "Sample Fields", 18),
    ("samples.edit.assignee", "Change assigned analyst through Edit", "Sample Fields", 19),
    ("status.receive", "Set status: Received", "Workflow Actions", 30),
    ("status.pending", "Set status: Pending", "Workflow Actions", 31),
    ("status.ongoing", "Set status: Ongoing (start analysis)", "Workflow Actions", 32),
    ("status.complete", "Set status: Completed (analysis finished)", "Workflow Actions", 33),
    ("status.review", "Set status: Reviewed (supervisor review)", "Workflow Actions", 34),
    ("status.revise", "Return sample for revision (to Ongoing)", "Workflow Actions", 35),
    ("status.approve", "Set status: Approved", "Workflow Actions", 36),
    ("status.oos", "Set status: OOS", "Workflow Actions", 37),
    ("status.awaiting", "Set status: Awaiting", "Workflow Actions", 38),
    ("files.upload.coa", "Upload COA files (Excel)", "Files", 50),
    ("files.upload.chart", "Upload Sample Chart files (PDF)", "Files", 51),
    ("files.download", "Download files", "Files", 52),
    ("files.replace", "Replace files", "Files", 53),
    ("files.delete", "Delete files", "Files", 54),
    ("validation.view", "Open the Excel Sheet Validation section", "Validation", 55),
    ("validation.download", "Download validation files", "Validation", 56),
    ("validation.upload", "Register validation products and upload validation files", "Validation", 57),
    ("validation.replace", "Replace validation files", "Validation", 58),
    ("validation.delete", "Delete validation files and products", "Validation", 59),
    ("report.export", "Export PDF reports (viewed / selected samples)", "Reports", 60),
    ("report.designer", "Use the report designer (create / edit templates)", "Reports", 61),
    ("chat.use", "Use chat (open the Chat section)", "Communication", 70),
    ("chat.general", "Use General chat", "Communication", 71),
    ("chat.private", "Use private chat", "Communication", 72),
    ("chat.moderate", "Delete any chat message", "Communication", 73),
    ("audit.view", "View audit trail", "Governance", 80),
    ("audit.clear", "Clear audit trail (delete all audit log records)", "Governance", 81),
    ("admin.users", "Manage users", "Administration", 90),
    ("admin.roles", "Manage roles and permissions", "Administration", 91),
    ("admin.workflow", "Manage statuses and workflow transitions", "Administration", 92),
    ("admin.types", "Manage stages, sample types and details", "Administration", 93),
    ("admin.columns", "Manage custom columns", "Administration", 94),
    ("admin.appearance", "Manage appearance (name, logo, background)", "Administration", 95),
    ("admin.backup", "Manage data location, backups and restore", "Administration", 96),
]

EDIT_FIELD_PERMS = {
    "product_name": "samples.edit.product_name",
    "batch_no": "samples.edit.batch_no",
    "received_date": "samples.edit.datetime",
    "received_time": "samples.edit.datetime",
    "stage": "samples.edit.stage",
    "sample_type": "samples.edit.sample_type",
    "subtype": "samples.edit.subtype",
    "comment": "samples.edit.comment",
    "custom": "samples.edit.custom_fields",
    "assignee_id": "samples.edit.assignee",
}

STAGES = ["Finished Product", "Semi-Finished Product", "Process Validation", "Bulk"]

SAMPLE_TYPES = [
    ("Production Batch", []),
    ("Process Validation", ["Bulk 10 Samples", "Bulk Filling", "Stripping"]),
    ("Hold Time Study", ["Initial Sample", "Final Sample"]),
]

STATUSES = [
    # key, name, color, sort, is_initial
    ("registered", "Registered", "#2563eb", 1, 1),
    ("received", "Received", "#0891b2", 2, 0),
    ("pending", "Pending", "#d97706", 3, 0),
    ("awaiting", "Awaiting", "#ea580c", 4, 0),
    ("ongoing", "Ongoing", "#7c3aed", 5, 0),
    ("completed", "Completed", "#0d9488", 6, 0),
    ("reviewed", "Reviewed", "#65a30d", 7, 0),
    ("approved", "Approved", "#047857", 8, 0),
    ("oos", "OOS", "#dc2626", 9, 0),
]

# from, to, label, permission, requires_comment, requires_assignee, requires_coa,
# records_reviewer, records_approver, sort
TRANSITIONS = [
    ("registered", "received", "Receive Sample", "status.receive", 0, 0, 0, 0, 0, 1),
    ("received", "pending", "Set Pending", "status.pending", 0, 0, 0, 0, 0, 2),
    ("pending", "received", "Return to Received", "status.receive", 0, 0, 0, 0, 0, 3),
    ("received", "ongoing", "Start Analysis (Ongoing)", "status.ongoing", 0, 1, 0, 0, 0, 4),
    ("pending", "ongoing", "Start Analysis (Ongoing)", "status.ongoing", 0, 1, 0, 0, 0, 5),
    ("awaiting", "received", "Resume as Received", "status.receive", 0, 0, 0, 0, 0, 6),
    ("awaiting", "ongoing", "Resume as Ongoing", "status.ongoing", 0, 1, 0, 0, 0, 7),
    ("ongoing", "completed", "Complete Analysis (COA Uploaded)", "status.complete", 0, 0, 1, 0, 0, 8),
    ("completed", "reviewed", "Review & Approve Work (Reviewed)", "status.review", 0, 0, 0, 1, 0, 9),
    ("completed", "ongoing", "Return for Revision", "status.revise", 1, 0, 0, 0, 0, 10),
    ("reviewed", "ongoing", "Return for Revision", "status.revise", 1, 0, 0, 0, 0, 11),
    ("reviewed", "approved", "Approve", "status.approve", 0, 0, 0, 0, 1, 12),
    ("*", "oos", "Mark as OOS", "status.oos", 1, 0, 0, 0, 0, 13),
    ("*", "awaiting", "Mark as Awaiting", "status.awaiting", 1, 0, 0, 0, 0, 14),
    ("oos", "ongoing", "Resume Analysis (Ongoing)", "status.ongoing", 0, 1, 0, 0, 0, 15),
]

ALL_PERMS = [p[0] for p in PERMISSIONS]

VALIDATION_PERMS = [
    "validation.view", "validation.download", "validation.upload", "validation.replace", "validation.delete",
]

VALIDATION_EXT = (".xlsx", ".xlsm", ".xls", ".csv", ".pdf")

BUILTIN_ROLES = [
    {
        "name": "Administrator",
        "description": "Full control over the application, data, users and workflow.",
        "is_admin": 1,
        "permissions": [],
    },
    {
        "name": "Receiving Analyst",
        "description": "Registers samples, edits and deletes the data entered, comments on batches.",
        "is_admin": 0,
        "permissions": [
            "samples.view.all", "samples.create", "samples.edit",
            "samples.edit.product_name", "samples.edit.batch_no", "samples.edit.datetime",
            "samples.edit.stage", "samples.edit.sample_type", "samples.edit.subtype",
            "samples.edit.comment", "samples.edit.custom_fields",
            "samples.delete", "samples.restore",
            "files.upload.coa", "files.upload.chart", "files.download", "files.replace", "files.delete",
            "chat.use", "chat.general", "chat.private",
        ],
    },
    {
        "name": "Finished Product Supervisor",
        "description": "Receives samples, sets Pending/Awaiting/OOS, assigns analysts, reviews work.",
        "is_admin": 0,
        "permissions": [
            "samples.view.all", "samples.edit",
            "samples.edit.product_name", "samples.edit.batch_no", "samples.edit.datetime",
            "samples.edit.stage", "samples.edit.sample_type", "samples.edit.subtype",
            "samples.edit.comment", "samples.edit.custom_fields", "samples.edit.assignee",
            "samples.delete", "samples.restore", "assign.analyst",
            "status.receive", "status.pending", "status.ongoing", "status.complete",
            "status.review", "status.revise", "status.oos", "status.awaiting",
            "files.upload.coa", "files.upload.chart", "files.download", "files.replace", "files.delete",
            "validation.view", "validation.download", "validation.upload", "validation.replace", "validation.delete",
            "report.export", "report.designer", "audit.view",
            "chat.use", "chat.general", "chat.private",
        ],
    },
    {
        "name": "Analyst",
        "description": "Sees assigned samples, runs analysis, uploads COA and sample charts.",
        "is_admin": 0,
        "permissions": [
            "samples.edit", "samples.edit.comment",
            "status.ongoing", "status.complete",
            "files.upload.coa", "files.upload.chart", "files.download", "files.replace", "files.delete",
            "audit.view", "chat.use", "chat.general", "chat.private",
        ],
    },
    {
        "name": "Section Head",
        "description": "Approves reviewed samples and can mark OOS / Awaiting.",
        "is_admin": 0,
        "permissions": [
            "samples.view.all", "samples.edit", "samples.edit.comment",
            "status.approve", "status.oos", "status.awaiting",
            "files.upload.coa", "files.upload.chart", "files.download", "files.replace", "files.delete",
            "validation.view", "validation.download", "validation.upload", "validation.replace", "validation.delete",
            "report.export", "report.designer", "audit.view",
            "chat.use", "chat.general", "chat.private",
        ],
    },
]

DEFAULT_REPORT_CONFIG = {
    "title": "Finished Product Samples Workflow Report",
    "subtitle": "Sample Flow Overview",
    "paper": "A4",
    "orientation": "landscape",
    "font_size": 8,
    "show_logo": True,
    "header_left": "QC - Finished Product Department",
    "header_right": "",
    "footer": "Finished Product Samples Work Flow",
    "show_generated": True,
    "summary": True,
    "show_detail": True,
    "detail_comments": True,
    "detail_files": True,
    "detail_history": True,
    "extra_note": "",
    "columns": [
        "id", "product_name", "batch_no", "received_date", "received_time", "stage",
        "sample_type", "subtype", "status_name", "assignee_name", "reviewed_by_name",
        "approved_by_name", "comment", "coa_count", "chart_count",
    ],
}
