import io
import json
import shutil
import sys
import tempfile
import time
import urllib.request
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from src.api import create_app
from src.database import connect, transaction, utc_now
from src.desktop import LocalService, main as desktop_main
from src.protection import verify_assets


class WorkflowAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.app = create_app(self.root / "workflow.sqlite3", self.root)
        self.app.config.update(TESTING=True)
        self.client = self.app.test_client()
        response = self.client.post("/api/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(response.status_code, 200, response.get_json())
        first_token = response.get_json()["token"]
        blocked = self.client.post("/api/samples", headers={"Authorization": f"Bearer {first_token}"}, json={
            "product": "Blocked", "batch": "B-0", "sample_date": "2026-01-01",
        })
        self.assertEqual(blocked.status_code, 403)
        self.admin_password = "AdminSecure123!"
        changed = self.client.post("/api/password", headers={"Authorization": f"Bearer {first_token}"}, json={
            "old_password": "admin123", "new_password": self.admin_password,
        })
        self.assertEqual(changed.status_code, 200, changed.get_json())
        response = self.client.post("/api/login", json={"username": "admin", "password": self.admin_password})
        self.assertEqual(response.status_code, 200, response.get_json())
        self.token = response.get_json()["token"]
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def tearDown(self):
        self.temp.cleanup()

    def test_version_copyright_and_health_are_available(self):
        about = self.client.get("/api/about").get_json()
        self.assertEqual(about["version"], "2.2.0")
        self.assertIn("Abdo", about["copyright"])
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_per_user_layout_and_appearance_preferences(self):
        response = self.client.put("/api/preferences", headers=self.headers, json={
            "sample_columns": ["product", "status", "custom:Line"],
            "accent_color": "#127a6c", "avatar_color": "#ded5ff",
        })
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()["preferences"]["sample_columns"], ["product", "status", "custom:Line"])
        self.assertEqual(response.get_json()["preferences"]["accent_color"], "#127a6c")
        resized = self.client.put("/api/preferences", headers=self.headers,
                                  json={"detail_dock": "bottom", "detail_size": 520})
        self.assertEqual(resized.get_json()["preferences"]["detail_dock"], "bottom")
        self.assertEqual(resized.get_json()["preferences"]["detail_size"], 520)
        invalid_size = self.client.put("/api/preferences", headers=self.headers,
                                       json={"detail_size": 100})
        self.assertEqual(invalid_size.status_code, 400)
        invalid = self.client.put("/api/preferences", headers=self.headers, json={
            "sample_columns": ["not-a-column"],
        })
        self.assertEqual(invalid.status_code, 400)

    def test_backup_period_units_are_converted_for_scheduler(self):
        response = self.client.put("/api/admin/settings", headers=self.headers,
                                   json={"backup_period_value": 2, "backup_period_unit": "months"})
        self.assertEqual(response.status_code, 200, response.get_json())
        settings = self.client.get("/api/admin/settings", headers=self.headers).get_json()["settings"]
        self.assertEqual(settings["backup_period_unit"], "months")
        self.assertEqual(float(settings["backup_interval_hours"]), 1440)
        invalid = self.client.put("/api/admin/settings", headers=self.headers,
                                  json={"backup_period_value": 2, "backup_period_unit": "years"})
        self.assertEqual(invalid.status_code, 400)

    def test_workspace_branding_and_user_avatar_uploads(self):
        image_buffer = io.BytesIO()
        Image.new("RGB", (4, 4), (30, 120, 110)).save(image_buffer, format="PNG")
        image_bytes = image_buffer.getvalue()
        branding = self.client.post("/api/admin/appearance", headers=self.headers, data={
            "logo": (io.BytesIO(image_bytes), "logo.png"),
            "background": (io.BytesIO(image_bytes), "background.png"),
        }, content_type="multipart/form-data")
        self.assertEqual(branding.status_code, 200, branding.get_json())
        self.assertTrue(self.client.get("/api/branding").get_json()["logo_available"])
        logo = self.client.get("/api/branding/logo")
        self.assertEqual(logo.data, image_bytes)
        logo.close()

        avatar = self.client.post("/api/avatar", headers=self.headers,
                                  data={"photo": (io.BytesIO(image_bytes), "profile.png")},
                                  content_type="multipart/form-data")
        self.assertEqual(avatar.status_code, 200, avatar.get_json())
        profile_image = self.client.get("/api/avatar", headers=self.headers)
        self.assertEqual(profile_image.data, image_bytes)
        profile_image.close()
        self.assertEqual(self.client.delete("/api/avatar", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/api/avatar", headers=self.headers).status_code, 404)

    def test_ui_integrity_manifest_detects_changed_asset(self):
        source = Path(__file__).resolve().parents[1] / "src" / "static"
        copied = self.root / "static"
        shutil.copytree(source, copied)
        verify_assets(copied)
        (copied / "app.js").write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "failed its integrity check"):
            verify_assets(copied)

    def test_compact_sidebar_keeps_accessible_icon_targets(self):
        root = Path(__file__).resolve().parents[1] / "src" / "static"
        markup = (root / "index.html").read_text(encoding="utf-8")
        styles = (root / "styles.css").read_text(encoding="utf-8")
        self.assertIn('aria-label="Sample workflow"', markup)
        self.assertIn('title="Sheet validation"', markup)
        self.assertIn("@media (max-width: 900px)", styles)
        self.assertIn("min-height: 42px", styles)
        self.assertIn("flex: 0 0 24px", styles)
        self.assertIn(".sample-workspace.dock-right", styles)
        self.assertIn("Resize sample details", (root / "app.js").read_text(encoding="utf-8"))

    def test_desktop_uses_pywebview_private_default_without_private_mode_kwargs(self):
        class ClosedEvent:
            def __iadd__(self, callback):
                return self

        window = SimpleNamespace(events=SimpleNamespace(closed=ClosedEvent()))
        webview = SimpleNamespace(
            create_window=Mock(return_value=window),
            start=Mock(),
        )
        service = Mock(port=45678)
        with (
            patch.dict(sys.modules, {"webview": webview}),
            patch("src.desktop.verify_assets"),
            patch("src.desktop.data_directory", return_value=self.root),
            patch("src.desktop.logging.basicConfig"),
            patch("src.desktop.create_app"),
            patch("src.desktop.start_scheduler", return_value=(Mock(), Mock())),
            patch("src.desktop.LocalService", return_value=service),
        ):
            desktop_main()

        self.assertNotIn("private_mode", webview.create_window.call_args.kwargs)
        self.assertNotIn("private_mode", webview.start.call_args.kwargs)
        webview.start.assert_called_once_with(debug=False, http_server=False)

    def test_batch_range_registration_and_duplicate_protection(self):
        response = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Product A", "batch": "B0241 -> B0243", "sample_date": "2026-01-02",
            "stage": "Finished", "sample_type": "Final",
        })
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(response.get_json()["created"], 3)
        duplicate = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Product A", "batch": "B0241", "sample_date": "2026-01-02",
            "stage": "Finished", "sample_type": "Final",
        })
        self.assertEqual(duplicate.status_code, 409)
        invalid_range = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Product A", "batch": "B01 -> C03", "sample_date": "2026-01-02",
        })
        self.assertEqual(invalid_range.status_code, 400)
        samples = self.client.get("/api/samples?limit=10", headers=self.headers).get_json()["items"]
        self.assertEqual([x["batch"] for x in reversed(samples)], ["B0241", "B0242", "B0243"])

    def test_status_rules_history_and_dashboard_aggregates(self):
        created = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Product B", "batch": "B-1", "sample_date": "2026-01-03",
        }).get_json()
        sample_id = created["ids"][0]
        transitions = self.client.get("/api/workflow", headers=self.headers).get_json()["config"]["transitions"]
        oos_action = next(action for action in transitions if action["to_status"] == "OOS")
        missing_comment = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                           json={"status": "OOS", "transition_id": oos_action["id"]})
        self.assertEqual(missing_comment.status_code, 400)
        changed = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                   json={"status": "OOS", "comment": "Out of specification",
                                         "transition_id": oos_action["id"]})
        self.assertEqual(changed.status_code, 200)
        history = self.client.get(f"/api/samples/{sample_id}/history", headers=self.headers).get_json()["items"]
        self.assertEqual(history[0]["details"]["status"], "OOS")
        dashboard = self.client.get("/api/dashboard", headers=self.headers).get_json()
        self.assertEqual(dashboard["counts"]["OOS"], 1)
        self.assertEqual(len(dashboard["recent"]), 1)

    def test_admin_workflow_configuration_controls_registration_and_actions(self):
        config = {
            "stages": ["Quality control"],
            "sample_types": ["Initial"],
            "subtypes": {"Initial": ["Line A"]},
            "custom_columns": [{
                "key": "department", "label": "Department", "type": "text",
                "options": [], "required": True, "show_in_table": True,
            }],
            "transitions": [{
                "from_status": "Registered", "to_status": "Pending", "label": "Send for review",
                "permission": "samples.status", "requires_comment": True,
            }],
        }
        saved = self.client.put("/api/admin/workflow/config", headers=self.headers, json=config)
        self.assertEqual(saved.status_code, 200, saved.get_json())
        self.assertEqual(self.client.get("/api/workflow", headers=self.headers).get_json()["config"]["stages"],
                         ["Quality control"])
        duplicate_names = self.client.put("/api/admin/workflow/config", headers=self.headers,
                                          json=config | {"stages": ["Same", "Same"]})
        self.assertEqual(duplicate_names.status_code, 400)

        invalid_sample = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Configured product", "batch": "C-0", "sample_date": "2026-01-03",
            "stage": "Unknown", "sample_type": "Initial", "custom_fields": {"department": "QC"},
        })
        self.assertEqual(invalid_sample.status_code, 400)
        missing_required = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Configured product", "batch": "C-1", "sample_date": "2026-01-03",
            "stage": "Quality control", "sample_type": "Initial", "type_detail": "Line A",
        })
        self.assertEqual(missing_required.status_code, 400)
        created = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Configured product", "batch": "C-2", "sample_date": "2026-01-03",
            "stage": "Quality control", "sample_type": "Initial", "type_detail": "Line A",
            "custom_fields": {"department": "QC"},
        })
        sample_id = created.get_json()["ids"][0]
        denied = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                  json={"status": "Pending", "comment": "Review"})
        self.assertEqual(denied.status_code, 400)
        no_comment = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                      json={"status": "Pending", "transition_id": 1})
        self.assertEqual(no_comment.status_code, 400)
        action = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                  json={"status": "Pending", "transition_id": 1, "comment": "Review"})
        self.assertEqual(action.status_code, 200, action.get_json())
        filtered = self.client.get("/api/samples?status=Pending&status=Registered", headers=self.headers)
        self.assertEqual([sample["id"] for sample in filtered.get_json()["items"]], [sample_id])
        blocked_bulk = self.client.post("/api/samples/bulk", headers=self.headers,
                                        json={"ids": [sample_id], "action": "status", "status": "Reviewed"})
        self.assertEqual(blocked_bulk.status_code, 400)
        audit = self.client.get("/api/audit?action=sample_status_changed&actor=Administrator",
                                headers=self.headers).get_json()
        self.assertEqual(audit["items"][0]["entity_id"], str(sample_id))

    def test_sample_edit_and_attachment_replacement(self):
        created = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Product D", "batch": "D-1", "sample_date": "2026-01-03",
            "custom_fields": {"Line": "L2"},
        }).get_json()
        sample_id = created["ids"][0]
        updated = self.client.patch(f"/api/samples/{sample_id}", headers=self.headers,
                                    json={"comment": "Reviewed", "stage": "Packing",
                                          "custom_fields": {"Line": "L3", "Shift": "B"}})
        self.assertEqual(updated.status_code, 200)
        details = self.client.get(f"/api/samples/{sample_id}", headers=self.headers).get_json()["sample"]
        self.assertEqual((details["comment"], details["stage"]), ("Reviewed", "Packing"))
        self.assertEqual(details["custom_fields"], {"Line": "L3", "Shift": "B"})
        upload = self.client.post(
            f"/api/files/coa/{sample_id}", headers=self.headers,
            data={"file": (io.BytesIO(b"first"), "coa.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201)
        file_id = self.client.get(f"/api/files/coa/{sample_id}", headers=self.headers).get_json()["items"][0]["id"]
        replaced = self.client.put(
            f"/api/files/{file_id}", headers=self.headers,
            data={"file": (io.BytesIO(b"replacement"), "coa-new.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(replaced.status_code, 200)
        downloaded = self.client.get(f"/api/files/download/{file_id}", headers=self.headers)
        self.assertEqual(downloaded.data, b"replacement")
        downloaded.close()

    def test_logout_only_ends_current_window_session(self):
        second = self.app.test_client()
        login = second.post("/api/login", json={"username": "admin", "password": self.admin_password}).get_json()
        second_headers = {"Authorization": f"Bearer {login['token']}"}
        self.assertEqual(self.client.post("/api/logout", headers=self.headers).status_code, 200)
        self.assertEqual(second.get("/api/me", headers=second_headers).status_code, 200)

    def test_concurrent_registrations_share_database_and_revision(self):
        def register(number):
            client = self.app.test_client()
            return client.post("/api/samples", headers=self.headers, json={
                "product": f"Concurrent {number}", "batch": f"B{number:04d}",
                "sample_date": "2026-01-04", "sample_type": "Initial",
            }).status_code

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(register, range(32)))
        self.assertEqual(results, [201] * 32)
        listing = self.client.get("/api/samples?limit=100", headers=self.headers).get_json()
        self.assertEqual(listing["total"], 32)
        self.assertGreater(self.client.get("/api/poll", headers=self.headers).get_json()["revision"], 0)

    def test_five_local_services_share_live_data_and_revisions(self):
        services = []
        def request_json(service, path, payload=None, token=None):
            headers = {"Content-Type": "application/json"} if payload is not None else {}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            request = urllib.request.Request(
                f"http://127.0.0.1:{service.port}{path}",
                data=json.dumps(payload).encode() if payload is not None else None,
                headers=headers,
            )
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.loads(response.read())

        try:
            services.extend(LocalService(self.app) for _ in range(5))
            self.assertEqual(len({service.port for service in services}), 5)
            for service in services:
                with urllib.request.urlopen(f"http://127.0.0.1:{service.port}/api/health", timeout=3) as response:
                    self.assertEqual(response.status, 200)
                    response.read()
            tokens = [
                request_json(service, "/api/login", {
                    "username": "admin", "password": self.admin_password,
                })["token"]
                for service in services
            ]
            initial_revisions = [
                request_json(service, "/api/poll", token=token)["revision"]
                for service, token in zip(services, tokens)
            ]

            def register(number):
                result = request_json(services[number], "/api/samples", {
                    "product": f"Shared session {number}", "batch": f"SH-{number}",
                    "sample_date": "2026-01-07",
                }, tokens[number])
                return result["created"]

            with ThreadPoolExecutor(max_workers=5) as pool:
                self.assertEqual(list(pool.map(register, range(5))), [1] * 5)
            for service, token, initial in zip(services, tokens, initial_revisions):
                latest = request_json(service, "/api/poll", token=token)
                self.assertGreater(latest["revision"], initial)
                dashboard = request_json(service, "/api/dashboard", token=token)
                self.assertEqual(dashboard["total"], 5)
        finally:
            for service in services:
                service.close()

    def test_sample_and_validation_previews_support_tables_and_pdf(self):
        created = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Preview product", "batch": "P-1", "sample_date": "2026-01-03",
        }).get_json()
        sample_id = created["ids"][0]
        for kind, filename, content in (
            ("coa", "coa.csv", b"Item,Value\nA,1\n"),
            ("coa", "broken.xlsx", b"not a workbook"),
            ("chart", "chart.pdf", b"%PDF-1.4\npreview\n%%EOF"),
        ):
            uploaded = self.client.post(
                f"/api/files/{kind}/{sample_id}", headers=self.headers,
                data={"file": (io.BytesIO(content), filename)}, content_type="multipart/form-data",
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.get_json())
        sample_files = [
            *self.client.get(f"/api/files/coa/{sample_id}", headers=self.headers).get_json()["items"],
            *self.client.get(f"/api/files/chart/{sample_id}", headers=self.headers).get_json()["items"],
        ]
        spreadsheet_id = next(item["id"] for item in sample_files if item["filename"] == "coa.csv")
        malformed_id = next(item["id"] for item in sample_files if item["filename"] == "broken.xlsx")
        pdf_id = next(item["id"] for item in sample_files if item["filename"] == "chart.pdf")
        table = self.client.get(f"/api/files/preview/{spreadsheet_id}", headers=self.headers)
        self.assertEqual(table.status_code, 200)
        self.assertEqual(table.get_json()["headers"], ["Item", "Value"])
        self.assertEqual(table.get_json()["rows"], [["A", "1"]])
        self.assertEqual(self.client.get(
            f"/api/files/preview/{malformed_id}", headers=self.headers
        ).status_code, 415)
        pdf = self.client.get(f"/api/files/preview/{pdf_id}", headers=self.headers)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        pdf.close()

        product = self.client.post("/api/validation/products", headers=self.headers,
                                   json={"name": "Preview validation"}).get_json()
        for filename, content in (
            ("validation.csv", b"Check,Result\nPotency,Pass\n"),
            ("broken.xlsx", b"not a workbook"),
            ("validation.pdf", b"%PDF-1.4\nvalidation\n%%EOF"),
        ):
            uploaded = self.client.post(
                f"/api/validation/products/{product['id']}/files", headers=self.headers,
                data={"files": (io.BytesIO(content), filename)}, content_type="multipart/form-data",
            )
            self.assertEqual(uploaded.status_code, 201, uploaded.get_json())
        validation_files = self.client.get(
            f"/api/validation/products/{product['id']}/files", headers=self.headers
        ).get_json()["items"]
        validation_csv = next(item["id"] for item in validation_files if item["filename"] == "validation.csv")
        validation_malformed = next(item["id"] for item in validation_files if item["filename"] == "broken.xlsx")
        validation_pdf = next(item["id"] for item in validation_files if item["filename"] == "validation.pdf")
        table = self.client.get(f"/api/validation/files/{validation_csv}/preview", headers=self.headers)
        self.assertEqual(table.status_code, 200)
        self.assertEqual(table.get_json()["rows"], [["Potency", "Pass"]])
        self.assertEqual(self.client.get(
            f"/api/validation/files/{validation_malformed}/preview", headers=self.headers
        ).status_code, 415)
        pdf = self.client.get(f"/api/validation/files/{validation_pdf}/preview", headers=self.headers)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf.mimetype, "application/pdf")
        pdf.close()

    def test_preview_endpoints_require_download_permissions(self):
        created = self.client.post("/api/samples", headers=self.headers, json={
            "product": "Restricted preview", "batch": "RP-1", "sample_date": "2026-01-03",
        }).get_json()
        self.client.post(
            f"/api/files/coa/{created['ids'][0]}", headers=self.headers,
            data={"file": (io.BytesIO(b"A,B\n1,2\n"), "restricted.csv")},
            content_type="multipart/form-data",
        )
        file_id = self.client.get(
            f"/api/files/coa/{created['ids'][0]}", headers=self.headers
        ).get_json()["items"][0]["id"]
        product = self.client.post("/api/validation/products", headers=self.headers,
                                   json={"name": "Restricted validation"}).get_json()
        self.client.post(
            f"/api/validation/products/{product['id']}/files", headers=self.headers,
            data={"files": (io.BytesIO(b"A,B\n1,2\n"), "restricted.csv")},
            content_type="multipart/form-data",
        )
        validation_file = self.client.get(
            f"/api/validation/products/{product['id']}/files", headers=self.headers
        ).get_json()["items"][0]["id"]

        created_user = self.client.post("/api/admin/users", headers=self.headers, json={
            "username": "previewonly", "display_name": "Preview User",
            "password": "Temporary123!", "role": "Analyst",
        })
        self.assertEqual(created_user.status_code, 201, created_user.get_json())
        user_id = created_user.get_json()["id"]
        self.assertEqual(self.client.patch(
            f"/api/admin/users/{user_id}", headers=self.headers,
            json={"overrides": {"files.download": False, "validation.download": False}},
        ).status_code, 200)
        user = self.app.test_client()
        login = user.post("/api/login", json={"username": "previewonly", "password": "Temporary123!"})
        token = login.get_json()["token"]
        user_headers = {"Authorization": f"Bearer {token}"}
        self.assertEqual(user.post("/api/password", headers=user_headers, json={
            "old_password": "Temporary123!", "new_password": "PreviewSecure123!",
        }).status_code, 200)
        login = user.post("/api/login", json={"username": "previewonly", "password": "PreviewSecure123!"})
        user_headers = {"Authorization": f"Bearer {login.get_json()['token']}"}
        self.assertEqual(user.get(f"/api/files/preview/{file_id}", headers=user_headers).status_code, 403)
        self.assertEqual(user.get(
            f"/api/validation/files/{validation_file}/preview", headers=user_headers
        ).status_code, 403)

    def test_report_template_renders_with_optional_workspace_logo(self):
        logo_buffer = io.BytesIO()
        Image.new("RGB", (48, 24), color=(18, 37, 63)).save(logo_buffer, format="PNG")
        appearance = self.client.post(
            "/api/admin/appearance", headers=self.headers,
            data={"logo": (io.BytesIO(logo_buffer.getvalue()), "workspace.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(appearance.status_code, 200, appearance.get_json())
        template = self.client.post("/api/reports/templates", headers=self.headers, json={
            "name": "QA report",
            "config": {
                "title": "Quality report", "header": "Quality Control",
                "footer": "Internal use", "paper_size": "A4",
                "orientation": "portrait", "columns": ["product", "batch"],
                "include_logo": True,
            },
        })
        self.assertEqual(template.status_code, 200, template.get_json())
        template_id = self.client.get("/api/reports/templates", headers=self.headers).get_json()["items"][0]["id"]
        report = self.client.post("/api/reports/pdf", headers=self.headers,
                                  json={"template_id": template_id})
        self.assertEqual(report.status_code, 200)
        self.assertEqual(report.mimetype, "application/pdf")
        self.assertTrue(report.data.startswith(b"%PDF"))
        report.close()

    def test_validation_files_and_permissions(self):
        product = self.client.post("/api/validation/products", headers=self.headers,
                                   json={"name": "Product C"}).get_json()
        upload = self.client.post(
            f"/api/validation/products/{product['id']}/files", headers=self.headers,
            data={"files": (io.BytesIO(b"validation data"), "check.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201, upload.get_json())
        searched = self.client.get("/api/validation/products?q=check.csv", headers=self.headers).get_json()
        self.assertEqual([item["name"] for item in searched["items"]], ["Product C"])
        listing = self.client.get(f"/api/validation/products/{product['id']}/files", headers=self.headers).get_json()
        self.assertEqual(listing["items"][0]["filename"], "check.csv")
        downloaded = self.client.get(f"/api/validation/files/{listing['items'][0]['id']}", headers=self.headers)
        self.assertEqual(downloaded.data, b"validation data")
        downloaded.close()

    def test_permission_overrides_and_chat_unread_state(self):
        created = self.client.post("/api/admin/users", headers=self.headers, json={
            "username": "analyst01", "display_name": "Analyst One",
            "password": "Temporary123!", "role": "Analyst",
        })
        self.assertEqual(created.status_code, 201, created.get_json())
        user_id = created.get_json()["id"]
        analyst = self.app.test_client()
        login = analyst.post("/api/login", json={"username": "analyst01", "password": "Temporary123!"})
        analyst_token = login.get_json()["token"]
        changed = analyst.post("/api/password", headers={"Authorization": f"Bearer {analyst_token}"}, json={
            "old_password": "Temporary123!", "new_password": "AnalystSecure123!",
        })
        self.assertEqual(changed.status_code, 200)
        login = analyst.post("/api/login", json={"username": "analyst01", "password": "AnalystSecure123!"})
        analyst_headers = {"Authorization": f"Bearer {login.get_json()['token']}"}
        denied = analyst.post("/api/samples", headers=analyst_headers, json={
            "product": "Restricted", "batch": "R-1", "sample_date": "2026-01-06",
        })
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.patch(f"/api/admin/users/{user_id}", headers=self.headers,
                                          json={"overrides": {"samples.create": True}}).status_code, 200)
        created_sample = analyst.post("/api/samples", headers=analyst_headers, json={
            "product": "Allowed", "batch": "A-1", "sample_date": "2026-01-06",
        })
        self.assertEqual(created_sample.status_code, 201)
        self.assertEqual(self.client.post("/api/chat/messages", headers=self.headers,
                                          json={"body": "Hello team", "recipient": "general"}).status_code, 201)
        unread = analyst.get("/api/chat/unread", headers=analyst_headers).get_json()
        self.assertEqual(unread["general"], 1)
        self.assertEqual(analyst.post("/api/chat/read", headers=analyst_headers,
                                      json={"room": "general"}).status_code, 200)
        self.assertEqual(analyst.get("/api/chat/unread", headers=analyst_headers).get_json()["count"], 0)

    def test_backups_contain_consistent_database_and_uploads(self):
        product = self.client.post("/api/validation/products", headers=self.headers,
                                   json={"name": "Backup product"}).get_json()
        self.client.post(
            f"/api/validation/products/{product['id']}/files", headers=self.headers,
            data={"files": (io.BytesIO(b"backup me"), "backup.csv")},
            content_type="multipart/form-data",
        )
        result = self.client.post("/api/admin/backups", headers=self.headers, json={})
        self.assertEqual(result.status_code, 201, result.get_json())
        backup = self.root / "uploads" / "backups" / result.get_json()["name"]
        import zipfile
        with zipfile.ZipFile(backup) as archive:
            self.assertIn("database.sqlite", archive.namelist())
            self.assertTrue(any(name.endswith(".csv") for name in archive.namelist()))

    def test_backup_restore_replaces_database_and_invalidates_sessions(self):
        self.client.post("/api/samples", headers=self.headers, json={
            "product": "Snapshot product", "batch": "S-1", "sample_date": "2026-01-08",
        })
        created = self.client.post("/api/admin/backups", headers=self.headers, json={}).get_json()
        backup = self.root / "uploads" / "backups" / created["name"]
        self.client.post("/api/samples", headers=self.headers, json={
            "product": "Later product", "batch": "L-1", "sample_date": "2026-01-09",
        })
        with backup.open("rb") as stream:
            restored = self.client.post(
                "/api/admin/backups/restore", headers=self.headers,
                data={"file": (stream, backup.name)}, content_type="multipart/form-data",
            )
        self.assertEqual(restored.status_code, 200, restored.get_json())
        self.assertEqual(self.client.get("/api/me", headers=self.headers).status_code, 401)
        login = self.client.post("/api/login", json={"username": "admin", "password": self.admin_password})
        token = login.get_json()["token"]
        dashboard = self.client.get("/api/dashboard", headers={"Authorization": f"Bearer {token}"}).get_json()
        self.assertEqual(dashboard["total"], 1)

    def test_factory_reset_requires_phrase_and_password_then_reseeds_admin(self):
        self.client.post("/api/samples", headers=self.headers, json={
            "product": "Reset me", "batch": "X-1", "sample_date": "2026-01-08",
        })
        denied = self.client.post("/api/admin/factory-reset", headers=self.headers,
                                  json={"confirmation": "DELETE ALL DATA", "password": "wrong"})
        self.assertEqual(denied.status_code, 400)
        reset = self.client.post("/api/admin/factory-reset", headers=self.headers,
                                 json={"confirmation": "DELETE ALL DATA", "password": self.admin_password})
        self.assertEqual(reset.status_code, 200, reset.get_json())
        login = self.client.post("/api/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(login.status_code, 200)
        token = login.get_json()["token"]
        self.client.post("/api/password", headers={"Authorization": f"Bearer {token}"}, json={
            "old_password": "admin123", "new_password": self.admin_password,
        })
        login = self.client.post("/api/login", json={"username": "admin", "password": self.admin_password})
        token = login.get_json()["token"]
        dashboard = self.client.get("/api/dashboard", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(dashboard.get_json()["total"], 0)

    def test_large_dashboard_uses_aggregates_and_small_recent_window(self):
        db = connect(self.root / "workflow.sqlite3")
        now = utc_now()
        try:
            admin_id = db.execute("SELECT id FROM users WHERE username='admin'").fetchone()[0]
            with transaction(db):
                db.executemany(
                    """INSERT INTO samples(product,batch,sample_date,status,creator_id,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    ((f"Load {i % 20}", f"B{i:06d}", "2026-01-05", "Registered", admin_id, now, now)
                     for i in range(20000)),
                )
        finally:
            db.close()
        started = time.monotonic()
        response = self.client.get("/api/dashboard", headers=self.headers)
        elapsed = time.monotonic() - started
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["total"], 20000)
        self.assertEqual(data["counts"]["Registered"], 20000)
        self.assertEqual(len(data["recent"]), 8)
        self.assertLess(elapsed, 2.0, f"20k-sample dashboard took {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
