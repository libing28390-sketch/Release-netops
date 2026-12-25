"""Build all 7 Nexora RackVision v3.1 cabinet specifications (LOD0, LOD1, LOD2 + thumbnails + .blend).

Specifications (§6.1):
  1. rack_42u_600x1000   — 42U, 600x1000mm standard server/network cabinet
  2. rack_42u_600x1200   — 42U, 600x1200mm deep cabinet (+200mm rear chamber, dual 0U PDU mounts)
  3. rack_42u_800x1000   — 42U, 800x1000mm wide cabinet (+100mm L/R vertical cable ducts w/ comb fingers)
  4. rack_42u_800x1200   — 42U, 800x1200mm flagship wide+deep cabinet (cable ducts + deep rear chamber)
  5. rack_47u_600x1200   — 47U, 600x1200mm tall deep cabinet (2.089m internal, 3-piece side panels)
  6. rack_47u_800x1200   — 47U, 800x1200mm tall wide+deep flagship cabinet (47U + ducts + deep rear)
  7. rack_42u_open_frame — 42U, 600x800mm 4-post open frame (no side panels, no doors)

Coordinate contract (§2):
  - mountReference: "rack_u1_floor"
  - U1 bottom plane: Y = 0.000m (42U top = 1.8669m, 47U top = 2.08915m)
  - Casters & leveling feet bottom: Y = -0.108m (floorOffsetY = -0.108)
  - Inner rail mounting brackets slimmed to realistic L-shaped sheet metal (§14.2)
"""

from __future__ import annotations

from dataclasses import dataclass
import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

FLOOR_Y = -0.108
HOLE_X = C.HOLE_SPACING_X * 0.5  # 0.2325m


@dataclass(frozen=True)
class RackSpec:
    asset_key: str
    registry_key: str
    family: str
    total_u: int
    width_m: float
    depth_m: float
    width_class: str
    front_rail_z: float
    rear_rail_z: float
    is_open_frame: bool = False
    has_cable_ducts: bool = False
    has_deep_rear: bool = False
    heavy_casters: bool = False
    side_panel_sections: int = 2

    @property
    def internal_h(self) -> float:
        return self.total_u * C.U_M


RACK_SPECS: tuple[RackSpec, ...] = (
    RackSpec(
        asset_key="rack_42u_600x1000",
        registry_key="rack_42u_600x1000",
        family="rack_42u",
        total_u=42,
        width_m=0.600,
        depth_m=1.000,
        width_class="rack_600",
        front_rail_z=0.420,
        rear_rail_z=0.420,
        is_open_frame=False,
        has_cable_ducts=False,
        has_deep_rear=False,
        heavy_casters=False,
        side_panel_sections=2,
    ),
    RackSpec(
        asset_key="rack_42u_600x1200",
        registry_key="rack__42u_600_1200",
        family="rack_42u_deep",
        total_u=42,
        width_m=0.600,
        depth_m=1.200,
        width_class="rack_600",
        front_rail_z=0.510,
        rear_rail_z=0.330,
        is_open_frame=False,
        has_cable_ducts=False,
        has_deep_rear=True,
        heavy_casters=False,
        side_panel_sections=2,
    ),
    RackSpec(
        asset_key="rack_42u_800x1000",
        registry_key="rack__42u_800_1000",
        family="rack_42u_wide",
        total_u=42,
        width_m=0.800,
        depth_m=1.000,
        width_class="rack_800",
        front_rail_z=0.420,
        rear_rail_z=0.420,
        is_open_frame=False,
        has_cable_ducts=True,
        has_deep_rear=False,
        heavy_casters=False,
        side_panel_sections=2,
    ),
    RackSpec(
        asset_key="rack_42u_800x1200",
        registry_key="rack__42u_800_1200",
        family="rack_42u_wide_deep",
        total_u=42,
        width_m=0.800,
        depth_m=1.200,
        width_class="rack_800",
        front_rail_z=0.510,
        rear_rail_z=0.330,
        is_open_frame=False,
        has_cable_ducts=True,
        has_deep_rear=True,
        heavy_casters=True,
        side_panel_sections=2,
    ),
    RackSpec(
        asset_key="rack_47u_600x1200",
        registry_key="rack__47u_600_1200",
        family="rack_47u_deep",
        total_u=47,
        width_m=0.600,
        depth_m=1.200,
        width_class="rack_600",
        front_rail_z=0.510,
        rear_rail_z=0.330,
        is_open_frame=False,
        has_cable_ducts=False,
        has_deep_rear=True,
        heavy_casters=True,
        side_panel_sections=3,
    ),
    RackSpec(
        asset_key="rack_47u_800x1200",
        registry_key="rack__47u_800_1200",
        family="rack_47u_wide_deep",
        total_u=47,
        width_m=0.800,
        depth_m=1.200,
        width_class="rack_800",
        front_rail_z=0.510,
        rear_rail_z=0.330,
        is_open_frame=False,
        has_cable_ducts=True,
        has_deep_rear=True,
        heavy_casters=True,
        side_panel_sections=3,
    ),
    RackSpec(
        asset_key="rack_42u_open_frame",
        registry_key="rack__42u",
        family="rack_42u_open_frame",
        total_u=42,
        width_m=0.600,
        depth_m=0.800,
        width_class="open_frame",
        front_rail_z=0.360,
        rear_rail_z=0.360,
        is_open_frame=True,
        has_cable_ducts=False,
        has_deep_rear=False,
        heavy_casters=False,
        side_panel_sections=0,
    ),
)

