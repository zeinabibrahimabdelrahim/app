import sys
import tempfile
from src.desktop import main


if __name__ == "__main__":
    if "--smoke-test" in sys.argv:
        from pathlib import Path
        from src.api import create_app
        from src.protection import verify_assets

        verify_assets(Path(__file__).resolve().parent / "src" / "static")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            app = create_app(root / "smoke.sqlite3", root)
            app.config["TESTING"] = True
            client = app.test_client()
            assert client.get("/").status_code == 200
            assert client.get("/static/app.js").status_code == 200
            login = client.post("/api/login", json={"username": "admin", "password": "admin123"})
            assert login.status_code == 200, login.get_json()
            first_headers = {"Authorization": f"Bearer {login.get_json()['token']}"}
            changed = client.post("/api/password", headers=first_headers, json={
                "old_password": "admin123", "new_password": "SmokeSecure123!",
            })
            assert changed.status_code == 200, changed.get_json()
            login = client.post("/api/login", json={"username": "admin", "password": "SmokeSecure123!"})
            assert login.status_code == 200, login.get_json()
            headers = {"Authorization": f"Bearer {login.get_json()['token']}"}
            created = client.post("/api/samples", headers=headers, json={
                "product": "Smoke product", "batch": "S-001", "sample_date": "2026-01-01",
            })
            assert created.status_code == 201, created.get_json()
            report = client.post("/api/reports/pdf", headers=headers, json={})
            assert report.status_code == 200 and report.data.startswith(b"%PDF")
        print("PACKAGED_SMOKE_OK")
    else:
        main()
