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
        self.assertEqual(about["version"], "2.0.1")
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
        invalid = self.client.put("/api/preferences", headers=self.headers, json={
            "sample_columns": ["not-a-column"],
        })
        self.assertEqual(invalid.status_code, 400)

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
        missing_comment = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                           json={"status": "OOS"})
        self.assertEqual(missing_comment.status_code, 400)
        changed = self.client.post(f"/api/samples/{sample_id}/status", headers=self.headers,
                                   json={"status": "OOS", "comment": "Out of specification"})
        self.assertEqual(changed.status_code, 200)
        history = self.client.get(f"/api/samples/{sample_id}/history", headers=self.headers).get_json()["items"]
        self.assertEqual(history[0]["details"]["status"], "OOS")
        dashboard = self.client.get("/api/dashboard", headers=self.headers).get_json()
        self.assertEqual(dashboard["counts"]["OOS"], 1)
        self.assertEqual(len(dashboard["recent"]), 1)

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

    def test_validation_files_and_permissions(self):
        product = self.client.post("/api/validation/products", headers=self.headers,
                                   json={"name": "Product C"}).get_json()
        upload = self.client.post(
            f"/api/validation/products/{product['id']}/files", headers=self.headers,
            data={"files": (io.BytesIO(b"validation data"), "check.csv")},
            content_type="multipart/form-data",
        )
        self.assertEqual(upload.status_code, 201, upload.get_json())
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