RACK_SPEC_BY_KEY: dict[str, RackSpec] = {s.asset_key: s for s in RACK_SPECS}

# Backward-compatible module constants for rack_42u_600x1000
ASSET_KEY = "rack_42u_600x1000"
TOTAL_U = 42
RACK_W = 0.600
RACK_D = 1.000
H = TOTAL_U * C.U_M
RAIL_Z = C.RAIL_FACE_Z


def _get_rail_ruler_material(spec: RackSpec, pal: dict[str, bpy.types.Material]) -> bpy.types.Material:
    """Use native 47U UV ruler for 47U cabinets when texture exists, else 42U ruler."""
    if spec.total_u == 47 and (C.TEX_DIR / "rack_rail_47u.png").exists():
        return C.make_label_material("MAT_RAIL_RULER_47U", "rack_rail_47u.png", roughness=0.40, metallic=0.55)
    return pal["rail_ruler"]


def _build_punched_rail_bm(bm_steel: bmesh.types.BMesh, side: int, face: int,
                           total_u: int, rail_z_abs: float) -> None:
    """Real punched EIA-310 vertical rail with 3 square 9.5x9.5mm holes per U."""
    height = total_u * C.U_M
    rail_x_in = 0.2215
    rail_x_out = 0.2435
    hole_half = 0.00475
    z_thick = 0.0032
    z_center = face * (rail_z_abs - z_thick * 0.5)
    left_w = (HOLE_X - hole_half) - rail_x_in
    right_w = rail_x_out - (HOLE_X + hole_half)
    C.add_box_to_bm(bm_steel, left_w, height, z_thick, side * (rail_x_in + left_w * 0.5), height * 0.5, z_center)
    C.add_box_to_bm(bm_steel, right_w, height, z_thick, side * (HOLE_X + hole_half + right_w * 0.5), height * 0.5, z_center)
    # Return bend wall into cabinet
    C.add_box_to_bm(bm_steel, 0.0032, height, 0.032, side * (rail_x_out + 0.0016), height * 0.5, face * (rail_z_abs - 0.016))
    # Horizontal bridges between the 3 punched square holes in every U
    hole_ys_in_u = [0.00635, C.U_M * 0.5, C.U_M - 0.00635]
    hole_w = hole_half * 2.0
    for u in range(total_u):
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


def _add_slim_l_bracket_bm(bm: bmesh.types.BMesh, side: int, face: int,
                           by: float, rail_z_abs: float, half_w: float) -> None:
    """Slim L-shaped sheet metal rail mounting bracket (§14.2 fix, 3mm gauge steel)."""
    t = 0.0032
    x_in = 0.2465
    x_out = half_w - 0.025
    span_x = max(0.016, x_out - x_in)
    cx = side * (x_in + span_x * 0.5)
    z_rail_mid = face * (rail_z_abs - 0.018)
    # Horizontal top flange of L-angle (3.2mm thick, 24mm deep)
    C.add_box_to_bm(bm, span_x, t, 0.024, cx, by + 0.010, z_rail_mid)
    # Vertical stiffening web of L-angle (22mm tall, 3.2mm thick)
    C.add_box_to_bm(bm, span_x, 0.022, t, cx, by, z_rail_mid - face * 0.0104)
    # Inner return tab bolting to rail return flange
    C.add_box_to_bm(bm, t, 0.024, 0.024, side * (x_in + t * 0.5), by, z_rail_mid)


