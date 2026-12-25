"""Phase 0 shared Blender library generator under assets/source/blender/lib/.

Builds 5 reusable .blend library files:
  1. pbr_materials.blend
  2. connectors.blend
  3. fasteners_and_fans.blend
  4. cabinet_parts.blend
  5. facility_parts.blend
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C


def build_pbr_materials_lib() -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    # Create labeled showcase swatches so the .blend opens nicely & holds every material
    for idx, (k, mat) in enumerate(pal.items()):
        col = idx % 5
        row = idx // 5
        C.add_box(f"GEO_SWATCH_{k.upper()}", 0.08, 0.04, 0.015,
                  (col - 2) * 0.10, (row - 1.5) * 0.06, 0.0, mat, parent=root, bevel=0.002)
    C.set_scene_extras({"nexoraAssetSpec": "3.1", "libraryRole": "pbr_materials"})
    out = C.save_blend("lib/pbr_materials.blend")
    print(f"Saved {out}")


def build_connectors_lib() -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    shield_bm, cav_bm, resin_bm, gold_bm = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    specs = [
        ("rj45", -0.10, 0.014, 0.0115),
        ("sfp28", -0.055, 0.0112, 0.0078),
        ("qsfp28", -0.01, 0.0182, 0.0082),
        ("c14", 0.04, 0.028, 0.019),
        ("stack", 0.088, 0.032, 0.014),
        ("usb", 0.125, 0.013, 0.0065),
    ]
    for kind, x, w, h in specs:
        C.add_connector_to_bm(shield_bm, cav_bm, resin_bm, gold_bm, kind, x, 0.0, 0.0, w, h, depth=0.010, facing="+Z")
    C._finalize_bm_obj("GEO_CONNECTORS_SHIELD", shield_bm, pal["port_shield"], root, bevel_w=0.0003, bevel_segs=1)
    C._finalize_bm_obj("GEO_CONNECTORS_CAVITY", cav_bm, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_CONNECTORS_RESIN", resin_bm, pal["polymer_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_CONNECTORS_GOLD", gold_bm, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    # 2x6 ganged RJ45 bank specimen
    s2, c2, r2, g2 = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    for col in range(6):
        for row_s in (1, -1):
            C.add_connector_to_bm(s2, c2, r2, g2, "rj45", (col - 2.5) * 0.015, -0.04 + row_s * 0.0068, 0.0,
                                  0.0134, 0.0112, depth=0.009, latch_top=(row_s < 0), facing="+Z")
    C._finalize_bm_obj("GEO_RJ45_2X6_SHIELD", s2, pal["port_shield"], root, bevel_w=0.0002, bevel_segs=1)
    C._finalize_bm_obj("GEO_RJ45_2X6_CAVITY", c2, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_RJ45_2X6_RESIN", r2, pal["polymer_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_RJ45_2X6_GOLD", g2, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    C.set_scene_extras({"nexoraAssetSpec": "3.1", "libraryRole": "connectors"})
    out = C.save_blend("lib/connectors.blend")
    print(f"Saved {out}")


def build_fasteners_and_fans_lib() -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    sm, ss = bmesh.new(), bmesh.new()
    C.add_screw(sm, ss, -0.08, 0.0, 0.0, radius=0.0055, facing="+Z")  # M6 rack screw
    C.add_screw(sm, ss, -0.055, 0.0, 0.0, radius=0.0028, facing="+Z")  # Torx T15
    C._finalize_bm_obj("GEO_FASTENERS_METAL", sm, pal["galv_steel"], root, bevel_w=0.0002, bevel_segs=1)
    C._finalize_bm_obj("GEO_FASTENERS_SLOTS", ss, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    # Pivot ejector latch
    C.add_box("GEO_EJECTOR_LEVER", 0.008, 0.036, 0.012, -0.025, 0.0, 0.006, pal["cisco_accent"], parent=root, bevel=0.001)
    C.add_box("GEO_EJECTOR_BRACKET", 0.010, 0.042, 0.008, -0.025, 0.0, 0.0, pal["polymer_dark"], parent=root, bevel=0.0008)
    # 7-blade axial fan (80mm) with concentric guard
    C.add_fan_to_objects("ROT_FAN_LIB_80MM", 0.055, 0.0, 0.0, 0.038, "Z",
                         pal["polymer_dark"], pal["galv_steel"], pal["port_shield"], pal["cavity_dark"],
                         parent=root, blades=7, with_guard=True)
    C.set_scene_extras({"nexoraAssetSpec": "3.1", "libraryRole": "fasteners_and_fans"})
    out = C.save_blend("lib/fasteners_and_fans.blend")
    print(f"Saved {out}")


def build_cabinet_parts_lib() -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    # Heavy-duty swivel caster (bottom at Y=0)
    C.add_box("GEO_CASTER_PLATE", 0.064, 0.008, 0.064, -0.12, 0.082, 0.0, pal["galv_steel"], parent=root, bevel=0.001)
    C.add_box("GEO_CASTER_FORK", 0.044, 0.056, 0.032, -0.12, 0.050, 0.0, pal["rack_side"], parent=root, bevel=0.001)
    C.add_cylinder("GEO_CASTER_WHEEL", 0.028, 0.024, -0.12, 0.028, 0.0, "X", pal["polymer_dark"], parent=root, segments=20, bevel=0.002)
    C.add_cylinder("GEO_CASTER_AXLE", 0.008, 0.048, -0.12, 0.028, 0.0, "X", pal["port_shield"], parent=root, segments=12)
    # Leveling foot
    C.add_cylinder("GEO_LEVEL_FOOT_PAD", 0.024, 0.014, -0.04, 0.007, 0.0, "Y", pal["polymer_dark"], parent=root, segments=16, bevel=0.002)
    C.add_cylinder("GEO_LEVEL_FOOT_STEM", 0.007, 0.070, -0.04, 0.046, 0.0, "Y", pal["galv_steel"], parent=root, segments=12)
    # Concealed hinge
    C.add_cylinder("GEO_HINGE_PIN", 0.005, 0.060, 0.02, 0.040, 0.0, "Y", pal["galv_steel"], parent=root, segments=12)
    C.add_box("GEO_HINGE_LEAF_A", 0.024, 0.050, 0.005, 0.032, 0.040, 0.0, pal["rack_side"], parent=root, bevel=0.0008)
    # Swing-handle door lock
    C.add_box("GEO_SWING_LOCK_BODY", 0.036, 0.140, 0.014, 0.09, 0.070, 0.0, pal["polymer_dark"], parent=root, bevel=0.002)
    C.add_box("GEO_SWING_LOCK_HANDLE", 0.020, 0.112, 0.010, 0.09, 0.070, 0.012, pal["galv_steel"], parent=root, bevel=0.002)
    # 0U PDU segment
    C.add_box("GEO_PDU_BODY", 0.046, 0.240, 0.044, 0.16, 0.120, 0.0, pal["rack_frame"], parent=root, bevel=0.002)
    C.add_box("GEO_PDU_STRIPE_A", 0.008, 0.230, 0.003, 0.180, 0.120, 0.023, pal["pdu_red"], parent=root, bevel=0.0)
    C.add_box("GEO_PDU_SCREEN", 0.030, 0.050, 0.003, 0.16, 0.160, 0.023, pal["screen_dark"], parent=root, bevel=0.0)
    # Brush strip
    C.add_box("GEO_BRUSH_FRAME", 0.18, 0.010, 0.045, 0.0, 0.14, 0.0, pal["rack_side"], parent=root, bevel=0.001)
    C.add_box("GEO_BRUSH_BRISTLES", 0.16, 0.006, 0.022, 0.0, 0.145, 0.0, pal["cavity_dark"], parent=root, bevel=0.0)
    C.set_scene_extras({"nexoraAssetSpec": "3.1", "libraryRole": "cabinet_parts"})
    out = C.save_blend("lib/cabinet_parts.blend")
    print(f"Saved {out}")


def build_facility_parts_lib() -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    # Industrial HMI frame
    C.add_box("GEO_HMI_BEZEL", 0.24, 0.16, 0.018, -0.16, 0.10, 0.0, pal["polymer_dark"], parent=root, bevel=0.004)
    C.add_box("GEO_HMI_SCREEN", 0.20, 0.12, 0.004, -0.16, 0.10, 0.010, pal["screen_dark"], parent=root, bevel=0.0)
    # Pressure gauge
    C.add_cylinder("GEO_GAUGE_BODY", 0.035, 0.022, 0.02, 0.12, 0.0, "Z", pal["galv_steel"], parent=root, segments=20, bevel=0.002)
    C.add_cylinder("GEO_GAUGE_FACE", 0.029, 0.004, 0.02, 0.12, 0.011, "Z", pal["h3c_face"], parent=root, segments=20)
    # MCCB Breaker
    C.add_box("GEO_MCCB_BODY", 0.075, 0.110, 0.055, 0.12, 0.10, 0.0, pal["polymer_dark"], parent=root, bevel=0.002)
    C.add_box("GEO_MCCB_TOGGLE", 0.022, 0.036, 0.020, 0.12, 0.10, 0.035, pal["pdu_red"], parent=root, bevel=0.002)
    # Emergency stop mushroom button
    C.add_cylinder("GEO_ESTOP_COLLAR", 0.038, 0.012, 0.22, 0.12, 0.0, "Z", pal["amber_accent"], parent=root, segments=20, bevel=0.002)
    C.add_cylinder("GEO_ESTOP_BTN", 0.026, 0.018, 0.22, 0.12, 0.016, "Z", pal["pdu_red"], parent=root, segments=20, bevel=0.004)
    # Tin-plated copper busbar
    C.add_box("GEO_BUSBAR_COPPER", 0.28, 0.030, 0.008, 0.0, 0.02, 0.0, pal["gold"], parent=root, bevel=0.001)
    # Bumper corner
    C.add_box("GEO_BUMPER_CORNER", 0.045, 0.12, 0.045, -0.32, 0.06, 0.0, pal["amber_accent"], parent=root, bevel=0.004)
    C.set_scene_extras({"nexoraAssetSpec": "3.1", "libraryRole": "facility_parts"})
    out = C.save_blend("lib/facility_parts.blend")
    print(f"Saved {out}")


def main() -> None:
    build_pbr_materials_lib()
    build_connectors_lib()
    build_fasteners_and_fans_lib()
    build_cabinet_parts_lib()
    build_facility_parts_lib()
    print("Phase 0 shared Blender library complete.")


if __name__ == "__main__":
    main()
