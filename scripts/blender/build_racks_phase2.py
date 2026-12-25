"""Phase 2 full rack build, .blend validation, and Cycles CPU preview/thumbnail runner.

Run inside Blender 5.3.1 headless:
    "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background --python scripts/blender/build_racks_phase2.py -- [--thumbs] [--previews <dir>]
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_rack
import common as C
import validate_blend


def _parse_args() -> tuple[bool, Path | None]:
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    render_thumbs = "--thumbs" in args
    preview_dir: Path | None = None
    if "--previews" in args:
        idx = args.index("--previews")
        if idx + 1 < len(args):
            preview_dir = Path(args[idx + 1])
    return render_thumbs, preview_dir


def validate_all_rack_blends() -> None:
    errors: list[str] = []
    for spec in build_rack.RACK_SPECS:
        rel = f"assets/source/blender/racks/{spec.asset_key}.blend"
        errs = validate_blend.check_file(rel)
        if errs:
            errors.extend(errs)
        else:
            print(f"OK  {rel}")
    if errors:
        for e in errors:
            print("ERR", e)
        sys.exit(1)
    print(f"Validated {len(build_rack.RACK_SPECS)} rack .blend files: PASS")


def render_showcase_previews(out_dir: Path) -> None:
    """Render Cycles CPU inspection previews for key Phase 2 rack specs."""
    out_dir.mkdir(parents=True, exist_ok=True)
    # 1. 47U 800x1200 flagship front-45 (door open showing cable ducts + comb fingers + 47U rails + slim L-brackets)
    bpy.ops.wm.open_mainfile(filepath=str(C.SRC_BLEND_DIR / "racks/rack_47u_800x1200.blend"))
    C.setup_studio_render(1024, 900, samples=16, bg_rgb=(0.13, 0.16, 0.21))
    C.add_three_point_lights((0.0, 1.02, 0.0), 2.4)
    fd = bpy.data.objects.get("HINGE_DOOR_FRONT")
    if fd:
        fd.rotation_euler = (0.0, 0.0, -math.radians(82))
    C.render_view(out_dir / "rack_47u_800x1200_open_front.png", (1.95, 1.38, 3.25), (0.0, 1.00, 0.05), lens=38.0)

    # Rear-45 showing +200mm rear chamber, dual 0U PDU mounts & rear horizontal cable bars
    rl = bpy.data.objects.get("HINGE_DOOR_REAR_L")
    rr = bpy.data.objects.get("HINGE_DOOR_REAR_R")
    if rl:
        rl.rotation_euler = (0.0, 0.0, math.radians(85))
    if rr:
        rr.rotation_euler = (0.0, 0.0, -math.radians(85))
    C.render_view(out_dir / "rack_47u_800x1200_rear_chamber.png", (-1.85, 1.55, -3.25), (0.0, 1.02, -0.25), lens=38.0)

    # 2. 42U Open Frame 600x800 45-deg view
    bpy.ops.wm.open_mainfile(filepath=str(C.SRC_BLEND_DIR / "racks/rack_42u_open_frame.blend"))
    C.setup_studio_render(1024, 900, samples=16, bg_rgb=(0.13, 0.16, 0.21))
    C.add_three_point_lights((0.0, 0.90, 0.0), 2.1)
    C.render_view(out_dir / "rack_42u_open_frame_45.png", (1.75, 1.25, 2.75), (0.0, 0.90, 0.0), lens=40.0)


def main() -> None:
    render_thumbs, preview_dir = _parse_args()
    build_rack.build_all_racks(export=True, render_thumbs=render_thumbs)
    validate_all_rack_blends()
    if preview_dir is not None:
        render_showcase_previews(preview_dir)
    print("=== Phase 2 Full 7-Rack Build Complete ===")


if __name__ == "__main__":
    main()