def _build_vertical_cable_duct_bm(bm_side: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                                  side: int, spec: RackSpec) -> None:
    """Build +100mm vertical cable management duct with real comb fingers for 800mm wide racks."""
    height = spec.internal_h
    duct_h = height - 0.080
    duct_cy = height * 0.5
    # Channel sits in the +100mm space between 19" rail (0.245m) and outer side frame (0.375m)
    duct_x_inner = 0.258
    duct_x_outer = 0.362
    duct_w = duct_x_outer - duct_x_inner  # ~104mm wide cable bay
    duct_cx = side * (duct_x_inner + duct_w * 0.5)
    duct_z_back = spec.front_rail_z - 0.092
    duct_z_front = spec.front_rail_z - 0.016
    duct_d = duct_z_front - duct_z_back  # ~76mm deep channel
    duct_cz = (duct_z_back + duct_z_front) * 0.5

    # Vertical sheet-metal back spine & outer wall
    C.add_box_to_bm(bm_side, duct_w, duct_h, 0.003, duct_cx, duct_cy, duct_z_back)
    C.add_box_to_bm(bm_side, 0.003, duct_h, duct_d, side * duct_x_outer, duct_cy, duct_cz)
    # Front slim hinged cover strip along outer half of duct
    C.add_box_to_bm(bm_side, 0.036, duct_h, 0.003, side * (duct_x_outer - 0.020), duct_cy, duct_z_front)

    # Comb fingers along inner edge facing the 19" equipment rails (14 fingers on 42U, 16 on 47U)
    finger_count = 16 if spec.total_u >= 47 else 14
    y_start = 0.085
    y_end = height - 0.085
    step = (y_end - y_start) / max(1, finger_count - 1)
    finger_len = 0.044
    finger_fx = side * (duct_x_inner + finger_len * 0.5)
    for i in range(finger_count):
        fy = y_start + i * step
        # Comb finger tine extending toward front rail plane
        C.add_box_to_bm(bm_dark, finger_len, 0.008, 0.056, finger_fx, fy, duct_cz + 0.008)
        # Small front retaining lip at tip of finger to keep patch cords seated
        C.add_box_to_bm(bm_dark, 0.006, 0.014, 0.005, side * (duct_x_inner + 0.004), fy, duct_z_front - 0.003)

    # Top & bottom cable pass-through brush cutouts in the +100mm bay
    C.add_box_to_bm(bm_dark, 0.068, 0.008, 0.060, duct_cx, height + 0.049, duct_cz)
    C.add_box_to_bm(bm_dark, 0.068, 0.008, 0.060, duct_cx, -0.002, duct_cz)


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

    cx = direction_x * (width * 0.5)
    stile = 0.046
    top_bot = 0.056
    frame_bm = bmesh.new()
    C.add_box_to_bm(frame_bm, stile, height, depth, direction_x * (stile * 0.5), 0.0, 0.0)
    C.add_box_to_bm(frame_bm, stile, height, depth, direction_x * (width - stile * 0.5), 0.0, 0.0)
    C.add_box_to_bm(frame_bm, width - stile * 2.0, top_bot, depth, cx, height * 0.5 - top_bot * 0.5, 0.0)
    C.add_box_to_bm(frame_bm, width - stile * 2.0, top_bot, depth, cx, -height * 0.5 + top_bot * 0.5, 0.0)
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
        C.add_cylinder(f"GEO_{name}_HINGE_{int((hy + 1.5) * 100)}", 0.0055, 0.044, 0.0, hy, 0.0, "Y",
                       pal["galv_steel"], parent=hinge, segments=10)
    return hinge


def build_scene_extras(spec: RackSpec | None = None) -> dict:
    if spec is None:
        spec = RACK_SPEC_BY_KEY[ASSET_KEY]
    height = spec.internal_h
    half_d = spec.depth_m * 0.5
    pdu_z = -0.425 if spec.has_deep_rear else (-0.340 if not spec.is_open_frame else -0.310)
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": spec.asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": spec.family,
        "category": "rack",
        "lodTier": "LOD0",
        "heightU": spec.total_u,
        "widthClass": spec.width_class,
        "dimensionsM": [spec.width_m, height + 0.165, spec.depth_m],
        "mountReference": "rack_u1_floor",
        "railFaceZ": spec.front_rail_z,
        "floorOffsetY": FLOOR_Y,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
        "hasBuiltInDoors": not spec.is_open_frame,
        "focusZones": {
            "leds": {"center": [0.0, height + 0.022, half_d - 0.005], "face": "front", "distanceM": 0.65},
            "ports": {"center": [0.0, height * 0.5, spec.front_rail_z], "face": "front", "distanceM": 1.65},
            "uplinks": {"center": [0.0, height - 0.12, spec.front_rail_z], "face": "front", "distanceM": 0.80},
            "psu": {"center": [0.0, height * 0.5, pdu_z], "face": "rear", "distanceM": 1.40},
        },
    }


