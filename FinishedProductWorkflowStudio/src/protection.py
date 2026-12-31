import hashlib
import json
from pathlib import Path

APP_NAME = "Finished Product Workflow Studio"
APP_VERSION = "2.0.1"
COPYRIGHT_NOTICE = "© Abdo - All rights reserved."
LICENSE_NOTICE = "Proprietary software. Use, copying, or distribution without permission is prohibited."


def verify_assets(static_directory: str | Path) -> None:
    from .integrity import FILES, MANIFEST_DIGEST

    canonical = json.dumps(FILES, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if hashlib.sha256(canonical).hexdigest() != MANIFEST_DIGEST:
        raise RuntimeError("The application integrity manifest has been changed")
    root = Path(static_directory)
    for relative, expected in FILES.items():
        path = root / relative
        try:
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            raise RuntimeError(f"Application asset is missing: {relative}") from exc
        if actual != expected:
            raise RuntimeError(f"Application asset failed its integrity check: {relative}")
