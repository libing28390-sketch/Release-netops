"""Build Phase 2 mechanical, cable-management, and ops/environment rack accessories
(docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §6.2, §2.2, §2.3, §4.4, §11).

All 20 registry accessory assets:
  Blanks & shelves (7):
    - generic_blank_1u   : 1U vented quick-release blank panel (front_rail)
    - rack__1u__3        : 1U solid tool-less steel blank panel (front_rail)
    - rack__2u           : 2U solid ribbed blank panel (front_rail)
    - rack__4u           : 4U vented perforated blank panel (front_rail)
    - rack__1u__4        : 1U fixed heavy-duty shelf w/ half-width dual-tray divider (front_rail)
    - rack__2u__2        : 2U reinforced heavy-duty fixed shelf (front_rail)
    - rack__1u__5        : 1U sliding ball-bearing drawer shelf w/ DRAWER_SHELF (front_rail)
  Cable management (6):
    - generic_cable_manager_1u : 1U horizontal slotted duct cable manager (front_rail)
    - rack__1u_d         : 1U 5-ring D-ring horizontal cable manager (front_rail)
    - rack__1u           : 1U finger-duct comb horizontal cable manager (front_rail)
    - rack__1u__2        : 1U brush pass-through panel (front_rail)
    - rack__unknown      : 0U vertical cable channel — Left (anchor_origin)
    - rack__unknown__2   : 0U vertical cable channel — Right (anchor_origin)
  Ops & environment (7):
    - rack__1u_lcd_kvm   : 1U sliding LCD KVM w/ DRAWER_TRAY + HINGE_LCD + HMI_SCREEN_LCD (front_rail)
    - rack__1u_kvm       : 1U 16-port IP KVM switch (front_rail)
    - rack__unknown__3   : 0U temp/humidity sensor w/ HMI_SCREEN_TEMP (anchor_origin)
    - rack__unknown__4   : 0U water-leak rope controller (anchor_origin)
    - rack__unknown__5   : 0U cabinet door magnetic sensor (anchor_origin)
    - rack__unknown__6   : 0U roof 4-fan cooling unit w/ ROT_FAN_01..04 (anchor_origin)
    - rack__unknown__7   : 1U rear-rail grounding copper busbar (rear_rail)

IMPORTANT:
  - NEVER call bpy.ops.wm.read_factory_settings().
  - Uses Cycles CPU for thumbnail & preview renders (headless EEVEE hangs on dual-GPU Windows).
  - Exports LOD0 + LOD1 + LOD2 to both assets/build/glb/ and public/assets/3d/.
  - Saves source .blend under assets/source/blender/accessories/.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

RAIL_Z = C.RAIL_FACE_Z  # 0.420m
EAR_W_TOTAL = C.EAR_OUTER_W  # 0.4826m
HOLE_X = C.HOLE_SPACING_X * 0.5  # 0.2325m
BODY_W = 0.440  # Standard 19" inner body width
TMP_THUMB_DIR = C.SRC_BLEND_DIR / "_thumbs_tmp"


def u_height(u: int) -> float:
    return u * C.U_M - 0.0009


def _extra_materials(pal: dict[str, bpy.types.Material]) -> dict[str, bpy.types.Material]:
    """Accessory-specific materials (all within readable sRGB luma #1B222C..#DCE2E8 and metallic roughness >= 0.24)."""
    pal = dict(pal)
    pal["copper_bar"] = C.make_solid_pbr(
        "MAT_COPPER_BUSBAR", (0.76, 0.34, 0.16, 1.0), metallic=0.90, roughness=0.28
    )
    pal["insulator_red"] = C.make_solid_pbr(
        "MAT_INSULATOR_RED", (0.58, 0.08, 0.08, 1.0), metallic=0.06, roughness=0.42
    )
    pal["sensor_body"] = C.make_solid_pbr(
        "MAT_SENSOR_WHITE", (0.64, 0.68, 0.72, 1.0), metallic=0.05, roughness=0.40
    )
    pal["leak_yellow"] = C.make_solid_pbr(
        "MAT_LEAK_YELLOW", (0.78, 0.58, 0.06, 1.0), metallic=0.08, roughness=0.42
    )
    pal["terminal_green"] = C.make_solid_pbr(
        "MAT_TERMINAL_GREEN", (0.06, 0.36, 0.16, 1.0), metallic=0.05, roughness=0.46
    )
    return pal


def _add_ear_screws(bm_metal: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh,
                    h: float, z_face: float, facing: str = "+Z") -> None:
    ys = [-h * 0.30, h * 0.30] if h < 0.06 else [-h * 0.38, h * 0.38]
    for s in (-1, 1):
        for sy in ys:
            C.add_screw(bm_metal, bm_cav, s * HOLE_X, sy, z_face, radius=0.0036, facing=facing)


def _add_hex_vent_quad(name: str, w: float, h: float, gx: float, gy: float, gz: float,
                       mat: bpy.types.Material, parent: bpy.types.Object, facing: str = "+Z") -> bpy.types.Object:
    bm = bmesh.new()
    hw, hh = w * 0.5, h * 0.5
    if facing == "+Z":
        vs = [bm.verts.new((-hw, 0.0, -hh)), bm.verts.new((+hw, 0.0, -hh)),
              bm.verts.new((+hw, 0.0, +hh)), bm.verts.new((-hw, 0.0, +hh))]
    else:
        vs = [bm.verts.new((+hw, 0.0, -hh)), bm.verts.new((-hw, 0.0, -hh)),
              bm.verts.new((-hw, 0.0, +hh)), bm.verts.new((+hw, 0.0, +hh))]
    f = bm.faces.new(vs)
    uv = bm.loops.layers.uv.verify()
    ux = max(1.0, w / 0.08)
    uy = max(1.0, h / 0.08)
    for lp, coords in zip(f.loops, [(0.0, 0.0), (ux, 0.0), (ux, uy), (0.0, uy)]):
        lp[uv].uv = coords
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    obj.location = C.bl_pos(gx, gy, gz)
    return obj


def _make_extras(
    asset_key: str,
    family: str,
    category: str,
    height_u: int,
    width_class: str,
    mount_ref: str,
    airflow: str,
    focus_center: tuple[float, float, float],
    focus_face: str = "front",
    focus_dist: float = 0.32,
) -> dict:
    rail_z = RAIL_Z if mount_ref in ("front_rail", "rear_rail", "center_full_depth") else 0.0
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": width_class,
        "dimensionsM": [0.4826, 0.04355, 0.02],  # overwritten by exact bbox in export_glb
        "mountReference": mount_ref,
        "railFaceZ": rail_z,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "ports": {"center": list(focus_center), "face": focus_face, "distanceM": focus_dist},
        },
    }


def _finalize_and_export(
    asset_key: str,
    extras: dict,
    lod_color: tuple[float, float, float, float],
    do_thumbs: bool = True,
) -> dict:
    C.set_scene_extras(extras)
    C.save_blend(f"accessories/{asset_key}.blend")
    paths, mn, mx, dims = C.export_glb(f"{asset_key}.glb")
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)

    if do_thumbs:
        C.render_asset_thumbnails_png(asset_key, center, tuple(dims), TMP_THUMB_DIR, include_rear=True)

    # Export exact-silhouette LOD1 & LOD2
    lod_extras = dict(extras)
    lod_extras["dimensionsM"] = dims
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD1", tuple(dims), center, lod_color, lod_extras)
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD2", tuple(dims), center, lod_color, lod_extras)
    return {"asset_key": asset_key, "dims": dims, "bbox_min": mn, "bbox_max": mx, "paths": [str(p) for p in paths]}


# ============================================================================
# GROUP A: BLANKS & SHELVES (7 assets)
# ============================================================================

