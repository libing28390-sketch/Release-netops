"""Build rack_42u_600x1000.glb (v3.1 LOD0, LOD1, LOD2 + thumbnails + .blend).

Coordinate contract:
  - mountReference: "rack_u1_floor"
  - U1 bottom plane: Y = 0.000m (42U top = 1.8669m)
  - Casters & leveling feet bottom: Y = -0.108m (floorOffsetY = -0.108)
  - Outer cabinet width: 0.600m (X: -0.300..+0.300)
  - Outer cabinet depth: 1.000m (Z: -0.500..+0.500)
  - Front & rear EIA-310 mounting rail face: Z = ±0.420m (hole X = ±0.2325m)
  - Separate hinged doors with origins strictly on hinge axes:
    HINGE_DOOR_FRONT, HINGE_DOOR_REAR_L, HINGE_DOOR_REAR_R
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

ASSET_KEY = "rack_42u_600x1000"
TOTAL_U = 42
RACK_W = 0.600
RACK_D = 1.000
H = TOTAL_U * C.U_M  # 1.8669m
FLOOR_Y = -0.108
RAIL_Z = C.RAIL_FACE_Z  # 0.420m
HOLE_X = C.HOLE_SPACING_X * 0.5  # 0.2325m


def _build_punched_rail_bm(bm_steel: bmesh.types.BMesh, side: int, face: int) -> None:
    """Real punched EIA-310 vertical rail with 3 square 9.5x9.5mm holes per U."""
    # Outer vertical flange (X: 243..258mm), inner flange with real punched squares around ±232.5mm
    rail_x_in = 0.2215
    rail_x_out = 0.2435
    hole_half = 0.00475
    z_thick = 0.0032
    # Solid face strips left and right of hole column (front/rear face strictly at ±RAIL_Z!)
    z_center = face * (RAIL_Z - z_thick * 0.5)
    left_w = (HOLE_X - hole_half) - rail_x_in
    right_w = rail_x_out - (HOLE_X + hole_half)
    C.add_box_to_bm(bm_steel, left_w, H, z_thick, side * (rail_x_in + left_w * 0.5), H * 0.5, z_center)
    C.add_box_to_bm(bm_steel, right_w, H, z_thick, side * (HOLE_X + hole_half + right_w * 0.5), H * 0.5, z_center)
    # Return bend wall into cabinet
    C.add_box_to_bm(bm_steel, 0.0032, H, 0.032, side * (rail_x_out + 0.0016), H * 0.5, face * (RAIL_Z - 0.016))
    # Horizontal bridges between the 3 punched square holes in every U
    hole_ys_in_u = [0.00635, C.U_M * 0.5, C.U_M - 0.00635]
    hole_w = hole_half * 2.0
    for u in range(TOTAL_U):
        y0 = u * C.U_M
        segs: list[tuple[float, float]] = []
        cursor = 0.0
        for hy in hole_ys_in_u:
            hb = hy - hole_half
            ht = hy + hole_half
            if hb > cursor:
                segs.append((cursor, hb))
            cursor = ht
        if cursor < C.U_M:
            segs.append((cursor, C.U_M))
        for sb, st in segs:
            sh = st - sb
            C.add_box_to_bm(bm_steel, hole_w, sh, z_thick, side * HOLE_X, y0 + (sb + st) * 0.5, z_center)


def _build_door_group(name: str, hinge_gltf: tuple[float, float, float], width: float, height: float,
                      depth: float, direction_x: int, facing: str,
                      pal: dict[str, bpy.types.Material], parent: bpy.types.Object) -> bpy.types.Object:
    """Build a separate hinged door group with origin strictly at the hinge axis."""
    hinge = bpy.data.objects.new(name, None)
    hinge.empty_display_type = "ARROWS"
    hinge.empty_display_size = 0.04
    hinge.parent = parent
    hinge.location = C.bl_pos(*hinge_gltf)
    hinge["component_type"] = "hinge_door"
    hinge["hinge_axis"] = "Y"
    bpy.context.scene.collection.objects.link(hinge)

    # Local coordinates relative to hinge axis (extends along +X or -X by direction_x * width)
    cx = direction_x * (width * 0.5)
    stile = 0.046
    top_bot = 0.056
    frame_bm = bmesh.new()
    # Left, right, top, bottom perimeter steel door stiles
    C.add_box_to_bm(frame_bm, stile, height, depth, direction_x * (stile * 0.5), 0.0, 0.0)
    C.add_box_to_bm(frame_bm, stile, height, depth, direction_x * (width - stile * 0.5), 0.0, 0.0)
    C.add_box_to_bm(frame_bm, width - stile * 2.0, top_bot, depth, cx, height * 0.5 - top_bot * 0.5, 0.0)
    C.add_box_to_bm(frame_bm, width - stile * 2.0, top_bot, depth, cx, -height * 0.5 + top_bot * 0.5, 0.0)
    # Recessed lock reinforcement strip on handle side
    s = 1.0 if facing == "+Z" else -1.0
    C._finalize_bm_obj(f"GEO_{name}_FRAME", frame_bm, pal["rack_frame"], hinge, bevel_w=0.0022, bevel_segs=2, uv_scale=2.0)

    # High-open-area hexagonal perforated mesh panel (clean alpha+normal+ORM)
    mesh_w = width - stile * 2.0 + 0.004
    mesh_h = height - top_bot * 2.0 + 0.004
    bm_m = bmesh.new()
    hw, hh = mesh_w * 0.5, mesh_h * 0.5
    if facing == "+Z":
        verts = [bm_m.verts.new((cx - hw, 0.0, -hh)), bm_m.verts.new((cx + hw, 0.0, -hh)),
                 bm_m.verts.new((cx + hw, 0.0, +hh)), bm_m.verts.new((cx - hw, 0.0, +hh))]
    else:
        verts = [bm_m.verts.new((cx + hw, 0.0, -hh)), bm_m.verts.new((cx - hw, 0.0, -hh)),
                 bm_m.verts.new((cx - hw, 0.0, +hh)), bm_m.verts.new((cx + hw, 0.0, +hh))]
    f = bm_m.faces.new(verts)
    uv = bm_m.loops.layers.uv.verify()
    ux = max(1.0, mesh_w / 0.14)
    uy = max(1.0, mesh_h / 0.14)
    for loop, coords in zip(f.loops, [(0.0, 0.0), (ux, 0.0), (ux, uy), (0.0, uy)]):
        loop[uv].uv = coords
    mesh_obj = bpy.data.meshes.new(f"GEO_{name}_MESH")
    bm_m.to_mesh(mesh_obj)
    bm_m.free()
    mesh_obj.materials.append(pal["hex_mesh"])
    obj_m = bpy.data.objects.new(f"GEO_{name}_MESH", mesh_obj)
    obj_m.parent = hinge
    obj_m.location = C.bl_pos(0.0, 0.0, s * (depth * 0.15))
    bpy.context.scene.collection.objects.link(obj_m)

    # Swing-handle lock on latch side
    lock_x = direction_x * (width - 0.025)
    C.add_box(f"GEO_{name}_LOCK_BASE", 0.028, 0.130, 0.012, lock_x, -0.02, s * (depth * 0.5 + 0.005),
              pal["cavity_dark"], parent=hinge, bevel=0.002)
    C.add_box(f"GEO_{name}_LOCK_LEVER", 0.016, 0.098, 0.008, lock_x, -0.02, s * (depth * 0.5 + 0.013),
              pal["galv_steel"], parent=hinge, bevel=0.0018)
    # Hinge barrel knuckles along axis
    for hy in (-height * 0.38, 0.0, height * 0.38):
        C.add_cylinder(f"GEO_{name}_HINGE_{int((hy + 1) * 100)}", 0.0055, 0.044, 0.0, hy, 0.0, "Y",
                       pal["galv_steel"], parent=hinge, segments=12)
    return hinge


def build_scene_extras() -> dict:
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": ASSET_KEY,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": "rack_42u",
        "category": "rack",
        "lodTier": "LOD0",
        "heightU": TOTAL_U,
        "widthClass": "rack_600",
        "dimensionsM": [RACK_W, H + 0.165, RACK_D],
        "mountReference": "rack_u1_floor",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": FLOOR_Y,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
        "hasBuiltInDoors": True,
        "focusZones": {
            "leds": {"center": [0.0, H + 0.022, 0.495], "face": "front", "distanceM": 0.65},
            "ports": {"center": [0.0, H * 0.5, 0.420], "face": "front", "distanceM": 1.65},
            "uplinks": {"center": [0.0, H - 0.12, 0.420], "face": "front", "distanceM": 0.80},
            "psu": {"center": [0.0, H * 0.5, -0.350], "face": "rear", "distanceM": 1.40},
        },
    }


def build_rack(export: bool = True, render_thumbs: bool = False) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    # 1. Plinth base (sits right beneath U1=0 down to -0.056m, casters down to -0.108m!)
    bm_frame = bmesh.new()
    bm_side = bmesh.new()
    bm_steel = bmesh.new()
    bm_dark = bmesh.new()

    C.add_box_to_bm(bm_frame, RACK_W, 0.044, RACK_D, 0.0, -0.023, 0.0)
    C.add_box_to_bm(bm_frame, RACK_W - 0.024, 0.016, RACK_D - 0.024, 0.0, -0.052, 0.0)
    # Top cap (above 42U top 1.8669m up to 1.912m)
    C.add_box_to_bm(bm_frame, RACK_W, 0.044, RACK_D, 0.0, H + 0.023, 0.0)
    # Recessed front accent brow strip
    C.add_box_to_bm(bm_dark, 0.520, 0.024, 0.008, 0.0, H + 0.022, 0.497)
    C.add_box("GEO_TOP_ACCENT_STRIP", 0.440, 0.004, 0.002, 0.0, H + 0.022, 0.499,
              pal["galv_steel"], parent=root, bevel=0.0, weighted_normal=False)

    # 4 corner structural steel posts (frame perimeter)
    for side in (-1, 1):
        for face in (-1, 1):
            C.add_box_to_bm(bm_frame, 0.036, H + 0.002, 0.038, side * 0.282, H * 0.5, face * 0.478)
            # Horizontal depth cross-bars tying rails to posts (top, mid, bottom)
            for by in (0.045, H * 0.5, H - 0.045):
                C.add_box_to_bm(bm_side, 0.032, 0.034, 0.064, side * 0.262, by, face * 0.432)
        # Side depth rails connecting front/rear posts
        for by in (0.025, H * 0.5, H - 0.025):
            C.add_box_to_bm(bm_frame, 0.022, 0.038, RACK_D - 0.06, side * 0.276, by, 0.0)

        # Two-piece removable side panels with recessed latch handles
        for py in (H * 0.25, H * 0.75):
            C.add_box_to_bm(bm_side, 0.014, H * 0.492, 0.916, side * 0.293, py, 0.0)
            C.add_box_to_bm(bm_frame, 0.004, H * 0.42, 0.85, side * 0.2985, py, 0.0)
            for lz in (-0.28, 0.28):
                C.add_box_to_bm(bm_dark, 0.004, 0.048, 0.092, side * 0.296, py + H * 0.16, lz)
                C.add_box_to_bm(bm_steel, 0.003, 0.014, 0.066, side * 0.2985, py + H * 0.16, lz)

        # Front & rear punched EIA-310 mounting rails (mounting face strictly ±0.420m)
        for face in (-1, 1):
            _build_punched_rail_bm(bm_steel, side, face)
            # Crisp UV-printed U number strip alongside each punched rail
            strip_x = side * 0.254
            strip_z = face * (RAIL_Z + 0.0012)
            C.add_quad_label(f"GEO_RAIL_RULER_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                             0.020, H, strip_x, H * 0.5, strip_z,
                             pal["rail_ruler"], parent=root, facing="+Z" if face > 0 else "-Z")

    # 4 heavy-duty swivel casters + 4 leveling feet — bottom EXACTLY at Y = -0.108m!
    for side in (-1, 1):
        for face in (-1, 1):
            cx = side * 0.238
            cz = face * 0.415
            # Top plate bolted under plinth (-0.060..-0.052)
            C.add_box_to_bm(bm_steel, 0.056, 0.008, 0.056, cx, -0.056, cz)
            # Caster fork (-0.088..-0.060)
            C.add_box_to_bm(bm_side, 0.036, 0.028, 0.032, cx, -0.074, cz)
            # Wheel radius 0.023m centered at Y=-0.085m => bottom EXACTLY -0.108m!
            C.add_cylinder(f"GEO_CASTER_WHEEL_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.023, 0.022, cx, -0.085, cz, "X", pal["rack_frame"], parent=root, segments=20, bevel=0.0015)
            C.add_cylinder(f"GEO_CASTER_HUB_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.008, 0.038, cx, -0.085, cz, "X", pal["galv_steel"], parent=root, segments=12)
            # Leveling foot pad bottom EXACTLY -0.108m (pad 0.012 high centered at -0.102m)
            fx, fz = side * 0.248, face * 0.340
            C.add_cylinder(f"GEO_LEVEL_PAD_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.020, 0.012, fx, -0.102, fz, "Y", pal["cavity_dark"], parent=root, segments=16)
            C.add_cylinder(f"GEO_LEVEL_STEM_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.006, 0.044, fx, -0.076, fz, "Y", pal["galv_steel"], parent=root, segments=10)

    # Roof brush cable entries (front & rear)
    for face in (-1, 1):
        C.add_box_to_bm(bm_side, 0.420, 0.012, 0.092, 0.0, H + 0.049, face * 0.340)
        C.add_box_to_bm(bm_dark, 0.390, 0.008, 0.068, 0.0, H + 0.053, face * 0.340)

    # Roof dual exhaust fans (ROT_FAN_ROOF_1/2)
    for i, fx in enumerate((-0.115, 0.115), start=1):
        C.add_fan_to_objects(f"ROT_FAN_ROOF_{i}", fx, H + 0.049, 0.0, 0.084, "Y",
                             pal["rack_frame"], pal["galv_steel"], pal["galv_steel"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)

    # Dual vertical 0U smart PDUs (strictly <=6 static materials total on rack!)
    for side in (-1, 1):
        px = side * 0.258
        pz = -0.340
        C.add_box_to_bm(bm_side, 0.042, H - 0.160, 0.046, px, H * 0.5, pz)
        # 20 recessed C13 outlets per 0U PDU
        for k in range(20):
            oy = 0.18 + k * 0.078
            if abs(oy - H * 0.5) < 0.06:
                continue  # Reserve space for PDU meter OLED window
            C.add_box_to_bm(bm_dark, 0.022, 0.028, 0.008, px - side * 0.004, oy, pz - 0.024)
        C.add_box(f"GEO_PDU_METER_{'A' if side < 0 else 'B'}", 0.028, 0.064, 0.004, px, H * 0.5, pz - 0.025,
                  pal["cavity_dark"], parent=root, bevel=0.0, weighted_normal=False)

    C._finalize_bm_obj("GEO_RACK_FRAME", bm_frame, pal["rack_frame"], root, bevel_w=0.0025, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_PANELS", bm_side, pal["rack_frame"], root, bevel_w=0.0020, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_RAILS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0, weighted_normal=True, uv_scale=2.5)
    C._finalize_bm_obj("GEO_RACK_CAVITY_TRIM", bm_dark, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    # Top cabinet nameplate badge
    badge_mat = C.make_label_material("MAT_RACK_BADGE", "silk_rack_badge.png", roughness=0.40, metallic=0.18)
    C.add_quad_label("BADGE_PLATE_RACK", 0.160, 0.030, -0.19, H + 0.023, 0.4995, badge_mat, parent=root, facing="+Z")

    # Separate hinged doors with exact hinge-axis origins (closed position default, outer face <= ±0.500m)
    door_h = H + 0.004
    _build_door_group("HINGE_DOOR_FRONT", (-0.292, H * 0.5, 0.483), 0.584, door_h, 0.014, +1, "+Z", pal, root)
    _build_door_group("HINGE_DOOR_REAR_L", (-0.292, H * 0.5, -0.483), 0.290, door_h, 0.014, +1, "-Z", pal, root)
    _build_door_group("HINGE_DOOR_REAR_R", (+0.292, H * 0.5, -0.483), 0.290, door_h, 0.014, -1, "-Z", pal, root)

    # Anchors for Rack3D / modular equipment
    C.add_anchor("PDU_0U_A_ANCHOR", -0.258, H * 0.5, -0.340, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_A", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("PDU_0U_B_ANCHOR", +0.258, H * 0.5, -0.340, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_B", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("ROOF_FAN_ANCHOR", 0.0, H + 0.049, 0.0, root,
                 {"component_type": "slot_anchor", "slot_id": "ROOF_FAN", "slot_kind": "roof_fan",
                  "orientation": "horizontal", "connection_face": "top"})

    extras = build_scene_extras()
    C.set_scene_extras(extras)
    C.save_blend(f"racks/{ASSET_KEY}.blend")

    if export:
        _, mn, mx, exact_dims = C.export_glb(f"{ASSET_KEY}.glb")
        exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
        if render_thumbs:
            tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
            C.render_asset_thumbnails_png(ASSET_KEY, exact_center, tuple(exact_dims), tmp_dir)

        # LOD1 (<=3000 tris, 2 mats) and LOD2 (<=300 tris, 1 mat) matching EXACT LOD0 bbox!
        C.export_lod_proxy_glb(
            f"{ASSET_KEY}.glb", "LOD1",
            tuple(exact_dims), exact_center,
            (0.14, 0.17, 0.21, 1.0), extras,
            sub_boxes=[
                ((0.54, H - 0.04, 0.008), (0.0, H * 0.5, mx[2] - 0.004), (0.08, 0.10, 0.13, 1.0)),
                ((0.44, 0.014, 0.006), (0.0, H + 0.022, mx[2] - 0.003), (0.08, 0.10, 0.13, 1.0)),
            ],
        )
        C.export_lod_proxy_glb(
            f"{ASSET_KEY}.glb", "LOD2",
            tuple(exact_dims), exact_center,
            (0.14, 0.17, 0.21, 1.0), extras,
        )
    return extras


if __name__ == "__main__":
    build_rack(export=True)
    print(f"Built {ASSET_KEY} LOD0/LOD1/LOD2")