def _build_open_frame_rack(spec: RackSpec, root: bpy.types.Object, pal: dict[str, bpy.types.Material]) -> None:
    """Build 42U 600x800mm 4-post open frame rack (no side panels, no doors, heavy bolted base)."""
    height = spec.internal_h
    half_w = spec.width_m * 0.5
    half_d = spec.depth_m * 0.5

    bm_frame = bmesh.new()
    bm_side = bmesh.new()
    bm_internal = bmesh.new()
    bm_steel = bmesh.new()
    bm_dark = bmesh.new()

    # Heavy-duty welded steel perimeter base channels (Y: -0.056..0.000)
    base_h = 0.048
    base_cy = -0.025
    # Left & right longitudinal base beams
    for side in (-1, 1):
        C.add_box_to_bm(bm_frame, 0.052, base_h, spec.depth_m, side * (half_w - 0.026), base_cy, 0.0)
        # Top longitudinal tie beams (above 42U)
        C.add_box_to_bm(bm_frame, 0.044, 0.040, spec.depth_m, side * (half_w - 0.022), height + 0.021, 0.0)
    # Front & rear base cross-beams + top cross-beams
    for face in (-1, 1):
        C.add_box_to_bm(bm_frame, spec.width_m - 0.100, base_h, 0.052, 0.0, base_cy, face * (half_d - 0.026))
        C.add_box_to_bm(bm_frame, spec.width_m - 0.084, 0.040, 0.044, 0.0, height + 0.021, face * (half_d - 0.022))
        # Structural corner gussets on base for open-frame rigidity
        for side in (-1, 1):
            C.add_box_to_bm(bm_side, 0.056, 0.012, 0.056, side * (half_w - 0.068), -0.046, face * (half_d - 0.068))

    # 4 heavy-duty vertical posts + punched EIA-310 rails + slim L-brackets + side depth ties
    ruler_mat = _get_rail_ruler_material(spec, pal)
    for side in (-1, 1):
        # Side depth tie rails connecting front & rear posts (top, mid, bottom)
        for by in (0.040, height * 0.5, height - 0.040):
            C.add_box_to_bm(bm_frame, 0.018, 0.032, spec.depth_m - 0.072, side * (half_w - 0.020), by, 0.0)

        for face in (-1, 1):
            rail_z_abs = spec.front_rail_z if face > 0 else spec.rear_rail_z
            # Structural vertical C-post behind/beside each punched rail
            C.add_box_to_bm(bm_frame, 0.034, height + 0.002, 0.036, side * (half_w - 0.020), height * 0.5, face * (half_d - 0.022))
            # Slim L-shaped rail mounting brackets (§14.2)
            for by in (0.045, height * 0.5, height - 0.045):
                _add_slim_l_bracket_bm(bm_internal, side, face, by, rail_z_abs, half_w)
            # Real punched 42U EIA-310 mounting rail
            _build_punched_rail_bm(bm_steel, side, face, spec.total_u, rail_z_abs)
            # Crisp UV-printed U number strip
            strip_x = side * 0.254
            strip_z = face * (rail_z_abs + 0.0012)
            C.add_quad_label(f"GEO_RAIL_RULER_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                             0.020, height, strip_x, height * 0.5, strip_z,
                             ruler_mat, parent=root, facing="+Z" if face > 0 else "-Z")

        # Open-frame side vertical cable management D-rings (8 per side on front upright)
        for k in range(8):
            ry = 0.14 + k * ((height - 0.28) / 7.0)
            rx = side * (half_w - 0.012)
            rz = spec.front_rail_z - 0.045
            C.add_box_to_bm(bm_dark, 0.004, 0.010, 0.046, rx, ry, rz)
            C.add_box_to_bm(bm_dark, 0.018, 0.010, 0.004, rx - side * 0.009, ry, rz + 0.021)
            C.add_box_to_bm(bm_dark, 0.018, 0.010, 0.004, rx - side * 0.009, ry, rz - 0.021)

        # Rear 0U PDU vertical mounting strip
        C.add_box_to_bm(bm_internal, 0.004, height - 0.140, 0.036, side * (half_w - 0.036), height * 0.5, -spec.rear_rail_z + 0.055)

    # 4 heavy-duty leveling feet + anchor bolt pads — bottom EXACTLY at Y = -0.108m!
    for side in (-1, 1):
        for face in (-1, 1):
            fx = side * (half_w - 0.042)
            fz = face * (half_d - 0.048)
            C.add_box_to_bm(bm_steel, 0.058, 0.008, 0.058, fx, -0.053, fz)
            C.add_cylinder(f"GEO_LEVEL_PAD_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.024, 0.014, fx, -0.101, fz, "Y", pal["cavity_dark"], parent=root, segments=14)
            C.add_cylinder(f"GEO_LEVEL_STEM_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.008, 0.044, fx, -0.075, fz, "Y", pal["galv_steel"], parent=root, segments=10)

    # Top accent nameplate on front top cross-beam
    badge_mat = C.make_label_material("MAT_RACK_BADGE", "silk_rack_badge.png", roughness=0.40, metallic=0.18)
    C.add_quad_label("BADGE_PLATE_RACK", 0.160, 0.028, -0.16, height + 0.021, half_d + 0.0006, badge_mat, parent=root, facing="+Z")

    C._finalize_bm_obj("GEO_RACK_FRAME", bm_frame, pal["rack_frame"], root, bevel_w=0.0022, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_PANELS", bm_side, pal["rack_frame"], root, bevel_w=0.0018, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_INTERNALS", bm_internal, pal["rack_frame"], root, bevel_w=0.0, weighted_normal=False, uv_scale=2.0)
    C._finalize_bm_obj("GEO_RACK_RAILS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0, weighted_normal=True, uv_scale=2.5)
    C._finalize_bm_obj("GEO_RACK_CAVITY_TRIM", bm_dark, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    # Open frame anchors (§6.1: PDU_0U & CABLE_DUCT_L/R)
    C.add_anchor("PDU_0U_A_ANCHOR", -(half_w - 0.042), height * 0.5, -spec.rear_rail_z + 0.055, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_A", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("PDU_0U_B_ANCHOR", +(half_w - 0.042), height * 0.5, -spec.rear_rail_z + 0.055, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_B", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("CABLE_DUCT_L_ANCHOR", -(half_w - 0.015), height * 0.5, spec.front_rail_z - 0.045, root,
                 {"component_type": "slot_anchor", "slot_id": "CABLE_DUCT_L", "slot_kind": "cable_duct",
                  "orientation": "vertical", "connection_face": "front"})
    C.add_anchor("CABLE_DUCT_R_ANCHOR", +(half_w - 0.015), height * 0.5, spec.front_rail_z - 0.045, root,
                 {"component_type": "slot_anchor", "slot_id": "CABLE_DUCT_R", "slot_kind": "cable_duct",
                  "orientation": "vertical", "connection_face": "front"})


def _build_enclosed_rack(spec: RackSpec, root: bpy.types.Object, pal: dict[str, bpy.types.Material]) -> None:
    """Build enclosed cabinet (600/800mm wide, 1000/1200mm deep, 42U/47U)."""
    height = spec.internal_h
    rack_w = spec.width_m
    rack_d = spec.depth_m
    half_w = rack_w * 0.5
    half_d = rack_d * 0.5
    top_cap_h = 0.050 if spec.total_u >= 47 else 0.044
    top_cap_cy = height + top_cap_h * 0.5 + 0.001

    bm_frame = bmesh.new()
    bm_side = bmesh.new()
    bm_internal = bmesh.new()
    bm_steel = bmesh.new()
    bm_dark = bmesh.new()

    # 1. Plinth base (sits right beneath U1=0 down to -0.056m, casters down to -0.108m)
    C.add_box_to_bm(bm_frame, rack_w, 0.044, rack_d, 0.0, -0.023, 0.0)
    C.add_box_to_bm(bm_frame, rack_w - 0.024, 0.016, rack_d - 0.024, 0.0, -0.052, 0.0)
    # Top cap (reinforced slightly thicker on 47U)
    C.add_box_to_bm(bm_frame, rack_w, top_cap_h, rack_d, 0.0, top_cap_cy, 0.0)
    # Recessed front accent brow strip
    brow_w = rack_w - 0.080
    C.add_box_to_bm(bm_dark, brow_w, 0.024, 0.008, 0.0, top_cap_cy, half_d - 0.003)
    C.add_box("GEO_TOP_ACCENT_STRIP", brow_w - 0.080, 0.004, 0.002, 0.0, top_cap_cy, half_d - 0.001,
              pal["galv_steel"], parent=root, bevel=0.0, weighted_normal=False)

    # 2. Corner structural steel posts, side depth rails, removable side panels, punched rails & slim L-brackets
    ruler_mat = _get_rail_ruler_material(spec, pal)
    bracket_ys = (0.045, height * 0.34, height * 0.66, height - 0.045) if spec.total_u >= 47 else (0.045, height * 0.5, height - 0.045)
    side_rail_ys = (0.025, height * 0.34, height * 0.66, height - 0.025) if spec.total_u >= 47 else (0.025, height * 0.5, height - 0.025)

    for side in (-1, 1):
        for face in (-1, 1):
            C.add_box_to_bm(bm_frame, 0.036, height + 0.002, 0.038, side * (half_w - 0.018), height * 0.5, face * (half_d - 0.022))
            rail_z_abs = spec.front_rail_z if face > 0 else spec.rear_rail_z
            # §14.2 fix: slim L-shaped sheet metal brackets tying rails to side depth rails
            for by in bracket_ys:
                _add_slim_l_bracket_bm(bm_internal, side, face, by, rail_z_abs, half_w)

        # Side depth rails connecting front/rear posts
        for by in side_rail_ys:
            C.add_box_to_bm(bm_frame, 0.022, 0.034, rack_d - 0.060, side * (half_w - 0.024), by, 0.0)

        # Removable side panels (2-piece on 42U, 3-piece on 47U) with recessed latch handles
        n_sec = spec.side_panel_sections
        sec_h = height / n_sec
        panel_d = rack_d - 0.084
        trim_d = rack_d - 0.150
        latch_z = rack_d * 0.28
        for s_idx in range(n_sec):
            py = (s_idx + 0.5) * sec_h
            C.add_box_to_bm(bm_side, 0.014, sec_h - 0.012, panel_d, side * (half_w - 0.007), py, 0.0)
            C.add_box_to_bm(bm_frame, 0.004, sec_h * 0.84, trim_d, side * (half_w - 0.0015), py, 0.0)
            for lz in (-latch_z, latch_z):
                C.add_box_to_bm(bm_dark, 0.004, 0.044, 0.088, side * (half_w - 0.004), py + sec_h * 0.30, lz)
                C.add_box_to_bm(bm_steel, 0.003, 0.012, 0.062, side * (half_w - 0.0015), py + sec_h * 0.30, lz)

        # Front & rear punched EIA-310 mounting rails
        for face in (-1, 1):
            rail_z_abs = spec.front_rail_z if face > 0 else spec.rear_rail_z
            _build_punched_rail_bm(bm_steel, side, face, spec.total_u, rail_z_abs)
            strip_x = side * 0.254
            strip_z = face * (rail_z_abs + 0.0012)
            C.add_quad_label(f"GEO_RAIL_RULER_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                             0.020, height, strip_x, height * 0.5, strip_z,
                             ruler_mat, parent=root, facing="+Z" if face > 0 else "-Z")

        # 800mm wide vertical cable management ducts (CABLE_DUCT_L/R) with comb fingers
        if spec.has_cable_ducts:
            _build_vertical_cable_duct_bm(bm_internal, bm_dark, side, spec)

    # 3. Heavy-duty swivel casters + leveling feet — bottom EXACTLY at Y = -0.108m!
    caster_x_abs = half_w - 0.062
    caster_z_abs = half_d - 0.085
    wheel_w = 0.032 if spec.heavy_casters else 0.022
    fork_w = 0.046 if spec.heavy_casters else 0.036
    for side in (-1, 1):
        for face in (-1, 1):
            cx = side * caster_x_abs
            cz = face * caster_z_abs
            C.add_box_to_bm(bm_steel, 0.062 if spec.heavy_casters else 0.056, 0.008, 0.062 if spec.heavy_casters else 0.056, cx, -0.056, cz)
            C.add_box_to_bm(bm_side, fork_w, 0.028, 0.034, cx, -0.074, cz)
            # Wheel radius 0.023m centered at Y=-0.085m => bottom EXACTLY -0.108m!
            C.add_cylinder(f"GEO_CASTER_WHEEL_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.023, wheel_w, cx, -0.085, cz, "X", pal["rack_frame"], parent=root, segments=16, bevel=0.0015)
            C.add_cylinder(f"GEO_CASTER_HUB_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.008, wheel_w + 0.016, cx, -0.085, cz, "X", pal["galv_steel"], parent=root, segments=10)
            # Leveling foot pad bottom EXACTLY -0.108m
            fx, fz = side * (half_w - 0.052), face * (half_d - 0.160)
            C.add_cylinder(f"GEO_LEVEL_PAD_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.022 if spec.heavy_casters else 0.020, 0.012, fx, -0.102, fz, "Y", pal["cavity_dark"], parent=root, segments=14)
            C.add_cylinder(f"GEO_LEVEL_STEM_{'L' if side < 0 else 'R'}_{'F' if face > 0 else 'R'}",
                           0.006, 0.044, fx, -0.076, fz, "Y", pal["galv_steel"], parent=root, segments=10)

    # 4. Roof brush cable entries (front & rear) + dual roof exhaust fans (ROT_FAN_ROOF_1/2)
    roof_top_y = height + top_cap_h + 0.004
    brush_w = rack_w - 0.180
    brush_z = half_d - 0.160
    for face in (-1, 1):
        C.add_box_to_bm(bm_side, brush_w, 0.012, 0.092, 0.0, roof_top_y, face * brush_z)
        C.add_box_to_bm(bm_dark, brush_w - 0.030, 0.008, 0.068, 0.0, roof_top_y + 0.004, face * brush_z)

    fan_offset_x = 0.145 if spec.width_m >= 0.78 else 0.115
    for i, fx in enumerate((-fan_offset_x, fan_offset_x), start=1):
        C.add_fan_to_objects(f"ROT_FAN_ROOF_{i}", fx, roof_top_y, 0.0, 0.084, "Y",
                             pal["rack_frame"], pal["galv_steel"], pal["galv_steel"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)

    # 5. Vertical 0U smart PDUs + 1200mm deep rear chamber (+200mm) dual PDU mounts & horizontal cable bars
    pdu_x_abs = (half_w - 0.046) if spec.has_cable_ducts else (half_w - 0.042)
    pdu_z = -0.425 if spec.has_deep_rear else -0.340
    outlet_count = 22 if spec.total_u >= 47 else 20
    outlet_step = (height - 0.360) / max(1, outlet_count - 1)
    for side in (-1, 1):
        px = side * pdu_x_abs
        C.add_box_to_bm(bm_internal, 0.042, height - 0.160, 0.046, px, height * 0.5, pdu_z)
        for k in range(outlet_count):
            oy = 0.18 + k * outlet_step
            if abs(oy - height * 0.5) < 0.06:
                continue
            C.add_box_to_bm(bm_dark, 0.022, 0.028, 0.008, px - side * 0.004, oy, pdu_z - 0.024)
        C.add_box(f"GEO_PDU_METER_{'A' if side < 0 else 'B'}", 0.028, 0.064, 0.004, px, height * 0.5, pdu_z - 0.025,
                  pal["cavity_dark"], parent=root, bevel=0.0, weighted_normal=False)

        if spec.has_deep_rear:
            # Secondary rear 0U PDU mounting bracket channel (dual-row PDU capacity in +200mm rear chamber)
            pdu2_z = -0.505
            C.add_box_to_bm(bm_steel, 0.004, height - 0.140, 0.048, side * (half_w - 0.026), height * 0.5, pdu2_z)
            # Bracket standoffs tying dual PDU channels to rear frame
            for by in (0.14, height * 0.5, height - 0.14):
                C.add_box_to_bm(bm_steel, 0.026, 0.018, 0.150, side * (half_w - 0.036), by, -0.465)

    if spec.has_deep_rear:
        # Rear horizontal cable management crossbars spanning the +200mm rear chamber
        bar_span = rack_w - 0.120
        for by in (height * 0.25, height * 0.50, height * 0.75):
            C.add_box_to_bm(bm_steel, bar_span, 0.004, 0.022, 0.0, by, -0.465)
            C.add_box_to_bm(bm_steel, bar_span, 0.018, 0.004, 0.0, by - 0.007, -0.456)
            # Lashing rings along horizontal cable bar
            for lx in (-0.16, 0.0, 0.16):
                C.add_box_to_bm(bm_dark, 0.016, 0.024, 0.008, lx, by + 0.010, -0.474)

    C._finalize_bm_obj("GEO_RACK_FRAME", bm_frame, pal["rack_frame"], root, bevel_w=0.0024, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_PANELS", bm_side, pal["rack_frame"], root, bevel_w=0.0018, bevel_segs=2, uv_scale=1.6)
    C._finalize_bm_obj("GEO_RACK_INTERNALS", bm_internal, pal["rack_frame"], root, bevel_w=0.0, weighted_normal=False, uv_scale=2.0)
    C._finalize_bm_obj("GEO_RACK_RAILS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0, weighted_normal=True, uv_scale=2.5)
    C._finalize_bm_obj("GEO_RACK_CAVITY_TRIM", bm_dark, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)

    # 6. Top cabinet nameplate badge
    badge_mat = C.make_label_material("MAT_RACK_BADGE", "silk_rack_badge.png", roughness=0.40, metallic=0.18)
    C.add_quad_label("BADGE_PLATE_RACK", 0.160, 0.030, -(half_w - 0.110), top_cap_cy, half_d - 0.0005, badge_mat, parent=root, facing="+Z")

    # 7. Separate hinged doors with exact hinge-axis origins (closed default, outer face <= ±half_d)
    door_h = height + 0.004
    hinge_x = half_w - 0.008
    hinge_z = half_d - 0.017
    front_door_w = rack_w - 0.016
    rear_door_w = (rack_w - 0.020) * 0.5
    _build_door_group("HINGE_DOOR_FRONT", (-hinge_x, height * 0.5, +hinge_z), front_door_w, door_h, 0.014, +1, "+Z", pal, root)
    _build_door_group("HINGE_DOOR_REAR_L", (-hinge_x, height * 0.5, -hinge_z), rear_door_w, door_h, 0.014, +1, "-Z", pal, root)
    _build_door_group("HINGE_DOOR_REAR_R", (+hinge_x, height * 0.5, -hinge_z), rear_door_w, door_h, 0.014, -1, "-Z", pal, root)

    # 8. Required Rack3D slot anchors
    C.add_anchor("PDU_0U_A_ANCHOR", -pdu_x_abs, height * 0.5, pdu_z, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_A", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("PDU_0U_B_ANCHOR", +pdu_x_abs, height * 0.5, pdu_z, root,
                 {"component_type": "slot_anchor", "slot_id": "PDU_0U_B", "slot_kind": "pdu_0u",
                  "orientation": "vertical", "connection_face": "rear"}, facing="-Z")
    C.add_anchor("ROOF_FAN_ANCHOR", 0.0, roof_top_y, 0.0, root,
                 {"component_type": "slot_anchor", "slot_id": "ROOF_FAN", "slot_kind": "roof_fan",
                  "orientation": "horizontal", "connection_face": "top"})
    if spec.has_cable_ducts:
        duct_x = 0.310
        duct_z = spec.front_rail_z - 0.054
        C.add_anchor("CABLE_DUCT_L_ANCHOR", -duct_x, height * 0.5, duct_z, root,
                     {"component_type": "slot_anchor", "slot_id": "CABLE_DUCT_L", "slot_kind": "cable_duct",
                      "orientation": "vertical", "connection_face": "front"})
        C.add_anchor("CABLE_DUCT_R_ANCHOR", +duct_x, height * 0.5, duct_z, root,
                     {"component_type": "slot_anchor", "slot_id": "CABLE_DUCT_R", "slot_kind": "cable_duct",
                      "orientation": "vertical", "connection_face": "front"})


def build_rack_spec(spec: RackSpec, export: bool = True, render_thumbs: bool = False) -> dict:
    """Build a single cabinet specification, save .blend, and optionally export LOD0/1/2 + thumbnails."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    if spec.is_open_frame:
        _build_open_frame_rack(spec, root, pal)
    else:
        _build_enclosed_rack(spec, root, pal)

    extras = build_scene_extras(spec)
    C.set_scene_extras(extras)
    C.save_blend(f"racks/{spec.asset_key}.blend")

    if export:
        _, mn, mx, exact_dims = C.export_glb(f"{spec.asset_key}.glb")
        exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
        if render_thumbs:
            tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
            C.render_asset_thumbnails_png(spec.asset_key, exact_center, tuple(exact_dims), tmp_dir)

        height = spec.internal_h
        sub_boxes = None if spec.is_open_frame else [
            ((spec.width_m - 0.06, height - 0.04, 0.008), (0.0, height * 0.5, mx[2] - 0.004), (0.08, 0.10, 0.13, 1.0)),
            ((spec.width_m - 0.16, 0.014, 0.006), (0.0, height + 0.022, mx[2] - 0.003), (0.08, 0.10, 0.13, 1.0)),
        ]
        C.export_lod_proxy_glb(
            f"{spec.asset_key}.glb", "LOD1",
            tuple(exact_dims), exact_center,
            (0.14, 0.17, 0.21, 1.0), extras,
            sub_boxes=sub_boxes,
        )
        C.export_lod_proxy_glb(
            f"{spec.asset_key}.glb", "LOD2",
            tuple(exact_dims), exact_center,
            (0.14, 0.17, 0.21, 1.0), extras,
        )
    return extras


def build_rack(export: bool = True, render_thumbs: bool = False) -> dict:
    """Backward-compatible entrypoint building rack_42u_600x1000."""
    return build_rack_spec(RACK_SPEC_BY_KEY[ASSET_KEY], export=export, render_thumbs=render_thumbs)


def build_all_racks(export: bool = True, render_thumbs: bool = False) -> list[dict]:
    """Build all 7 Phase 2 rack specifications."""
    results: list[dict] = []
    for spec in RACK_SPECS:
        print(f"=== Building {spec.asset_key} ({spec.total_u}U {int(spec.width_m*1000)}x{int(spec.depth_m*1000)}mm) ===")
        results.append(build_rack_spec(spec, export=export, render_thumbs=render_thumbs))
    return results


if __name__ == "__main__":
    build_all_racks(export=True, render_thumbs=False)
    print(f"Built {len(RACK_SPECS)} racks LOD0/LOD1/LOD2")
