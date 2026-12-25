"""Convert Blender rendered PNG thumbnails to optimized WebP under public/assets/3d/thumbnails/.

Run with the repo venv Python (Pillow 12.3.0):
    .venv/Scripts/python.exe scripts/blender/convert_thumbs_webp.py
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
TMP_DIR = REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
OUT_DIR = REPO_ROOT / "public" / "assets" / "3d" / "thumbnails"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not TMP_DIR.exists():
        print(f"No PNG thumbnails found in {TMP_DIR}")
        return
    converted = 0
    for png in sorted(TMP_DIR.glob("*.png")):
        img = Image.open(png)
        is_thumb = png.stem.endswith("_thumb")
        mode = "RGB" if is_thumb else "RGBA"
        img = img.convert(mode)
        out = OUT_DIR / f"{png.stem}.webp"
        img.save(out, format="WEBP", quality=84 if is_thumb else 88, method=6)
        print(f"Wrote {out.relative_to(REPO_ROOT)} ({out.stat().st_size / 1024:.1f} KiB)")
        converted += 1
    print(f"Converted {converted} thumbnails to WebP.")


if __name__ == "__main__":
    main()
