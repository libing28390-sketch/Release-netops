"""Render multi-angle EEVEE verification screenshots into the blender-builder artifact dir.

Renders:
  1. rack_42u_front_45.png      — Rack 42U 600x1000 closed + open doors view
  2. rack_42u_rear_45.png       — Rear split doors, 0U A/B PDUs, roof fans
  3. rack_42u_casters_rails.png — Close-up of casters (-0.108m), U1 bottom (Y=0), punched EIA-310 rails
  4. c9300_front_45.png         — C9300-24P with NM-8X mounted in SUBSLOT_1
  5. c9300_rear_stackwise.png   — C9300 rear StackWise, dual PSU C14 inlets, 3 fans
  6. h3c_s6850_front.png        — Full front of H3C S6850-56HF
  7. h3c_s6850_port_macro.png   — Macro verifying EQUAL-WIDTH SFP28 ports 9..28 (zero pinching!)
  8. h3c_s6850_rear.png         — Rear PSU 1/2 + 5 fans
  9. c9407r_empty_45.png        — Empty 10U C9407R chassis showing real recessed cavity & guides
 10. c9407r_assembled_front.png — C9407R assembled with all 7 FRUs + 4 PSUs mounted at exact anchors
 11. c9407r_assembled_rear.png  — C9407R rear 8-fan tray
 12. rack_with_heroes.png       — Rack 42U open door showing C9407R + H3C S6850 + C9300 mounted!
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

OUT_DIR = Path(r"C:\Users\Administrator\.gemini\antigravity\brain\48087bfe-1bb3-49e0-90c4-6a18a87ceebd")
SRC = C.SRC_BLEND_DIR


def _append_asset(blend_rel: str, name_prefix: str, target_parent: bpy.types.Object | None = None,
                  gltf_loc: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> bpy.types.Object:
    path = str(SRC / blend_rel)
    with bpy.data.libraries.load(path, link=False) as (data_from, data_to):
        data_to.objects = list(data_from.objects)
    root = None
    for obj in data_to.objects:
        if obj is None:
            continue
        bpy.context.scene.collection.objects.link(obj)
        obj.name = f"{name_prefix}_{obj.name}"
        if obj.parent is None:
            root = obj
    if root is not None:
        root.location = C.bl_pos(*gltf_loc)
        if target_parent is not None:
            root.parent = target_parent
    return root


def render_rack_views() -> None:
    bpy.ops.wm.open_mainfile(filepath=str(SRC / "racks/rack_42u_600x1000.blend"))
    C.setup_studio_render(1024, 900, samples=16, bg_rgb=(0.13, 0.16, 0.21))
    C.add_three_point_lights((0.0, 0.90, 0.0), 2.1)
    # Full uncropped front & rear/top views showing roof fans, open hinged split doors, 0U PDUs & casters!
    fd = bpy.data.objects.get("HINGE_DOOR_FRONT")
    if fd:
        fd.rotation_euler = (0.0, 0.0, -math.radians(65))
    C.render_view(OUT_DIR / "rack_42u_front_45.png", (1.85, 1.35, 3.05), (0.0, 0.90, 0.0), lens=38.0)

    # Full uncropped rear/top 45 showing open split doors, ROT_FAN_ROOF_1/2, and 0U A/B PDUs!
    rl = bpy.data.objects.get("HINGE_DOOR_REAR_L")
    rr = bpy.data.objects.get("HINGE_DOOR_REAR_R")
    if rl:
        rl.rotation_euler = (0.0, 0.0, math.radians(78))
    if rr:
        rr.rotation_euler = (0.0, 0.0, -math.radians(78))
    C.render_view(OUT_DIR / "rack_42u_full_rear_top.png", (-1.85, 2.35, -3.00), (0.0, 0.96, -0.05), lens=38.0)

    # Low close-up of casters at -0.108m + U1 bottom + punched EIA-310 holes + UV ruler
    C.render_view(OUT_DIR / "rack_42u_casters_rails.png", (0.28, 0.14, 1.05), (-0.18, 0.06, 0.42), lens=50.0)

    # Rack with Hero devices mounted!
    _append_asset("network/switches/cisco_catalyst_9407r_chassis_10u.blend", "HERO_C9407R",
                  gltf_loc=(0.0, 12 * C.U_M, 0.0))  # center Y = 12U (slots ~U8..U17)
    # Assemble FRUs onto hero C9407R!
    for slot_num, fru_file in [
        (1, "fru_cisco_c9400_lc48ux.blend"), (2, "fru_cisco_c9400_lc48s.blend"),
        (3, "fru_cisco_c9400_sup.blend"), (4, "fru_cisco_c9400_sup.blend"),
        (5, "fru_cisco_c9400_lc48s.blend"), (6, "fru_cisco_c9400_blank.blend"),
        (7, "fru_cisco_c9400_lc36cq.blend"),
    ]:
        anc = bpy.data.objects.get(f"HERO_C9407R_SLOT_{slot_num:02d}_ANCHOR")
        if anc:
            _append_asset(f"network/fru/{fru_file}", f"H_S{slot_num}", target_parent=anc)
    for pi in range(1, 5):
        anc = bpy.data.objects.get(f"HERO_C9407R_PSU_{pi}_ANCHOR")
        if anc:
            _append_asset("network/fru/fru_cisco_c9400_psu.blend", f"H_P{pi}", target_parent=anc)

    _append_asset("network/switches/h3c_s6850_family.blend", "HERO_S6850", gltf_loc=(0.0, 26.5 * C.U_M, 0.0))
    _append_asset("network/switches/cisco_catalyst_9300_24p.blend", "HERO_C9300", gltf_loc=(0.0, 24.5 * C.U_M, 0.0))
    sub = bpy.data.objects.get("HERO_C9300_SUBSLOT_1_ANCHOR")
    if sub:
        _append_asset("network/fru/fru_cisco_nm8x.blend", "H_NM8X", target_parent=sub)
    if fd:
        fd.rotation_euler = (0.0, 0.0, -math.radians(105))
    C.render_view(OUT_DIR / "rack_with_heroes.png", (0.72, 0.96, 1.55), (0.0, 0.85, 0.36), lens=42.0)


def render_c9300_views() -> None:
    bpy.ops.wm.open_mainfile(filepath=str(SRC / "network/switches/cisco_catalyst_9300_24p.blend"))
    sub = bpy.data.objects.get("SUBSLOT_1_ANCHOR")
    if sub:
        _append_asset("network/fru/fru_cisco_nm8x.blend", "NM8X", target_parent=sub)
    C.setup_studio_render(1280, 480, samples=20, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, 0.43), 0.55)
    C.render_view(OUT_DIR / "c9300_front_45.png", (0.18, 0.09, 1.02), (0.0, 0.0, 0.42), lens=46.0)
    # Fully framed rear showing BOTH PSU 1 & PSU 2, StackWise ports, 3 fans, MGMT RJ45
    C.add_three_point_lights((0.0, 0.0, -0.04), 0.65)
    C.render_view(OUT_DIR / "c9300_rear_stackwise.png", (0.0, 0.05, -0.78), (0.0, 0.0, -0.04), lens=46.0)

    # C9300-24P + fru_cisco_nm_blank mounted in SUBSLOT_1_ANCHOR
    bpy.ops.wm.open_mainfile(filepath=str(SRC / "network/switches/cisco_catalyst_9300_24p.blend"))
    sub = bpy.data.objects.get("SUBSLOT_1_ANCHOR")
    if sub:
        _append_asset("network/fru/fru_cisco_nm_blank.blend", "NMBLANK", target_parent=sub)
    C.setup_studio_render(1280, 440, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, 0.43), 0.55)
    C.render_view(OUT_DIR / "c9300_with_nm_blank.png", (0.14, 0.05, 1.02), (0.02, 0.0, 0.43), lens=48.0)


def render_s6850_views() -> None:
    bpy.ops.wm.open_mainfile(filepath=str(SRC / "network/switches/h3c_s6850_family.blend"))
    C.setup_studio_render(1280, 420, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, 0.43), 0.55)
    C.render_view(OUT_DIR / "h3c_s6850_front.png", (0.0, 0.015, 0.96), (0.0, 0.0, 0.43), ortho_scale=0.50)
    # Tight macro directly across bank seam (ports 11-12, 13-14, 23-24, 25-26) verifying EQUAL WIDTH!
    C.setup_studio_render(1280, 440, samples=20, bg_rgb=(0.16, 0.19, 0.24))
    C.add_three_point_lights((-0.075, 0.0, 0.435), 0.30)
    C.render_view(OUT_DIR / "h3c_s6850_port_macro.png", (-0.075, 0.008, 0.62), (-0.075, 0.0, 0.435), ortho_scale=0.22)
    C.setup_studio_render(1280, 420, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, -0.04), 0.55)
    C.render_view(OUT_DIR / "h3c_s6850_rear.png", (0.0, 0.04, -0.68), (0.0, 0.0, -0.04), lens=50.0)


def render_c9407r_views() -> None:
    # 1. Empty 10U chassis
    bpy.ops.wm.open_mainfile(filepath=str(SRC / "network/switches/cisco_catalyst_9407r_chassis_10u.blend"))
    C.setup_studio_render(1024, 820, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, 0.42), 0.72)
    C.render_view(OUT_DIR / "c9407r_empty_45.png", (0.48, 0.28, 1.18), (0.0, 0.0, 0.36), lens=48.0)

    # 2. Assembled with all 7 FRUs + 4 PSUs mounted at exact SLOT_* / PSU_* anchors
    for slot_num, fru_file in [
        (1, "fru_cisco_c9400_lc48ux.blend"), (2, "fru_cisco_c9400_lc48s.blend"),
        (3, "fru_cisco_c9400_sup.blend"), (4, "fru_cisco_c9400_sup.blend"),
        (5, "fru_cisco_c9400_lc48s.blend"), (6, "fru_cisco_c9400_blank.blend"),
        (7, "fru_cisco_c9400_lc36cq.blend"),
    ]:
        anc = bpy.data.objects.get(f"SLOT_{slot_num:02d}_ANCHOR")
        if anc:
            _append_asset(f"network/fru/{fru_file}", f"S{slot_num}", target_parent=anc)
    for pi in range(1, 5):
        anc = bpy.data.objects.get(f"PSU_{pi}_ANCHOR")
        if anc:
            _append_asset("network/fru/fru_cisco_c9400_psu.blend", f"P{pi}", target_parent=anc)
    C.render_view(OUT_DIR / "c9407r_assembled_front.png", (0.28, 0.12, 1.18), (0.0, 0.0, 0.42), lens=50.0)
    C.add_three_point_lights((0.0, 0.0, 0.0), 0.72)
    C.render_view(OUT_DIR / "c9407r_assembled_rear.png", (-0.36, 0.20, -0.78), (0.0, 0.0, 0.0), lens=48.0)


def render_hero_thumbnails() -> None:
    """Render spec §11.1 {front,rear,thumb} PNGs for all 4 hero assets."""
    tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
    specs = [
        ("rack_42u_600x1000", "racks/rack_42u_600x1000.blend", (0.0, 0.908, 0.0), (0.60, 2.03, 1.01)),
        ("cisco_catalyst_9300_24p", "network/switches/cisco_catalyst_9300_24p.blend", (0.0, 0.0, 0.21), (0.483, 0.044, 0.49)),
        ("h3c_s6850_family", "network/switches/h3c_s6850_family.blend", (0.0, 0.0, 0.20), (0.483, 0.044, 0.505)),
        ("cisco_catalyst_9407r_chassis_10u", "network/switches/cisco_catalyst_9407r_chassis_10u.blend", (0.0, 0.0, 0.22), (0.483, 0.444, 0.446)),
    ]
    for key, rel, center, dims in specs:
        bpy.ops.wm.open_mainfile(filepath=str(SRC / rel))
        if key == "cisco_catalyst_9407r_chassis_10u":
            # Keep empty chassis thumbnail honest, OR render clean empty chassis!
            pass
        C.render_asset_thumbnails_png(key, center, dims, tmp_dir, include_rear=True)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    render_rack_views()
    render_c9300_views()
    render_s6850_views()
    render_c9407r_views()
    render_hero_thumbnails()
    print(f"Rendered all verification PNGs and thumbnails to {OUT_DIR}")


if __name__ == "__main__":
    main()
