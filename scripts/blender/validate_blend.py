"""Blender source .blend gate checker (spec §11.2 #1).

Checks all v3.1 .blend files:
  - metric scale_length == 1.0
  - unique top-level NEXORA_ASSET_ROOT
  - zero duplicate object names (especially PORT_LED_*, STATUS_LED_*, SLOT_*_ANCHOR, POWER_INLET_*)
  - every mesh has TEXCOORD_0 UV layer & material
  - zero unapplied non-unit scale on exported objects
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGETS = [
    "assets/source/blender/racks/rack_42u_600x1000.blend",
    "assets/source/blender/network/switches/cisco_catalyst_9300_24p.blend",
    "assets/source/blender/network/switches/h3c_s6850_family.blend",
    "assets/source/blender/network/switches/cisco_catalyst_9407r_chassis_10u.blend",
    "assets/source/blender/network/fru/fru_cisco_nm8x.blend",
    "assets/source/blender/network/fru/fru_cisco_nm_blank.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_sup.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_lc48ux.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_lc48s.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_lc36cq.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_blank.blend",
    "assets/source/blender/network/fru/fru_cisco_c9400_psu.blend",
]


def check_file(rel: str) -> list[str]:
    path = REPO_ROOT / rel
    if not path.exists():
        return [f"{rel}: MISSING"]
    bpy.ops.wm.open_mainfile(filepath=str(path))
    errors: list[str] = []
    scene = bpy.context.scene
    if scene.unit_settings.system != "METRIC" or abs(scene.unit_settings.scale_length - 1.0) > 1e-6:
        errors.append(f"{rel}: unit_settings must be METRIC 1.0")
    roots = [o for o in bpy.data.objects if o.parent is None]
    if len(roots) != 1 or roots[0].name != "NEXORA_ASSET_ROOT":
        errors.append(f"{rel}: expected single root NEXORA_ASSET_ROOT, got {[r.name for r in roots]}")
    seen: set[str] = set()
    for o in bpy.data.objects:
        if o.name in seen:
            errors.append(f"{rel}: duplicate object name {o.name}")
        seen.add(o.name)
        if len(o.name) > 4 and o.name[-4] == "." and o.name[-3:].isdigit():
            errors.append(f"{rel}: Blender numeric suffix on {o.name}")
        if any(abs(s - 1.0) > 1e-4 for s in o.scale):
            errors.append(f"{rel}: unapplied scale on {o.name}: {tuple(o.scale)}")
        if o.type == "MESH":
            if len(o.data.uv_layers) == 0:
                errors.append(f"{rel}: mesh {o.name} missing TEXCOORD_0 UV layer")
            if len(o.data.materials) == 0:
                errors.append(f"{rel}: mesh {o.name} missing material")
    return errors


def main() -> None:
    all_errors: list[str] = []
    for rel in TARGETS:
        errs = check_file(rel)
        if errs:
            all_errors.extend(errs)
        else:
            print(f"OK  {rel}")
    if all_errors:
        for e in all_errors:
            print("ERR", e)
        sys.exit(1)
    print(f"Validated {len(TARGETS)} v3.1 .blend files: PASS")


if __name__ == "__main__":
    main()