def build_blank_panel(asset_key: str, height_u: int, vented: bool, family: str, do_thumbs: bool = True) -> dict:
    """Build 1U/2U/4U vented or solid blanking panel (front_rail, ear inner face Z=+0.420m)."""
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(height_u)
    plate_t = 0.0028
    flange_d = 0.011 + (height_u - 1) * 0.0015  # 11..15.5mm return flange into -Z
    z_front = RAIL_Z + plate_t

    bm_steel = bmesh.new()
    bm_trim = bmesh.new()
    bm_cav = bmesh.new()

    if vented:
        # Solid steel perimeter frame around recessed ventilated mesh bay(s)
        frame_border_y = 0.0075 if height_u == 1 else 0.014
        side_ear_w = 0.044
        inner_w = EAR_W_TOTAL - 2.0 * side_ear_w
        inner_h = h - 2.0 * frame_border_y
        # Top, bottom, left, right frame bars
        C.add_box_to_bm(bm_steel, EAR_W_TOTAL, frame_border_y, plate_t, 0.0, h * 0.5 - frame_border_y * 0.5, RAIL_Z + plate_t * 0.5)
        C.add_box_to_bm(bm_steel, EAR_W_TOTAL, frame_border_y, plate_t, 0.0, -h * 0.5 + frame_border_y * 0.5, RAIL_Z + plate_t * 0.5)
        for s in (-1, 1):
            C.add_box_to_bm(bm_steel, side_ear_w, inner_h, plate_t, s * (EAR_W_TOTAL * 0.5 - side_ear_w * 0.5), 0.0, RAIL_Z + plate_t * 0.5)
        if height_u >= 4:
            # Center vertical stiffening mullion
            C.add_box_to_bm(bm_steel, 0.018, inner_h, plate_t + 0.001, 0.0, 0.0, RAIL_Z + plate_t * 0.5)
            bay_w = (inner_w - 0.018) * 0.5
            for s in (-1, 1):
                bx = s * (0.009 + bay_w * 0.5)
                _add_hex_vent_quad(f"GEO_VENT_MESH_{'L' if s < 0 else 'R'}", bay_w + 0.004, inner_h + 0.004,
                                   bx, 0.0, RAIL_Z + 0.0010, pal["hex_mesh"], root, facing="+Z")
        else:
            _add_hex_vent_quad("GEO_VENT_MESH", inner_w + 0.004, inner_h + 0.004,
                               0.0, 0.0, RAIL_Z + 0.0010, pal["hex_mesh"], root, facing="+Z")
        # Dark recessed shadow backing just behind mesh
        C.add_box_to_bm(bm_cav, inner_w - 0.004, inner_h - 0.004, 0.0015, 0.0, 0.0, RAIL_Z - 0.0012)
    else:
        # Solid steel blanking plate for hot/cold aisle airflow seal
        C.add_box_to_bm(bm_steel, EAR_W_TOTAL, h, plate_t, 0.0, 0.0, RAIL_Z + plate_t * 0.5)
        # Subtle recessed horizontal stiffening ribs
        rib_ys = [0.0] if height_u == 1 else [-h * 0.22, h * 0.22]
        for ry in rib_ys:
            C.add_box_to_bm(bm_trim, 0.390, 0.004, 0.0018, 0.0, ry, z_front + 0.0008)

    # Top & bottom sheet-metal return stiffening flanges extending into -Z (from Z=+0.420m)
    for sy in (-1, 1):
        C.add_box_to_bm(bm_steel, BODY_W, 0.0022, flange_d, 0.0, sy * (h * 0.5 - 0.0011), RAIL_Z - flange_d * 0.5)

    # Quick-release polymer snap latches near left/right ears
    for s in (-1, 1):
        C.add_box_to_bm(bm_trim, 0.009, min(0.022, h * 0.52), 0.0045, s * 0.214, 0.0, z_front + 0.0018)

    _add_ear_screws(bm_steel, bm_cav, h, z_front + 0.0005, facing="+Z")

    C._finalize_bm_obj("GEO_BLANK_PANEL", bm_steel, pal["rack_frame"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_LATCHES_TRIM", bm_trim, pal["polymer_dark"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITY_SCREWS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, family, "blank_panel", height_u, "full_19in", "front_rail",
        "front_to_back" if vented else "none",
        (0.0, 0.0, z_front), "front", 0.28,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


def build_fixed_shelf(asset_key: str, height_u: int, depth_m: float, dual_half_width: bool, family: str,
                      do_thumbs: bool = True) -> dict:
    """Build 1U (with half-width dual tray divider) or 2U heavy-duty reinforced fixed shelf (front_rail)."""
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(height_u)
    ear_t = 0.0032
    deck_t = 0.0028
    deck_y = -h * 0.5 + deck_t * 0.5 + 0.005
    rear_z = RAIL_Z - depth_m

    bm_steel = bmesh.new()
    bm_galv = bmesh.new()
    bm_cav = bmesh.new()

    # 19" front mounting ears (inner face strictly Z=+0.420m, outer width 0.4826m)
    ear_w = (EAR_W_TOTAL - BODY_W) * 0.5
    for s in (-1, 1):
        ex = s * (BODY_W * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_steel, ear_w, h, ear_t, ex, 0.0, RAIL_Z + ear_t * 0.5)
        # Side L-channel support walls extending back from front ears
        wall_h = h - 0.002
        C.add_box_to_bm(bm_steel, 0.0032, wall_h, depth_m, s * (BODY_W * 0.5 - 0.0016), 0.0, RAIL_Z - depth_m * 0.5)
        # Top stiffening return lip on side wall
        C.add_box_to_bm(bm_steel, 0.014, 0.0026, depth_m - 0.012, s * (BODY_W * 0.5 - 0.008), h * 0.5 - 0.0013, RAIL_Z - depth_m * 0.5)
        if height_u >= 2:
            # Heavy-duty gusset ribs & rear adjustable mounting wings
            C.add_box_to_bm(bm_galv, ear_w, h - 0.006, 0.003, ex, 0.0, rear_z + 0.018)
            for gz_rib in (RAIL_Z - 0.14, RAIL_Z - 0.30, RAIL_Z - 0.44):
                C.add_box_to_bm(bm_steel, 0.016, h * 0.65, 0.003, s * (BODY_W * 0.5 - 0.009), -h * 0.14, gz_rib)

    # Front lip (flush at Z=+0.420..+0.4232m) and rear anti-slide stop lip
    lip_h = 0.014 if height_u == 1 else 0.020
    C.add_box_to_bm(bm_steel, BODY_W, lip_h, ear_t, 0.0, -h * 0.5 + lip_h * 0.5, RAIL_Z + ear_t * 0.5)
    C.add_box_to_bm(bm_steel, BODY_W, lip_h + 0.004, 0.003, 0.0, -h * 0.5 + (lip_h + 0.004) * 0.5, rear_z + 0.0015)

    # Slotted ventilated tray deck (build real transverse solid bars with open ventilation slots!)
    n_ribs = 12 if height_u == 1 else 15
    usable_d = depth_m - 0.036
    pitch = usable_d / n_ribs
    bar_d = pitch * 0.56
    # Front & rear solid deck aprons
    C.add_box_to_bm(bm_steel, BODY_W - 0.004, deck_t, 0.022, 0.0, deck_y, RAIL_Z - 0.011)
    C.add_box_to_bm(bm_steel, BODY_W - 0.004, deck_t, 0.022, 0.0, deck_y, rear_z + 0.011)
    for i in range(n_ribs):
        rz = RAIL_Z - 0.022 - (i + 0.5) * pitch
        C.add_box_to_bm(bm_steel, BODY_W - 0.006, deck_t, bar_d, 0.0, deck_y, rz)
    # Longitudinal under-deck stiffening beams
    for bx in (-0.115, 0.0, 0.115):
        C.add_box_to_bm(bm_galv, 0.012, 0.005, depth_m - 0.024, bx, deck_y - 0.0025, RAIL_Z - depth_m * 0.5)

    # Half-width dual-tray center divider + bay alignment guides (x = ±0.110m bays for <=0.215m half-width devices)
    if dual_half_width:
        C.add_box_to_bm(bm_galv, 0.004, 0.018, depth_m - 0.028, 0.0, deck_y + 0.010, RAIL_Z - depth_m * 0.5)
        for s in (-1, 1):
            # Half-width bay side stop rail (outer width 0.215m -> inner guide at ±0.216m)
            C.add_box_to_bm(bm_galv, 0.006, 0.006, depth_m - 0.04, s * 0.110, deck_y + 0.003, RAIL_Z - depth_m * 0.5)

    _add_ear_screws(bm_galv, bm_cav, h, RAIL_Z + ear_t + 0.0006, facing="+Z")

    C._finalize_bm_obj("GEO_SHELF_BODY", bm_steel, pal["rack_frame"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_SHELF_HARDWARE", bm_galv, pal["galv_steel"], root, bevel_w=0.0005, bevel_segs=1, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, family, "shelf", height_u, "full_19in", "front_rail", "front_to_back",
        (0.0, 0.0, RAIL_Z), "front", 0.36,
    )
    return _finalize_and_export(asset_key, extras, (0.16, 0.18, 0.22, 1.0), do_thumbs=do_thumbs)


def build_sliding_shelf_1u(do_thumbs: bool = True) -> dict:
    """rack__1u__5: 1U sliding ball-bearing drawer shelf with movable DRAWER_SHELF."""
    asset_key = "rack__1u__5"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    depth_m = 0.500
    rear_z = RAIL_Z - depth_m

    bm_ears = bmesh.new()
    bm_rails = bmesh.new()
    bm_cav = bmesh.new()

    # Fixed 19" ears & outer telescopic ball-bearing slide rails
    ear_w = (EAR_W_TOTAL - BODY_W) * 0.5
    for s in (-1, 1):
        ex = s * (BODY_W * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_ears, ear_w, h, 0.0032, ex, 0.0, RAIL_Z + 0.0016)
        # Rear mounting ear
        C.add_box_to_bm(bm_rails, ear_w, h - 0.006, 0.003, ex, 0.0, rear_z + 0.014)
        # Outer telescopic rail channel
        C.add_box_to_bm(bm_rails, 0.011, 0.032, depth_m, s * (BODY_W * 0.5 - 0.0055), 0.0, RAIL_Z - depth_m * 0.5)
    _add_ear_screws(bm_rails, bm_cav, h, RAIL_Z + 0.0038, facing="+Z")

    C._finalize_bm_obj("GEO_RACK_EARS", bm_ears, pal["rack_frame"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_SLIDE_RAILS", bm_rails, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    # Movable DRAWER_SHELF node (slides along +Z)
    drawer = bpy.data.objects.new("DRAWER_SHELF", None)
    drawer.empty_display_type = "ARROWS"
    drawer.empty_display_size = 0.03
    drawer.parent = root
    drawer.location = C.bl_pos(0.0, 0.0, 0.0)
    drawer["component_type"] = "drawer"
    drawer["maxPullM"] = 0.36
    bpy.context.scene.collection.objects.link(drawer)

    tray_w = BODY_W - 0.026
    tray_d = depth_m - 0.018
    deck_y = -h * 0.5 + 0.004
    bm_tray = bmesh.new()
    bm_handle = bmesh.new()

    # Tray side walls, front lip, rear stop
    for s in (-1, 1):
        C.add_box_to_bm(bm_tray, 0.003, h - 0.008, tray_d, s * (tray_w * 0.5 - 0.0015), 0.0, RAIL_Z - tray_d * 0.5)
    C.add_box_to_bm(bm_tray, tray_w, h - 0.006, 0.0035, 0.0, 0.0, RAIL_Z + 0.0018)
    C.add_box_to_bm(bm_tray, tray_w, 0.016, 0.003, 0.0, deck_y + 0.008, RAIL_Z - tray_d + 0.0015)

    # Ventilated slotted tray floor
    n_ribs = 12
    pitch = (tray_d - 0.028) / n_ribs
    for i in range(n_ribs):
        rz = RAIL_Z - 0.014 - (i + 0.5) * pitch
        C.add_box_to_bm(bm_tray, tray_w - 0.006, 0.0026, pitch * 0.58, 0.0, deck_y, rz)

    # Front brushed aluminum pull handle (protrudes cleanly to Z = +0.436m <= 0.448m)
    C.add_box_to_bm(bm_handle, 0.160, 0.008, 0.005, 0.0, 0.0, RAIL_Z + 0.0135)
    for s in (-1, 1):
        C.add_box_to_bm(bm_handle, 0.008, 0.008, 0.011, s * 0.076, 0.0, RAIL_Z + 0.0075)

    C._finalize_bm_obj("GEO_DRAWER_TRAY", bm_tray, pal["rack_frame"], drawer, bevel_w=0.0007, bevel_segs=2, uv_scale=2.4)
    C._finalize_bm_obj("GEO_DRAWER_HANDLE", bm_handle, pal["port_shield"], drawer, bevel_w=0.0008, bevel_segs=2, uv_scale=3.0)

    extras = _make_extras(
        asset_key, "1U 滑轨抽拉托盘", "shelf", 1, "full_19in", "front_rail", "front_to_back",
        (0.0, 0.0, RAIL_Z + 0.012), "front", 0.36,
    )
    return _finalize_and_export(asset_key, extras, (0.16, 0.18, 0.22, 1.0), do_thumbs=do_thumbs)


# ============================================================================
# GROUP B: CABLE MANAGEMENT (6 assets)
# ============================================================================

def build_cable_manager_generic_1u(do_thumbs: bool = True) -> dict:
    """generic_cable_manager_1u: 1U horizontal slotted duct cable manager (front_rail)."""
    asset_key = "generic_cable_manager_1u"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    back_d = 0.056  # Rear support trough behind rail
    front_d = 0.025  # Front duct protruding to Z = +0.445m (strictly <= 0.448m!)

    bm_steel = bmesh.new()
    bm_pol = bmesh.new()
    bm_cav = bmesh.new()

    # 19" mounting bar at Z=+0.420m with 4 cable pass-through cutouts
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.009, 0.003, 0.0, h * 0.5 - 0.0045, RAIL_Z + 0.0015)
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.009, 0.003, 0.0, -h * 0.5 + 0.0045, RAIL_Z + 0.0015)
    for px in (-0.228, -0.105, 0.0, 0.105, 0.228):
        bw = 0.026 if abs(px) > 0.2 else 0.014
        C.add_box_to_bm(bm_steel, bw, h - 0.018, 0.003, px, 0.0, RAIL_Z + 0.0015)

    # Rear horizontal cable support tray behind rail (Z: +0.364..+0.420m)
    C.add_box_to_bm(bm_steel, BODY_W - 0.006, 0.0024, back_d, 0.0, -h * 0.5 + 0.0012, RAIL_Z - back_d * 0.5)
    for s in (-1, 1):
        C.add_box_to_bm(bm_steel, 0.0026, h - 0.006, back_d, s * (BODY_W * 0.5 - 0.004), 0.0, RAIL_Z - back_d * 0.5)

    # Front slotted polymer duct + snap-on front cover (Z: +0.4215..+0.445m)
    for i in range(10):
        fx = -0.184 + i * 0.041
        for sy in (-1, 1):
            C.add_box_to_bm(bm_pol, 0.012, 0.0045, front_d - 0.003, fx, sy * (h * 0.5 - 0.004), RAIL_Z + 0.003 + (front_d - 0.003) * 0.5)
    # Snap-on front duct cover
    C.add_box_to_bm(bm_pol, 0.424, h - 0.003, 0.0035, 0.0, 0.0, RAIL_Z + front_d - 0.00175)

    _add_ear_screws(bm_steel, bm_cav, h, RAIL_Z + 0.0036, facing="+Z")

    C._finalize_bm_obj("GEO_CM_BACKPLATE", bm_steel, pal["rack_frame"], root, bevel_w=0.0007, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_CM_DUCT_COVER", bm_pol, pal["polymer_dark"], root, bevel_w=0.0007, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "cable_manager_1u", "cable_manager", 1, "full_19in", "front_rail", "none",
        (0.0, 0.0, RAIL_Z + front_d), "front", 0.30,
    )
    return _finalize_and_export(asset_key, extras, (0.13, 0.15, 0.19, 1.0), do_thumbs=do_thumbs)


def build_cable_manager_dring_1u(do_thumbs: bool = True) -> dict:
    """rack__1u_d: 1U 5-ring D-ring horizontal cable manager (front_rail)."""
    asset_key = "rack__1u_d"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    ring_d = 0.022  # Protrudes cleanly to Z = +0.4452m (<= 0.448m)
    rear_d = 0.044  # Rear support tie bar

    bm_steel = bmesh.new()
    bm_rings = bmesh.new()
    bm_cav = bmesh.new()

    # 19" mounting bar with 4 rear pass-through slots
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.009, 0.0032, 0.0, h * 0.5 - 0.0045, RAIL_Z + 0.0016)
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.009, 0.0032, 0.0, -h * 0.5 + 0.0045, RAIL_Z + 0.0016)
    for px in (-0.228, -0.105, 0.0, 0.105, 0.228):
        bw = 0.026 if abs(px) > 0.2 else 0.014
        C.add_box_to_bm(bm_steel, bw, h - 0.018, 0.0032, px, 0.0, RAIL_Z + 0.0016)
    # Rear cable tie-bar bracket
    for s in (-1, 1):
        C.add_box_to_bm(bm_steel, 0.003, 0.014, rear_d, s * 0.214, 0.0, RAIL_Z - rear_d * 0.5)
    C.add_box_to_bm(bm_steel, 0.430, 0.012, 0.003, 0.0, 0.0, RAIL_Z - rear_d + 0.0015)

    # 5 authentic 3D D-rings with top cable-entry gap
    ring_xs = [-0.176, -0.088, 0.0, 0.088, 0.176]
    bar_t = 0.0042
    ring_h = h - 0.006
    for rx in ring_xs:
        # Bottom arm
        C.add_box_to_bm(bm_rings, 0.006, bar_t, ring_d, rx, -ring_h * 0.5 + bar_t * 0.5, RAIL_Z + 0.0032 + ring_d * 0.5)
        # Front vertical post
        C.add_box_to_bm(bm_rings, 0.006, ring_h, bar_t, rx, 0.0, RAIL_Z + 0.0032 + ring_d - bar_t * 0.5)
        # Top arm with 6mm cable-entry split gap near backplate
        C.add_box_to_bm(bm_rings, 0.006, bar_t, ring_d - 0.007, rx, ring_h * 0.5 - bar_t * 0.5, RAIL_Z + 0.0032 + 0.007 + (ring_d - 0.007) * 0.5)

    _add_ear_screws(bm_rings, bm_cav, h, RAIL_Z + 0.0038, facing="+Z")

    C._finalize_bm_obj("GEO_DRING_BACKPLATE", bm_steel, pal["rack_frame"], root, bevel_w=0.0007, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_DRINGS", bm_rings, pal["galv_steel"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=4.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "1U D型环水平理线架", "cable_manager", 1, "full_19in", "front_rail", "none",
        (0.0, 0.0, RAIL_Z + ring_d), "front", 0.30,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


def build_cable_manager_finger_1u(do_thumbs: bool = True) -> dict:
    """rack__1u: 1U finger-duct comb horizontal cable manager (front_rail)."""
    asset_key = "rack__1u"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    comb_d = 0.024  # Z = +0.420..+0.4455m (<= 0.448m)
    rear_d = 0.052

    bm_steel = bmesh.new()
    bm_comb = bmesh.new()
    bm_cav = bmesh.new()

    # 19" mounting spine with rear slot pass-throughs
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.008, 0.003, 0.0, h * 0.5 - 0.004, RAIL_Z + 0.0015)
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, 0.008, 0.003, 0.0, -h * 0.5 + 0.004, RAIL_Z + 0.0015)
    for px in (-0.228, -0.135, -0.045, 0.045, 0.135, 0.228):
        bw = 0.026 if abs(px) > 0.2 else 0.011
        C.add_box_to_bm(bm_steel, bw, h - 0.016, 0.003, px, 0.0, RAIL_Z + 0.0015)
    # Rear duct trough
    C.add_box_to_bm(bm_steel, BODY_W - 0.008, 0.0024, rear_d, 0.0, -h * 0.5 + 0.0012, RAIL_Z - rear_d * 0.5)

    # 12 pairs of molded polymer comb fingers (top & bottom rows) with rounded retention lips
    n_fingers = 12
    span = 0.404
    for i in range(n_fingers):
        fx = -span * 0.5 + (i + 0.5) * (span / n_fingers)
        for sy in (-1, 1):
            # Finger blade
            C.add_box_to_bm(bm_comb, 0.009, 0.0045, comb_d, fx, sy * (h * 0.5 - 0.0045), RAIL_Z + 0.003 + comb_d * 0.5)
            # Retention tip hook at front end of each finger
            C.add_box_to_bm(bm_comb, 0.013, 0.0065, 0.0035, fx, sy * (h * 0.5 - 0.0065), RAIL_Z + 0.003 + comb_d - 0.0018)

    _add_ear_screws(bm_steel, bm_cav, h, RAIL_Z + 0.0036, facing="+Z")

    C._finalize_bm_obj("GEO_COMB_BACKPLATE", bm_steel, pal["rack_frame"], root, bevel_w=0.0007, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_COMB_FINGERS", bm_comb, pal["polymer_dark"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=4.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "1U 手指型水平理线器", "cable_manager", 1, "full_19in", "front_rail", "none",
        (0.0, 0.0, RAIL_Z + comb_d), "front", 0.30,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


def build_brush_panel_1u(do_thumbs: bool = True) -> dict:
    """rack__1u__2: 1U brush pass-through panel (front_rail)."""
    asset_key = "rack__1u__2"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    plate_t = 0.0032
    rear_d = 0.018
    slot_w = 0.398
    slot_h = 0.025

    bm_steel = bmesh.new()
    bm_brush = bmesh.new()
    bm_cav = bmesh.new()

    # Perimeter steel frame around recessed brush aperture
    tb_h = (h - slot_h) * 0.5
    lr_w = (EAR_W_TOTAL - slot_w) * 0.5
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, tb_h, plate_t, 0.0, h * 0.5 - tb_h * 0.5, RAIL_Z + plate_t * 0.5)
    C.add_box_to_bm(bm_steel, EAR_W_TOTAL, tb_h, plate_t, 0.0, -h * 0.5 + tb_h * 0.5, RAIL_Z + plate_t * 0.5)
    for s in (-1, 1):
        C.add_box_to_bm(bm_steel, lr_w, slot_h, plate_t, s * (EAR_W_TOTAL * 0.5 - lr_w * 0.5), 0.0, RAIL_Z + plate_t * 0.5)
    # Rear brush retainer channel
    for sy in (-1, 1):
        C.add_box_to_bm(bm_steel, slot_w + 0.016, 0.003, rear_d, 0.0, sy * (slot_h * 0.5 + 0.0015), RAIL_Z - rear_d * 0.5)

    # Dense upper & lower nylon bristle rows meeting at center seam (real 3D ribbed bristle blocks)
    n_tufts = 44
    tuft_w = (slot_w - 0.004) / n_tufts
    for i in range(n_tufts):
        tx = -(slot_w - 0.004) * 0.5 + (i + 0.5) * tuft_w
        for sy in (-1, 1):
            C.add_box_to_bm(bm_brush, tuft_w * 0.72, slot_h * 0.48, 0.008, tx, sy * (slot_h * 0.25), RAIL_Z - 0.001)
    # Dark interior backing behind bristles
    C.add_box_to_bm(bm_cav, slot_w - 0.002, slot_h - 0.002, 0.002, 0.0, 0.0, RAIL_Z - 0.008)

    _add_ear_screws(bm_steel, bm_cav, h, RAIL_Z + plate_t + 0.0005, facing="+Z")

    C._finalize_bm_obj("GEO_BRUSH_FRAME", bm_steel, pal["rack_frame"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_BRUSH_BRISTLES", bm_brush, pal["polymer_dark"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_CAVITY_SCREWS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "1U 毛刷走线面板", "cable_manager", 1, "full_19in", "front_rail", "none",
        (0.0, 0.0, RAIL_Z + plate_t), "front", 0.28,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


def build_vertical_cable_channel(asset_key: str, side: str, family: str, do_thumbs: bool = True) -> dict:
    """rack__unknown (left) / rack__unknown__2 (right): 0U vertical cable channel (anchor_origin)."""
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    # 0U vertical duct: height 1.820m (fits 42U rack), width 0.088m, depth 0.095m (Z: -0.075..+0.020m)
    w = 0.088
    h = 1.820
    d = 0.095
    z_front = 0.020
    z_back = z_front - d  # -0.075m
    inward = 1.0 if side == "left" else -1.0  # Comb fingers face inward toward 19" rail column

    bm_steel = bmesh.new()
    bm_comb = bmesh.new()

    # Back spine & outer closed sidewall
    C.add_box_to_bm(bm_steel, w, h, 0.003, 0.0, 0.0, z_back + 0.0015)
    C.add_box_to_bm(bm_steel, 0.003, h, d, -inward * (w * 0.5 - 0.0015), 0.0, (z_front + z_back) * 0.5)
    # Top & bottom mounting brackets
    for sy in (-1, 1):
        C.add_box_to_bm(bm_steel, w, 0.018, 0.004, 0.0, sy * (h * 0.5 - 0.009), z_back + 0.002)

    # 24 vertical comb fingers on inward edge + snap-on hinged front cover strip
    n_fingers = 24
    pitch = (h - 0.08) / n_fingers
    for i in range(n_fingers):
        fy = -h * 0.5 + 0.04 + (i + 0.5) * pitch
        # Inward side comb finger
        C.add_box_to_bm(bm_comb, 0.006, 0.022, d - 0.008, inward * (w * 0.5 - 0.003), fy, (z_front + z_back) * 0.5)
        # Retention lip at front of finger
        C.add_box_to_bm(bm_comb, 0.016, 0.022, 0.004, inward * (w * 0.5 - 0.008), fy, z_front - 0.002)
    # Hinged snap front cover strip (partially spanning width so fingers stay clearly visible)
    C.add_box_to_bm(bm_comb, w * 0.62, h - 0.02, 0.004, -inward * (w * 0.16), 0.0, z_front - 0.002)

    C._finalize_bm_obj("GEO_DUCT_SPINE", bm_steel, pal["rack_frame"], root, bevel_w=0.0010, bevel_segs=2, uv_scale=2.0)
    C._finalize_bm_obj("GEO_DUCT_COMB", bm_comb, pal["polymer_dark"], root, bevel_w=0.0007, bevel_segs=1, uv_scale=3.0)

    extras = _make_extras(
        asset_key, family, "cable_manager", 0, "module", "anchor_origin", "none",
        (0.0, 0.0, z_front), "front", 0.85,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


# ============================================================================
# GROUP C: OPS & ENVIRONMENT (7 assets)
# ============================================================================

def build_lcd_kvm_1u(do_thumbs: bool = True) -> dict:
    """rack__1u_lcd_kvm: 1U sliding LCD KVM console with DRAWER_TRAY + HINGE_LCD + HMI_SCREEN_LCD."""
    asset_key = "rack__1u_lcd_kvm"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    body_d = 0.580
    rear_z = RAIL_Z - body_d

    bm_outer = bmesh.new()
    bm_rails = bmesh.new()
    bm_shield = bmesh.new()
    bm_cav = bmesh.new()
    bm_res = bmesh.new()
    bm_gold = bmesh.new()

    # Fixed 19" outer slide rails & rear KVM interface module
    ear_w = (EAR_W_TOTAL - BODY_W) * 0.5
    for s in (-1, 1):
        ex = s * (BODY_W * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_outer, ear_w, h, 0.0036, ex, 0.0, RAIL_Z + 0.0018)
        C.add_box_to_bm(bm_rails, 0.012, h - 0.006, body_d, s * (BODY_W * 0.5 - 0.006), 0.0, RAIL_Z - body_d * 0.5)
        C.add_box_to_bm(bm_rails, ear_w, h - 0.006, 0.003, ex, 0.0, rear_z + 0.012)
    # Rear fixed KVM electronics housing (rear 100mm)
    C.add_box_to_bm(bm_outer, BODY_W - 0.024, h - 0.002, 0.095, 0.0, 0.0, rear_z + 0.0475)
    _add_ear_screws(bm_rails, bm_cav, h, RAIL_Z + 0.0042, facing="+Z")

    # Rear IEC C14 power inlet + 8x Cat5 KVM RJ45 ports
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14", -0.165, 0.0, rear_z, 0.028, 0.020, facing="-Z")
    C.add_anchor("POWER_INLET_PSU1_ANCHOR", -0.165, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor",
        "psu_id": "PSU_1",
        "inlet_type": "c14",
        "feed_preference": "A",
        "connection_face": "rear",
    }, facing="-Z")
    for i in range(8):
        px = -0.060 + i * 0.022
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", px, 0.0, rear_z, 0.0155, 0.0135, facing="-Z")
        C.add_anchor(f"PORT_ANCHOR_REAR_1_{i + 1}", px, 0.0, rear_z - 0.004, root, {
            "component_type": "port_anchor",
            "slot": 1,
            "subslot": 0,
            "port_index": i + 1,
            "media": "rj45",
            "connection_face": "rear",
            "plug_insert_depth_m": 0.008,
        }, facing="-Z")

    C._finalize_bm_obj("GEO_KVM_OUTER", bm_outer, pal["rack_frame"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_KVM_RAILS", bm_rails, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=3.0)
    C._finalize_bm_obj("GEO_REAR_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_REAR_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    # Merge resin & gold cleanly into existing 5-material budget (rack_frame, galv_steel, port_shield, polymer_dark, cavity_dark)
    C._finalize_bm_obj("GEO_REAR_PINS", bm_gold, pal["galv_steel"], root, bevel_w=0.0, weighted_normal=False)
    bm_res.free()

    # Movable DRAWER_TRAY (slides out along +Z, maxPullM = 0.42m)
    drawer = bpy.data.objects.new("DRAWER_TRAY", None)
    drawer.empty_display_type = "ARROWS"
    drawer.empty_display_size = 0.03
    drawer.parent = root
    drawer.location = C.bl_pos(0.0, 0.0, 0.0)
    drawer["component_type"] = "drawer"
    drawer["maxPullM"] = 0.42
    bpy.context.scene.collection.objects.link(drawer)

    tray_w = BODY_W - 0.028
    tray_d = body_d - 0.105
    tray_rear_z = RAIL_Z - tray_d

    bm_tray = bmesh.new()
    bm_keys = bmesh.new()

    # Lower keyboard base chassis (occupies lower half of 1U so LCD lid folds cleanly in upper half!)
    base_h = 0.017
    base_y = -h * 0.5 + base_h * 0.5 + 0.001
    C.add_box_to_bm(bm_tray, tray_w, base_h, tray_d, 0.0, base_y, RAIL_Z - tray_d * 0.5)
    # Front anodized pull bar & release latches (protrudes to Z = +0.440m <= 0.448m)
    C.add_box_to_bm(bm_tray, tray_w, h - 0.003, 0.006, 0.0, 0.0, RAIL_Z + 0.003)
    C.add_box_to_bm(bm_keys, 0.180, 0.011, 0.008, 0.0, 0.0, RAIL_Z + 0.014)
    for s in (-1, 1):
        C.add_box_to_bm(bm_keys, 0.010, 0.011, 0.012, s * 0.085, 0.0, RAIL_Z + 0.008)
        # Dual blue/dark slide-release thumb latches
        C.add_box_to_bm(bm_keys, 0.018, 0.012, 0.005, s * 0.165, 0.0, RAIL_Z + 0.007)

    # Scissor-switch keyboard deck (5 rows x 15 keycaps) + touchpad
    kb_top_y = base_y + base_h * 0.5 + 0.0012
    for row in range(5):
        kz = RAIL_Z - 0.125 - row * 0.019
        for col in range(15):
            kx = -0.158 + col * 0.0225
            C.add_box_to_bm(bm_keys, 0.0185, 0.0022, 0.0155, kx, kb_top_y, kz)
    # Integrated touchpad + left/right mouse buttons in palm rest
    C.add_box_to_bm(bm_keys, 0.076, 0.0016, 0.052, 0.0, kb_top_y - 0.0002, RAIL_Z - 0.056)
    for s in (-1, 1):
        C.add_box_to_bm(bm_keys, 0.034, 0.0018, 0.012, s * 0.019, kb_top_y, RAIL_Z - 0.020)

    C._finalize_bm_obj("GEO_TRAY_BASE", bm_tray, pal["rack_frame"], drawer, bevel_w=0.0008, bevel_segs=2, uv_scale=2.5)
    C._finalize_bm_obj("GEO_KEYBOARD_TOUCHPAD", bm_keys, pal["polymer_dark"], drawer, bevel_w=0.0004, bevel_segs=1, uv_scale=4.0)

    # Front status LEDs on drawer faceplate
    C.add_led("STATUS_LED_PWR_MAIN", -0.132, 0.005, RAIL_Z + 0.0068, 0.004, 0.004, 0.002,
              pal["led_status_off"], drawer, {"component_type": "status_led", "led_channel": "power", "module_id": "MAIN", "connection_face": "front"})
    C.add_led("STATUS_LED_SYS_MAIN", -0.120, 0.005, RAIL_Z + 0.0068, 0.004, 0.004, 0.002,
              pal["led_status_off"], drawer, {"component_type": "status_led", "led_channel": "system", "module_id": "MAIN", "connection_face": "front"})

    # Movable HINGE_LCD (child of DRAWER_TRAY, origin at rear hinge axis so rotating around X flips screen up!)
    hinge_y = base_y + base_h * 0.5 + 0.006
    hinge_z = tray_rear_z + 0.018
    hinge = bpy.data.objects.new("HINGE_LCD", None)
    hinge.empty_display_type = "ARROWS"
    hinge.empty_display_size = 0.025
    hinge.parent = drawer
    hinge.location = C.bl_pos(0.0, hinge_y, hinge_z)
    hinge["component_type"] = "hinge_lcd"
    hinge["hinge_axis"] = "X"
    bpy.context.scene.collection.objects.link(hinge)

    # Clamshell LCD lid extends forward along +Z from hinge (closed inside upper 1U envelope)
    lid_w = tray_w - 0.006
    lid_d = tray_d - 0.032
    lid_t = 0.013
    bm_lid = bmesh.new()
    C.add_box_to_bm(bm_lid, lid_w, lid_t, lid_d, 0.0, 0.0, lid_d * 0.5)
    # Rear hinge barrels
    for s in (-1, 1):
        C.add_box_to_bm(bm_lid, 0.036, 0.012, 0.014, s * 0.145, 0.0, 0.0)
    C._finalize_bm_obj("GEO_LCD_LID", bm_lid, pal["rack_frame"], hinge, bevel_w=0.0008, bevel_segs=2, uv_scale=2.5)

    # HMI_SCREEN_LCD (17.3" screen quad on underside of folded lid, UV [0,1] facing -Y when closed / +Z when flipped 90 deg open!)
    sw, sd = 0.345, 0.215
    bm_scr = bmesh.new()
    hsw, hsd = sw * 0.5, sd * 0.5
    # In Blender local coords of hinge: X = gx, Y = -gz, Z = gy. Underside of lid is Z = -lid_t*0.5 - 0.0004, normal -Z (glTF -Y)
    sy_b = -(lid_d * 0.52)
    sz_b = -lid_t * 0.5 - 0.0005
    v0 = bm_scr.verts.new((-hsw, sy_b - hsd, sz_b))
    v1 = bm_scr.verts.new((+hsw, sy_b - hsd, sz_b))
    v2 = bm_scr.verts.new((+hsw, sy_b + hsd, sz_b))
    v3 = bm_scr.verts.new((-hsw, sy_b + hsd, sz_b))
    face = bm_scr.faces.new((v0, v3, v2, v1))
    uv = bm_scr.loops.layers.uv.verify()
    for lp, coords in zip(face.loops, [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0), (1.0, 0.0)]):
        lp[uv].uv = coords
    scr_mesh = bpy.data.meshes.new("HMI_SCREEN_LCD")
    bm_scr.to_mesh(scr_mesh)
    bm_scr.free()
    scr_mesh.materials.append(pal["screen_dark"])
    scr_obj = bpy.data.objects.new("HMI_SCREEN_LCD", scr_mesh)
    bpy.context.scene.collection.objects.link(scr_obj)
    scr_obj.parent = hinge

    extras = _make_extras(
        asset_key, "1U 抽拉式 LCD KVM", "kvm", 1, "full_19in", "front_rail", "front_to_back",
        (0.0, 0.0, RAIL_Z + 0.015), "front", 0.34,
    )
    return _finalize_and_export(asset_key, extras, (0.14, 0.16, 0.20, 1.0), do_thumbs=do_thumbs)


def build_kvm_switch_1u(do_thumbs: bool = True) -> dict:
    """rack__1u_kvm: 1U 16-port IP KVM switch (front_rail)."""
    asset_key = "rack__1u_kvm"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    body_d = 0.250
    bezel_d = 0.008
    front_z = RAIL_Z + bezel_d
    rear_z = RAIL_Z - body_d

    bm_body = bmesh.new()
    bm_ear = bmesh.new()
    bm_shield = bmesh.new()
    bm_cav = bmesh.new()
    bm_res = bmesh.new()
    bm_gold = bmesh.new()

    # Main 1U chassis + front bezel + 19" ears
    C.add_box_to_bm(bm_body, BODY_W, h - 0.001, body_d, 0.0, 0.0, RAIL_Z - body_d * 0.5)
    C.add_box_to_bm(bm_body, BODY_W + 0.002, h, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    ear_w = (EAR_W_TOTAL - BODY_W) * 0.5
    for s in (-1, 1):
        C.add_box_to_bm(bm_ear, ear_w, h - 0.0006, 0.004, s * (BODY_W * 0.5 + ear_w * 0.5), 0.0, RAIL_Z + 0.002)
        C.add_box_to_bm(bm_ear, 0.0025, h - 0.004, 0.048, s * (BODY_W * 0.5 + 0.0012), 0.0, RAIL_Z - 0.024)
    _add_ear_screws(bm_ear, bm_cav, h, RAIL_Z + 0.0046, facing="+Z")

    # Front: 16 channel selector buttons + mini status screen + front USB console port
    C.add_quad_label("HMI_SCREEN_MAIN", 0.048, 0.020, -0.172, 0.0, front_z + 0.0008, pal["screen_dark"], root, facing="+Z")
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "usb", 0.188, 0.0, front_z, 0.014, 0.0065, facing="+Z")
    C.add_anchor("PORT_ANCHOR_FRONT_1_17", 0.188, 0.0, front_z + 0.004, root, {
        "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 17,
        "media": "usb", "connection_face": "front", "plug_insert_depth_m": 0.006,
    }, facing="+Z")

    for i in range(16):
        bx = -0.118 + i * 0.0185
        # Tactile selector button
        C.add_box_to_bm(bm_res, 0.011, 0.009, 0.003, bx, -0.006, front_z + 0.0015)
        # Channel LED above button (matches rear KVM ports 1..16)
        C.add_led(f"PORT_LED_1_{i + 1}", bx, 0.008, front_z + 0.001, 0.0038, 0.0038, 0.0018,
                  pal["led_port_off"], root, {"component_type": "port_led", "slot": 1, "port_index": i + 1, "connection_face": "front"})

    C.add_led("STATUS_LED_PWR_MAIN", -0.206, 0.007, front_z + 0.001, 0.004, 0.004, 0.0018,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "power", "module_id": "MAIN", "connection_face": "front"})
    C.add_led("STATUS_LED_SYS_MAIN", -0.206, -0.007, front_z + 0.001, 0.004, 0.004, 0.0018,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "system", "module_id": "MAIN", "connection_face": "front"})

    # Rear: dual redundant IEC C14 inlets + 16x RJ45 KVM target ports
    for pi, px in enumerate((-0.184, -0.146), start=1):
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14", px, 0.0, rear_z, 0.027, 0.019, facing="-Z")
        C.add_anchor(f"POWER_INLET_PSU{pi}_ANCHOR", px, 0.0, rear_z - 0.004, root, {
            "component_type": "power_inlet_anchor", "psu_id": f"PSU_{pi}",
            "inlet_type": "c14", "feed_preference": "A" if pi == 1 else "B", "connection_face": "rear",
        }, facing="-Z")

    for i in range(16):
        col = i // 2
        row = i % 2
        px = -0.088 + col * 0.020 + (0.010 if col >= 4 else 0.0)
        py = 0.0085 if row == 0 else -0.0085
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", px, py, rear_z, 0.0155, 0.0135, latch_top=(row == 0), facing="-Z")
        C.add_anchor(f"PORT_ANCHOR_REAR_1_{i + 1}", px, py, rear_z - 0.004, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": i + 1,
            "media": "rj45", "connection_face": "rear", "plug_insert_depth_m": 0.008,
        }, facing="-Z")

    C._finalize_bm_obj("GEO_KVM_CHASSIS", bm_body, pal["cisco_face"], root, bevel_w=0.0010, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_RACK_EARS", bm_ear, pal["galv_steel"], root, bevel_w=0.0007, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_BUTTONS_RESIN", bm_res, pal["polymer_dark"], root, bevel_w=0.0004, bevel_segs=1, uv_scale=5.0)
    C._finalize_bm_obj("GEO_PORT_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    bm_gold.free()

    extras = _make_extras(
        asset_key, "1U KVM切换器", "kvm", 1, "full_19in", "front_rail", "front_to_back",
        (0.0, 0.0, front_z), "front", 0.30,
    )
    return _finalize_and_export(asset_key, extras, (0.16, 0.19, 0.23, 1.0), do_thumbs=do_thumbs)


def build_temp_humidity_sensor(do_thumbs: bool = True) -> dict:
    """rack__unknown__3: 0U temp/humidity digital sensor module (anchor_origin)."""
    asset_key = "rack__unknown__3"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    w, h, d = 0.072, 0.044, 0.026
    z_back, z_front = -0.006, 0.020

    bm_body = bmesh.new()
    bm_mount = bmesh.new()
    bm_cav = bmesh.new()
    bm_shield = bmesh.new()
    bm_res = bmesh.new()
    bm_gold = bmesh.new()

    # Magnetic/rail backplate extending behind Z=0
    C.add_box_to_bm(bm_mount, w + 0.012, h - 0.008, 0.006, 0.0, 0.0, -0.003)
    # Main sensor enclosure (Z: 0..+0.020m)
    C.add_box_to_bm(bm_body, w, h, 0.020, 0.0, 0.0, 0.010)
    # Louvered side/front sensor intake vents
    for i in range(5):
        vy = -0.012 + i * 0.006
        C.add_box_to_bm(bm_cav, 0.016, 0.0022, 0.002, 0.022, vy, z_front - 0.0005)
    # Digital LCD readout quad
    C.add_quad_label("HMI_SCREEN_TEMP", 0.032, 0.018, -0.012, 0.003, z_front + 0.0006, pal["screen_dark"], root, facing="+Z")
    # RJ45 RS485/PoE port on bottom-right front face
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", -0.012, -0.013, z_front, 0.014, 0.010, facing="+Z")
    C.add_anchor("PORT_ANCHOR_FRONT_1_1", -0.012, -0.013, z_front + 0.003, root, {
        "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 1,
        "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.006,
    }, facing="+Z")
    C.add_led("STATUS_LED_SYS_SENSOR", 0.024, 0.014, z_front + 0.0008, 0.004, 0.004, 0.0018,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "system", "module_id": "SENSOR", "connection_face": "front"})

    C._finalize_bm_obj("GEO_SENSOR_HOUSING", bm_body, pal["sensor_body"], root, bevel_w=0.0015, bevel_segs=2, uv_scale=6.0)
    C._finalize_bm_obj("GEO_SENSOR_MOUNT", bm_mount, pal["rack_frame"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=4.0)
    C._finalize_bm_obj("GEO_PORT_SHIELD", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_VENT_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    bm_res.free()
    bm_gold.free()

    extras = _make_extras(
        asset_key, "温湿度传感器", "sensor", 0, "module", "anchor_origin", "none",
        (0.0, 0.0, z_front), "front", 0.14,
    )
    return _finalize_and_export(asset_key, extras, (0.62, 0.66, 0.70, 1.0), do_thumbs=do_thumbs)


def build_water_leak_controller(do_thumbs: bool = True) -> dict:
    """rack__unknown__4: 0U water-leak rope controller (anchor_origin)."""
    asset_key = "rack__unknown__4"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    w, h, d = 0.118, 0.068, 0.036
    z_front = 0.028

    bm_body = bmesh.new()
    bm_yellow = bmesh.new()
    bm_term = bmesh.new()
    bm_shield = bmesh.new()
    bm_cav = bmesh.new()
    bm_res = bmesh.new()
    bm_gold = bmesh.new()

    # DIN/rail back mounting clip (Z: -0.008..0.0)
    C.add_box_to_bm(bm_body, w + 0.014, h * 0.55, 0.008, 0.0, 0.0, -0.004)
    # Main industrial controller enclosure (Z: 0.0..+0.028m)
    C.add_box_to_bm(bm_body, w, h, z_front, 0.0, 0.0, z_front * 0.5)
    # High-visibility yellow safety header bar + water-leak sensing rope loop stub
    C.add_box_to_bm(bm_yellow, w - 0.006, 0.011, 0.0025, 0.0, h * 0.5 - 0.008, z_front + 0.0012)
    # Sensing rope stub exiting green 4-pin terminal block
    C.add_box_to_bm(bm_term, 0.036, 0.012, 0.010, -0.032, -0.018, z_front + 0.004)
    for i in range(4):
        C.add_box_to_bm(bm_cav, 0.004, 0.004, 0.003, -0.044 + i * 0.008, -0.018, z_front + 0.0085)
    # Coiled yellow water-sensing rope stub attached to terminal
    C.add_box_to_bm(bm_yellow, 0.006, 0.018, 0.006, -0.038, -0.031, z_front + 0.002)
    C.add_box_to_bm(bm_yellow, 0.026, 0.006, 0.006, -0.028, -0.037, z_front + 0.002)
    # Piezo alarm buzzer grille
    for i in range(3):
        C.add_box_to_bm(bm_cav, 0.018, 0.0022, 0.002, 0.034, 0.004 - i * 0.005, z_front - 0.0004)
    # RJ45 Modbus/SNMP port
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", 0.034, -0.018, z_front, 0.015, 0.013, facing="+Z")
    C.add_anchor("PORT_ANCHOR_FRONT_1_1", 0.034, -0.018, z_front + 0.004, root, {
        "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 1,
        "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    }, facing="+Z")
    # Power & Leak-Alarm LEDs
    C.add_led("STATUS_LED_PWR_LEAK", -0.036, 0.008, z_front + 0.001, 0.005, 0.005, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "power", "module_id": "LEAK", "connection_face": "front"})
    C.add_led("STATUS_LED_ALM_LEAK", -0.020, 0.008, z_front + 0.001, 0.005, 0.005, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "alarm", "module_id": "LEAK", "connection_face": "front"})

    C._finalize_bm_obj("GEO_LEAK_HOUSING", bm_body, pal["rack_frame"], root, bevel_w=0.0015, bevel_segs=2, uv_scale=4.0)
    C._finalize_bm_obj("GEO_LEAK_ROPE_TRIM", bm_yellow, pal["leak_yellow"], root, bevel_w=0.0006, bevel_segs=1, uv_scale=6.0)
    C._finalize_bm_obj("GEO_TERMINAL_BLOCK", bm_term, pal["terminal_green"], root, bevel_w=0.0005, bevel_segs=1, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_SHIELD", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_CAVITY_GRILLE", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    bm_res.free()
    bm_gold.free()

    extras = _make_extras(
        asset_key, "漏水绳/漏水控制器", "sensor", 0, "module", "anchor_origin", "none",
        (0.0, 0.0, z_front), "front", 0.18,
    )
    return _finalize_and_export(asset_key, extras, (0.18, 0.20, 0.24, 1.0), do_thumbs=do_thumbs)


def build_door_magnetic_sensor(do_thumbs: bool = True) -> dict:
    """rack__unknown__5: 0U cabinet door magnetic reed sensor pair (anchor_origin)."""
    asset_key = "rack__unknown__5"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    z_front = 0.014
    bm_body = bmesh.new()
    bm_metal = bmesh.new()
    bm_cav = bmesh.new()

    # Fixed reed-switch sensor half (left) + actuator magnet half (right) with 4mm air gap
    for sx in (-0.016, 0.016):
        # Mounting base extending behind Z=0
        C.add_box_to_bm(bm_metal, 0.028, 0.022, 0.004, sx, 0.0, -0.002)
        # Main magnetic block housing (Z: 0..+0.014m)
        C.add_box_to_bm(bm_body, 0.024, 0.018, z_front, sx, 0.0, z_front * 0.5)
        # Mounting screws on ears
        for sy in (-0.0075, 0.0075):
            C.add_screw(bm_metal, bm_cav, sx + (0.0125 if sx > 0 else -0.0125), sy, 0.0005, radius=0.0018, facing="+Z")
    # Armored cable exit grommet on sensor side
    C.add_box_to_bm(bm_metal, 0.007, 0.006, 0.006, -0.030, 0.0, 0.006)
    C.add_led("STATUS_LED_SYS_DOOR", -0.016, 0.0, z_front + 0.0008, 0.0035, 0.0035, 0.0016,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "system", "module_id": "DOOR", "connection_face": "front"})

    C._finalize_bm_obj("GEO_DOOR_SENSOR_BLOCKS", bm_body, pal["polymer_dark"], root, bevel_w=0.0010, bevel_segs=2, uv_scale=8.0)
    C._finalize_bm_obj("GEO_MOUNT_FLANGES", bm_metal, pal["galv_steel"], root, bevel_w=0.0004, bevel_segs=1, uv_scale=8.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "机柜门磁", "sensor", 0, "module", "anchor_origin", "none",
        (0.0, 0.0, z_front), "front", 0.12,
    )
    return _finalize_and_export(asset_key, extras, (0.16, 0.18, 0.21, 1.0), do_thumbs=do_thumbs)


def build_roof_fan_unit(do_thumbs: bool = True) -> dict:
    """rack__unknown__6: 0U cabinet roof 4-fan cooling unit with ROT_FAN_01..04 (anchor_origin)."""
    asset_key = "rack__unknown__6"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    # 420 x 44 x 380 mm roof-mount 4-fan unit; Z: -0.340..+0.040m (anchor_origin: maxZ <= 0.06, minZ < 0)
    w, h, d = 0.420, 0.044, 0.380
    z_front = 0.040
    z_center = z_front - d * 0.5  # -0.150m

    bm_tray = bmesh.new()
    bm_shield = bmesh.new()
    bm_cav = bmesh.new()
    bm_res = bmesh.new()
    bm_gold = bmesh.new()

    # Main top-mount steel housing + perimeter mounting flange
    C.add_box_to_bm(bm_tray, w, h - 0.004, d, 0.0, 0.0, z_center)
    C.add_box_to_bm(bm_tray, w + 0.024, 0.004, d + 0.024, 0.0, h * 0.5 - 0.002, z_center)

    # 4 real 3D curved-blade axial fans (2x2 array, blowing upward along +Y)
    fan_positions = [
        (-0.095, z_center + 0.085),
        (+0.095, z_center + 0.085),
        (-0.095, z_center - 0.085),
        (+0.095, z_center - 0.085),
    ]
    for idx, (fx, fz) in enumerate(fan_positions, start=1):
        C.add_fan_to_objects(
            f"ROT_FAN_{idx:02d}", fx, h * 0.5 + 0.001, fz,
            radius=0.056, axis="Y",
            mat_blade=pal["polymer_dark"], mat_hub=pal["rack_frame"],
            mat_guard=pal["galv_steel"], mat_cavity=pal["cavity_dark"],
            parent=root, blades=7, with_guard=True,
        )

    # Front IEC C14 power inlet + rocker switch + power LED
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14", -0.130, 0.0, z_front, 0.028, 0.020, facing="+Z")
    C.add_anchor("POWER_INLET_FAN1_ANCHOR", -0.130, 0.0, z_front + 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "FAN_UNIT_1",
        "inlet_type": "c14", "feed_preference": "A", "connection_face": "front",
    }, facing="+Z")
    # Rocker power switch
    C.add_box_to_bm(bm_res, 0.018, 0.014, 0.006, -0.078, 0.0, z_front + 0.002)
    C.add_led("STATUS_LED_PWR_FAN", -0.052, 0.0, z_front + 0.001, 0.005, 0.005, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "power", "module_id": "FAN_UNIT_1", "connection_face": "front"})

    C._finalize_bm_obj("GEO_FAN_TRAY", bm_tray, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_INLET_SHIELD", bm_shield, pal["galv_steel"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_ROCKER_SWITCH", bm_res, pal["polymer_dark"], root, bevel_w=0.0005, bevel_segs=1, uv_scale=6.0)
    C._finalize_bm_obj("GEO_INLET_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    bm_gold.free()

    extras = _make_extras(
        asset_key, "机柜顶部风扇单元", "cooling", 0, "module", "anchor_origin", "upflow",
        (0.0, 0.0, z_front), "front", 0.42,
    )
    return _finalize_and_export(asset_key, extras, (0.15, 0.17, 0.21, 1.0), do_thumbs=do_thumbs)


def build_grounding_busbar_1u(do_thumbs: bool = True) -> dict:
    """rack__unknown__7: 1U rear-rail mounted grounding copper busbar (rear_rail)."""
    asset_key = "rack__unknown__7"
    C.clear_scene()
    root = C.create_root()
    pal = _extra_materials(C.build_shared_palette())

    h = u_height(1)
    # rear_rail contract: ear inner face at Z = -0.420m, body extends toward +Z (into rack) to -0.398m,
    # rear ear outer face + grounding terminal bolts extend to -0.432m (strictly in [-0.448, -0.419]!)
    ear_t = 0.0036
    z_ear_outer = -RAIL_Z - ear_t  # -0.4236m

    bm_copper = bmesh.new()
    bm_steel = bmesh.new()
    bm_insul = bmesh.new()
    bm_cav = bmesh.new()

    # 19" galvanized steel rear mounting brackets
    ear_w = 0.036
    for s in (-1, 1):
        ex = s * (EAR_W_TOTAL * 0.5 - ear_w * 0.5)
        C.add_box_to_bm(bm_steel, ear_w, h, ear_t, ex, 0.0, -RAIL_Z - ear_t * 0.5)
        # Return flange extending into rack (+Z) supporting standoff insulator
        C.add_box_to_bm(bm_steel, 0.0032, h - 0.006, 0.022, s * (EAR_W_TOTAL * 0.5 - ear_w + 0.0016), 0.0, -RAIL_Z + 0.011)
        # Red insulated polymer standoffs isolating the copper bar from rack steel
        C.add_box_to_bm(bm_insul, 0.018, 0.024, 0.016, s * 0.194, 0.0, -RAIL_Z + 0.006)
    _add_ear_screws(bm_steel, bm_cav, h, z_ear_outer - 0.0006, facing="-Z")

    # Solid 6mm-thick pure copper busbar (396 x 24 x 6 mm)
    bar_w, bar_h, bar_t = 0.396, 0.024, 0.006
    bar_z = -RAIL_Z - 0.005  # Faces outward toward rear (-Z) for easy lug termination
    C.add_box_to_bm(bm_copper, bar_w, bar_h, bar_t, 0.0, 0.0, bar_z)
    # 12x brass/steel grounding lug screws along the copper bar + heavy main bonding lug on right
    for i in range(12):
        lx = -0.165 + i * 0.030
        C.add_screw(bm_steel, bm_cav, lx, 0.0, bar_z - bar_t * 0.5 - 0.0008, radius=0.0034, facing="-Z")
    # Heavy-gauge main earth bonding lug block
    C.add_box_to_bm(bm_copper, 0.018, 0.020, 0.008, 0.184, 0.0, bar_z - 0.004)

    C._finalize_bm_obj("GEO_COPPER_BUSBAR", bm_copper, pal["copper_bar"], root, bevel_w=0.0008, bevel_segs=2, uv_scale=4.0)
    C._finalize_bm_obj("GEO_MOUNT_BRACKETS", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_INSULATORS", bm_insul, pal["insulator_red"], root, bevel_w=0.0008, bevel_segs=1, uv_scale=6.0)
    C._finalize_bm_obj("GEO_SCREW_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    extras = _make_extras(
        asset_key, "机柜接地铜排", "grounding", 1, "full_19in", "rear_rail", "none",
        (0.0, 0.0, bar_z - bar_t), "rear", 0.30,
    )
    return _finalize_and_export(asset_key, extras, (0.74, 0.34, 0.16, 1.0), do_thumbs=do_thumbs)


# ============================================================================
# ORCHESTRATOR & PREVIEW SHOWCASE
# ============================================================================

def build_all(do_thumbs: bool = True, only: set[str] | None = None) -> list[dict]:
    builders = [
        # Blanks & shelves (7)
        ("generic_blank_1u", lambda: build_blank_panel("generic_blank_1u", 1, vented=True, family="blank_panel_1u", do_thumbs=do_thumbs)),
        ("rack__1u__3", lambda: build_blank_panel("rack__1u__3", 1, vented=False, family="1U 盲板", do_thumbs=do_thumbs)),
        ("rack__2u", lambda: build_blank_panel("rack__2u", 2, vented=False, family="2U 盲板", do_thumbs=do_thumbs)),
        ("rack__4u", lambda: build_blank_panel("rack__4u", 4, vented=True, family="4U 盲板", do_thumbs=do_thumbs)),
        ("rack__1u__4", lambda: build_fixed_shelf("rack__1u__4", 1, depth_m=0.450, dual_half_width=True, family="1U 固定托盘", do_thumbs=do_thumbs)),
        ("rack__2u__2", lambda: build_fixed_shelf("rack__2u__2", 2, depth_m=0.550, dual_half_width=False, family="2U 加强固定托盘", do_thumbs=do_thumbs)),
        ("rack__1u__5", lambda: build_sliding_shelf_1u(do_thumbs=do_thumbs)),
        # Cable management (6)
        ("generic_cable_manager_1u", lambda: build_cable_manager_generic_1u(do_thumbs=do_thumbs)),
        ("rack__1u_d", lambda: build_cable_manager_dring_1u(do_thumbs=do_thumbs)),
        ("rack__1u", lambda: build_cable_manager_finger_1u(do_thumbs=do_thumbs)),
        ("rack__1u__2", lambda: build_brush_panel_1u(do_thumbs=do_thumbs)),
        ("rack__unknown", lambda: build_vertical_cable_channel("rack__unknown", "left", "垂直理线槽 左侧", do_thumbs=do_thumbs)),
        ("rack__unknown__2", lambda: build_vertical_cable_channel("rack__unknown__2", "right", "垂直理线槽 右侧", do_thumbs=do_thumbs)),
        # Ops & environment (7)
        ("rack__1u_lcd_kvm", lambda: build_lcd_kvm_1u(do_thumbs=do_thumbs)),
        ("rack__1u_kvm", lambda: build_kvm_switch_1u(do_thumbs=do_thumbs)),
        ("rack__unknown__3", lambda: build_temp_humidity_sensor(do_thumbs=do_thumbs)),
        ("rack__unknown__4", lambda: build_water_leak_controller(do_thumbs=do_thumbs)),
        ("rack__unknown__5", lambda: build_door_magnetic_sensor(do_thumbs=do_thumbs)),
        ("rack__unknown__6", lambda: build_roof_fan_unit(do_thumbs=do_thumbs)),
        ("rack__unknown__7", lambda: build_grounding_busbar_1u(do_thumbs=do_thumbs)),
    ]
    return [fn() for key, fn in builders if not only or key in only]


def render_preview_showcase(out_dir: Path) -> None:
    """Render Cycles CPU hero preview shots (including opened LCD KVM drawer + hinge) for visual QA."""
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Opened 1U LCD KVM (DRAWER_TRAY pulled +0.34m, HINGE_LCD opened 105 deg)
    bpy.ops.wm.open_mainfile(filepath=str(C.SRC_BLEND_DIR / "accessories/rack__1u_lcd_kvm.blend"))
    tray = bpy.data.objects.get("DRAWER_TRAY")
    hinge = bpy.data.objects.get("HINGE_LCD")
    if tray:
        tray.location = C.bl_pos(0.0, 0.0, 0.34)
    if hinge:
        # In Blender (+Z up, -Y front), positive rotation around X tilts the +Z(glTF) / -Y(Blender) lid UP!
        hinge.rotation_euler = (-math.radians(102), 0.0, 0.0)
    C.setup_studio_render(1200, 720, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.10, 0.45), 0.85)
    C.render_view(out_dir / "lcd_kvm_open_preview.png", (0.58, 0.42, 1.12), (0.0, 0.08, 0.44), lens=44.0)

    # 2. Roof 4-fan unit + grounding copper busbar showcase
    bpy.ops.wm.open_mainfile(filepath=str(C.SRC_BLEND_DIR / "accessories/rack__unknown__6.blend"))
    C.setup_studio_render(1024, 680, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, -0.15), 0.65)
    C.render_view(out_dir / "roof_fan_unit_preview.png", (0.42, 0.46, 0.32), (0.0, 0.0, -0.15), lens=46.0)

    # 3. D-ring cable manager close-up
    bpy.ops.wm.open_mainfile(filepath=str(C.SRC_BLEND_DIR / "accessories/rack__1u_d.blend"))
    C.setup_studio_render(1024, 420, samples=16, bg_rgb=(0.14, 0.17, 0.22))
    C.add_three_point_lights((0.0, 0.0, 0.43), 0.55)
    C.render_view(out_dir / "dring_cable_mgr_preview.png", (0.28, 0.14, 0.92), (0.0, 0.0, 0.43), lens=48.0)


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-thumbs", action="store_true")
    parser.add_argument("--only", type=str, default="")
    parser.add_argument("--preview-dir", type=str, default="")
    args = parser.parse_args(argv)

    only_set = {k.strip() for k in args.only.split(",") if k.strip()} or None
    results = build_all(do_thumbs=not args.no_thumbs, only=only_set)
    print(f"\nBuilt {len(results)} Phase 2 rack accessory assets:")
    for r in results:
        d = r["dims"]
        print(f"  {r['asset_key']:28s} dims=({d[0]:.4f}, {d[1]:.4f}, {d[2]:.4f})")
    if args.preview_dir:
        render_preview_showcase(Path(args.preview_dir))
        print(f"Rendered preview showcase PNGs to {args.preview_dir}")


if __name__ == "__main__":
    main()
