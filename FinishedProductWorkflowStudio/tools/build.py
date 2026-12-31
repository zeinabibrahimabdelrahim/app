from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def create_icon(path: Path) -> None:
    size = 256
    image = Image.new("RGBA", (size, size), (17, 29, 50, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((14, 14, 242, 242), radius=52, fill=(232, 251, 248, 255))
    try:
        font = ImageFont.truetype("arialbd.ttf", 90)
    except OSError:
        font = ImageFont.load_default(size=90)
    draw.text((39, 73), "FP", font=font, fill=(8, 124, 113, 255), stroke_width=0)
    draw.rounded_rectangle((157, 73, 213, 183), radius=18, fill=(240, 174, 73, 255))
    image.save(path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def main() -> None:
    subprocess.run([sys.executable, str(ROOT / "tools" / "seal.py")], cwd=ROOT, check=True)
    icon = ROOT / "tools" / "app.ico"
    create_icon(icon)
    command = [
        sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm", "--onefile",
        "--windowed", "--name", "FinishedProductWorkflowStudio-2.0.1",
        "--icon", str(icon), "--version-file", str(ROOT / "tools" / "version_info.txt"),
        "--add-data", f"{ROOT / 'src' / 'static'};src/static",
        "--hidden-import", "webview.platforms.edgechromium",
        "--collect-data", "webview",
        str(ROOT / "run.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    print(f"Built {ROOT / 'dist' / 'FinishedProductWorkflowStudio-2.0.1.exe'}")


if __name__ == "__main__":
    main()
