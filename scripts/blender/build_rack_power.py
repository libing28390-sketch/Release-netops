"""Build Phase 2 rack power distribution & switching accessories (v3.1).

Covers all 11 rack power assets from docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §6.2:
  Horizontal 1U PDUs (mountReference="front_rail", full_19in, H=0.04355m):
    1. rack__1u_8_c13_pdu                 — 1U 8x IEC C13 horizontal PDU
    2. rack__1u_6_8_pdu                   — 1U 8-port GB-5-hole (国标五孔) horizontal PDU
  Vertical 0U PDUs (mountReference="anchor_origin", aligned to rack PDU_0U_A/B):
    3. generic_pdu_0u                     — 0U 20x C13 + 4x C19 standard vertical PDU
    4. rack__0u_16_c13_pdu                — 0U 16x C13 vertical PDU
    5. rack__0u_24_c13_pdu                — 0U 24x C13 vertical PDU
    6. rack__0u_32_c13_c19_pdu            — 0U 24x C13 + 8x C19 mixed high-density PDU (with HMI meter)
  Smart 1U PDUs (mountReference="front_rail", HMI_SCREEN ammeter + status LEDs):
    7. rack__pdu_metered                  — 1U Metered Smart PDU (8x C13 + HMI_SCREEN_METER + mgmt port)
    8. rack__pdu_switched                 — 1U Switched Smart PDU (8x C13 + per-outlet relay LEDs + HMI_SCREEN_METER)
  Power Switching & DC (mountReference="front_rail", dual POWER_INLET_*_ANCHOR):
    9. rack__ats                          — 1U Automatic Transfer Switch (dual rear C20 inlets, front mimic HMI + 8x C13 + 1x C19)
   10. rack__sts                          — 1U Static Transfer Switch (solid-state heatsink chassis, dual rear inlets, mimic HMI)
   11. rack__1u_dc_power_distribution_unit — 1U -48V DC Power Distribution Unit (dual rear DC A/B busbar inlets, front dual MCB banks + HMI)

All assets:
  - +Y up, +Z front (export_yup=True)
  - Zero read_factory_settings() calls
  - Cycles CPU studio thumbnails (_front, _rear, _thumb)
  - Strictly <=5 static materials, <=2 dynamic LED materials, zero Draco/KTX2/KHR_texture_transform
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

H_1U = C.U_M - 0.0009  # 0.04355m
RAIL_Z = C.RAIL_FACE_Z  # 0.420m
TMP_THUMB_DIR = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"


# ---------------------------------------------------------------------------
# Authentic Power Hardware Geometry Helpers
# ---------------------------------------------------------------------------

def _add_c13_outlet_bm(
    bm_rim: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    facing: str = "+Z",
    vertical_layout: bool = False,
) -> None:
    """Append an authentic recessed IEC 60320 C13 female outlet (beveled rim + dark throat + 3 slot apertures)."""
    s = 1.0 if facing == "+Z" else -1.0
    ow, oh = (0.020, 0.028) if vertical_layout else (0.028, 0.020)
    iw, ih = ow - 0.004, oh - 0.004
    p = C.bl_pos(gx, gy, gz_face)
    C.add_frame_ring_bm(bm_rim, p.x, p.y - s * 0.0014, p.z, ow, oh, iw, ih, 0.0034, facing=facing)
    # Recessed dark back plate
    C.add_box_to_bm(bm_cav, iw + 0.0004, ih + 0.0004, 0.0010, gx, gy, gz_face + s * 0.0004)
    # Chamfered top-corner key blocks (C13 trapezoidal silhouette)
    if not vertical_layout:
        for sx in (-1, 1):
            C.add_box_to_bm(bm_rim, 0.0034, 0.0034, 0.0026, gx + sx * (iw * 0.5 - 0.0016), gy + (ih * 0.5 - 0.0016), gz_face + s * 0.0016)
        # 3 rectangular socket pin slots (top center earth, bottom left/right L & N)
        slots = [(0.0, 0.0036, 0.0024, 0.0046), (-0.0064, -0.0026, 0.0024, 0.0046), (0.0064, -0.0026, 0.0024, 0.0046)]
    else:
        for sy in (-1, 1):
            C.add_box_to_bm(bm_rim, 0.0034, 0.0034, 0.0026, gx - (iw * 0.5 - 0.0016), gy + sy * (ih * 0.5 - 0.0016), gz_face + s * 0.0016)
        slots = [(-0.0036, 0.0, 0.0046, 0.0024), (0.0026, -0.0064, 0.0046, 0.0024), (0.0026, 0.0064, 0.0046, 0.0024)]
    for dx, dy, sw, sh in slots:
        C.add_box_to_bm(bm_rim, sw + 0.0012, sh + 0.0012, 0.0014, gx + dx, gy + dy, gz_face + s * 0.0012)
        C.add_box_to_bm(bm_cav, sw, sh, 0.0016, gx + dx, gy + dy, gz_face + s * 0.0015)


def _add_c19_outlet_bm(
    bm_rim: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    facing: str = "+Z",
) -> None:
    """Append an authentic recessed IEC 60320 C19 16A/20A female outlet (horizontal blade slots)."""
    s = 1.0 if facing == "+Z" else -1.0
    ow, oh = 0.034, 0.025
    iw, ih = ow - 0.0044, oh - 0.0044
    p = C.bl_pos(gx, gy, gz_face)
    C.add_frame_ring_bm(bm_rim, p.x, p.y - s * 0.0016, p.z, ow, oh, iw, ih, 0.0038, facing=facing)
    C.add_box_to_bm(bm_cav, iw + 0.0004, ih + 0.0004, 0.0010, gx, gy, gz_face + s * 0.0005)
    # 3 horizontal blade apertures (center top earth, bottom left/right L & N)
    for dx, dy in [(0.0, 0.0048), (-0.0076, -0.0038), (0.0076, -0.0038)]:
        C.add_box_to_bm(bm_rim, 0.0068, 0.0034, 0.0014, gx + dx, gy + dy, gz_face + s * 0.0014)
        C.add_box_to_bm(bm_cav, 0.0056, 0.0022, 0.0018, gx + dx, gy + dy, gz_face + s * 0.0017)


def _add_gb5_outlet_bm(
    bm_rim: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    facing: str = "+Z",
) -> None:
    """Append a GB 2099.1 / GB 1002 5-hole (国标五孔) PDU socket module."""
    s = 1.0 if facing == "+Z" else -1.0
    ow, oh = 0.038, 0.034
    iw, ih = ow - 0.0040, oh - 0.0040
    p = C.bl_pos(gx, gy, gz_face)
    # Raised square module border + inner faceplate recess
    C.add_frame_ring_bm(bm_rim, p.x, p.y - s * 0.0015, p.z, ow, oh, iw, ih, 0.0032, facing=facing)
    C.add_box_to_bm(bm_rim, iw - 0.001, ih - 0.001, 0.0012, gx, gy, gz_face + s * 0.0012)
    # Top 2-pin flat vertical slots (| |)
    for sx in (-0.0062, 0.0062):
        C.add_box_to_bm(bm_cav, 0.0022, 0.0068, 0.0020, gx + sx, gy + 0.0074, gz_face + s * 0.0018)
    # Bottom 3-pin earth (center vertical) + angled L/N slots
    C.add_box_to_bm(bm_cav, 0.0022, 0.0072, 0.0020, gx, gy - 0.0014, gz_face + s * 0.0018)
    for sx, ang in ((-0.0072, math.radians(30)), (0.0072, -math.radians(30))):
        pos = C.bl_pos(gx + sx, gy - 0.0086, gz_face + s * 0.0018)
        mat = Matrix.Translation(pos) @ Matrix.Rotation(ang, 4, "Y") @ Matrix.Diagonal((0.0022, 0.0020, 0.0068, 1.0))
        bmesh.ops.create_cube(bm_cav, size=1.0, matrix=mat)


def _add_power_inlet_bm(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    kind: str = "c14",
    facing: str = "-Z",
) -> None:
    """Append a recessed IEC C14 or C20 power inlet with 3 pins."""
    s = 1.0 if facing == "+Z" else -1.0
    ow, oh = (0.035, 0.026) if kind == "c20" else (0.029, 0.022)
    iw, ih = ow - 0.0044, oh - 0.0044
    p = C.bl_pos(gx, gy, gz_face)
    C.add_frame_ring_bm(bm_metal, p.x, p.y - s * 0.0016, p.z, ow, oh, iw, ih, 0.0038, facing=facing)
    C.add_box_to_bm(bm_cav, iw + 0.0004, ih + 0.0004, 0.0012, gx, gy, gz_face + s * 0.0005)
    if kind == "c20":
        pins = [(0.0, 0.0048, 0.0050, 0.0020), (-0.0074, -0.0036, 0.0050, 0.0020), (0.0074, -0.0036, 0.0050, 0.0020)]
    else:
        pins = [(0.0, 0.0038, 0.0022, 0.0044), (-0.0066, -0.0028, 0.0022, 0.0044), (0.0066, -0.0028, 0.0022, 0.0044)]
    for dx, dy, pw, ph in pins:
        C.add_box_to_bm(bm_metal, pw, ph, 0.0034, gx + dx, gy + dy, gz_face + s * 0.0020)


def _add_breaker_bm(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_accent: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    w: float = 0.018, h: float = 0.026,
    facing: str = "+Z",
) -> None:
    """Append a hydraulic-magnetic circuit breaker with protective guard ears and toggle."""
    s = 1.0 if facing == "+Z" else -1.0
    p = C.bl_pos(gx, gy, gz_face)
    C.add_frame_ring_bm(bm_cav, p.x, p.y - s * 0.0016, p.z, w, h, w - 0.004, h - 0.004, 0.0036, facing=facing)
    C.add_box_to_bm(bm_cav, w - 0.004, h - 0.004, 0.0012, gx, gy, gz_face + s * 0.0005)
    # Raised rocker / toggle switch
    C.add_box_to_bm(bm_accent, w * 0.56, h * 0.44, 0.0068, gx, gy + h * 0.08, gz_face + s * 0.0036)
    # Left/right protective guard rails preventing accidental trips
    for sx in (-1, 1):
        C.add_box_to_bm(bm_metal, 0.0022, h + 0.002, 0.0075, gx + sx * (w * 0.5 + 0.0018), gy, gz_face + s * 0.0038)


def _add_mgmt_rj45_bm(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_face: float,
    facing: str = "+Z",
) -> None:
    """Append a shielded RJ45 Ethernet / serial management jack."""
    s = 1.0 if facing == "+Z" else -1.0
    ow, oh = 0.0155, 0.0135
    iw, ih = ow - 0.0020, oh - 0.0020
    p = C.bl_pos(gx, gy, gz_face)
    C.add_frame_ring_bm(bm_metal, p.x, p.y - s * 0.0016, p.z, ow, oh, iw, ih, 0.0034, facing=facing)
    C.add_box_to_bm(bm_cav, iw, ih, 0.0010, gx, gy, gz_face + s * 0.0005)
    # Latch recess key at top
    C.add_box_to_bm(bm_cav, iw * 0.42, ih * 0.28, 0.0016, gx, gy + ih * 0.28, gz_face + s * 0.0014)


def _build_1u_power_shell(
    body_w: float,
    body_d: float,
    bezel_d: float,
    pal: dict[str, bpy.types.Material],
    root: bpy.types.Object,
    with_handles: bool = False,
    with_side_vents: bool = False,
) -> tuple[float, float, bmesh.types.BMesh, bmesh.types.BMesh, bmesh.types.BMesh]:
    """Build 1U rack-mount power chassis with exact 19" ears (0.4826m) and Z=+0.420m rail plane.

    Returns (front_z, rear_z, bm_body, bm_ear_steel, bm_cav).
    """
    rear_z = RAIL_Z - body_d
    front_z = RAIL_Z + bezel_d

    bm_body = bmesh.new()
    bm_steel = bmesh.new()
    bm_cav = bmesh.new()

    # Main 1U enclosure strictly H_1U = 0.04355m centered at Y=0
    C.add_box_to_bm(bm_body, body_w, H_1U, body_d, 0.0, 0.0, RAIL_Z - body_d * 0.5)
    # Front faceplate bezel (Z: RAIL_Z .. front_z)
    C.add_box_to_bm(bm_body, body_w + 0.002, H_1U - 0.0004, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)

    # 19" Rack ears: outer width EXACTLY 0.4826m, inner mounting face at Z = +0.420m
    ear_w = (C.EAR_OUTER_W - body_w) * 0.5
    for s in (-1, 1):
        ex = s * (body_w * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_steel, ear_w, H_1U - 0.0006, 0.0044, ex, 0.0, RAIL_Z + 0.0022)
        # Side return flange attaching ear to chassis wall
        flange_d = min(0.056, body_d * 0.55)
        C.add_box_to_bm(bm_steel, 0.0024, H_1U - 0.003, flange_d, s * (body_w * 0.5 + 0.0012), 0.0, RAIL_Z - flange_d * 0.5)
        # M6 rack ear mounting screws at ±0.2325m
        for sy in (-0.0125, 0.0125):
            C.add_screw(bm_steel, bm_cav, s * (C.HOLE_SPACING_X * 0.5), sy, RAIL_Z + 0.0048, radius=0.0036, facing="+Z")
        if with_handles:
            hx = s * (body_w * 0.5 + 0.004)
            C.add_box_to_bm(bm_cav, 0.0046, 0.026, 0.0044, hx, 0.0, front_z + 0.009)
            for ty in (-0.011, 0.011):
                C.add_box_to_bm(bm_steel, 0.0040, 0.0038, 0.0095, hx, ty, front_z + 0.0035)
        if with_side_vents:
            n_vents = min(14, max(4, int((body_d - 0.08) / 0.014)))
            for i in range(n_vents):
                vz = RAIL_Z - 0.068 - i * 0.014
                if vz < rear_z + 0.030:
                    break
                C.add_box_to_bm(bm_cav, 0.0016, 0.022, 0.006, s * (body_w * 0.5 - 0.0003), 0.0, vz)

    return front_z, rear_z, bm_body, bm_steel, bm_cav


def _finalize_and_export(
    asset_key: str,
    blend_rel: str,
    extras: dict,
    lod_color: tuple[float, float, float, float],
    lod_accent_boxes_fn,
    export: bool,
    render_thumbs: bool,
) -> dict:
    """Save .blend, export LOD0 + LOD1 + LOD2 to build/ and public/, optionally render thumbnails."""
    C.set_scene_extras(extras)
    C.save_blend(blend_rel)
    if not export:
        return extras

    _, mn, mx, exact_dims = C.export_glb(f"{asset_key}.glb")
    exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))

    if render_thumbs:
        C.render_asset_thumbnails_png(asset_key, exact_center, tuple(exact_dims), TMP_THUMB_DIR, include_rear=True)

    sub_boxes = lod_accent_boxes_fn(mn, mx, exact_dims, exact_center) if lod_accent_boxes_fn else None
    C.export_lod_proxy_glb(
        f"{asset_key}.glb", "LOD1",
        tuple(exact_dims), exact_center,
        lod_color, extras,
        sub_boxes=sub_boxes,
    )
    C.export_lod_proxy_glb(
        f"{asset_key}.glb", "LOD2",
        tuple(exact_dims), exact_center,
        lod_color, extras,
    )
    return {
        "asset_key": asset_key,
        "glb": f"{asset_key}.glb",
        "blend": blend_rel,
        "dims": exact_dims,
        "center": list(exact_center),
    }


def _make_1u_extras(
    asset_key: str,
    family: str,
    category: str,
    dims_hint: list[float],
    airflow: str = "none",
    focus_zones: dict | None = None,
) -> dict:
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": dims_hint,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": "generic_standard",
        "focusZones": focus_zones or {
            "leds": {"center": [-0.18, 0.0, 0.435], "face": "front", "distanceM": 0.14},
            "ports": {"center": [0.0, 0.0, 0.435], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, 0.0, 0.30], "face": "rear", "distanceM": 0.24},
        },
        "rackvisionSilkscreen": [-0.145, 0.015, 0.432, 0.110, 0.008],
    }


def _make_0u_extras(
    asset_key: str,
    family: str,
    dims_hint: list[float],
    h_strip: float,
) -> dict:
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": family,
        "category": "power_pdu_0u",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "module",
        "dimensionsM": dims_hint,
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "leds": {"center": [0.0, 0.0, 0.010], "face": "front", "distanceM": 0.22},
            "ports": {"center": [0.0, 0.0, 0.010], "face": "front", "distanceM": 0.85},
            "psu": {"center": [0.0, -h_strip * 0.46, -0.024], "face": "rear", "distanceM": 0.24},
        },
    }


# ---------------------------------------------------------------------------
# 1. Horizontal 1U PDUs (2 assets)
# ---------------------------------------------------------------------------

def build_1u_8_c13_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__1u_8_c13_pdu: 1U 8x IEC C13 horizontal rack PDU (front_rail)."""
    asset_key = "rack__1u_8_c13_pdu"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.092, 0.008
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(body_w, body_d, bezel_d, pal, root)
    bm_acc = bmesh.new()

    # Left: rocker power switch + hydraulic breaker + surge indicator
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, -0.188, 0.0, front_z, w=0.018, h=0.024, facing="+Z")
    C.add_led("STATUS_LED_PWR_MAIN", -0.160, 0.0, front_z + 0.0022, 0.0044, 0.0044, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "power",
                  "module_id": "PDU_MAIN", "connection_face": "front",
              })

    # Center-to-right: 8x evenly spaced IEC C13 outlets
    start_x = -0.125
    pitch = 0.045
    for i in range(8):
        ox = start_x + i * pitch
        _add_c13_outlet_bm(bm_cav, bm_cav, ox, 0.0, front_z, facing="+Z")
        # Thin steel trim collar around outlet bank
        C.add_box_to_bm(bm_steel, 0.030, 0.0018, 0.0016, ox, 0.0125, front_z + 0.0008)

    # Rear: IEC C14/C20 main input inlet + earthing stud
    _add_power_inlet_bm(bm_steel, bm_cav, -0.165, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_MAIN_ANCHOR", -0.165, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "MAIN",
        "inlet_type": "c20", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    C.add_screw(bm_steel, bm_cav, 0.185, 0.0, rear_z - 0.0015, radius=0.0040, facing="-Z")

    C._finalize_bm_obj("GEO_PDU_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_PDU_EARS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PDU_OUTLETS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PDU_BREAKER_ACCENT", bm_acc, pal["pdu_red"], root, bevel_w=0.0006, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "1U 8位 C13 横装PDU", "power_pdu_1u",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.006],
    )
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.14, 0.17, 0.21, 1.0),
        lambda mn, mx, d, c: [((0.36, 0.022, 0.004), (0.02, 0.0, mx[2] - 0.002), (0.07, 0.09, 0.12, 1.0))],
        export, render_thumbs,
    )


def build_1u_gb5_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__1u_6_8_pdu: 1U 8-port GB-5-hole (国标五孔) horizontal rack PDU (front_rail)."""
    asset_key = "rack__1u_6_8_pdu"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.095, 0.008
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(body_w, body_d, bezel_d, pal, root)
    bm_acc = bmesh.new()

    # Left: illuminated red rocker switch + overload protector
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, -0.192, 0.0, front_z, w=0.017, h=0.024, facing="+Z")
    C.add_led("STATUS_LED_PWR_MAIN", -0.168, 0.0, front_z + 0.0022, 0.0044, 0.0044, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "power",
                  "module_id": "PDU_MAIN", "connection_face": "front",
              })

    # 8x GB 5-hole outlets across front face (pitch 45.5mm)
    start_x = -0.130
    pitch = 0.0455
    for i in range(8):
        ox = start_x + i * pitch
        _add_gb5_outlet_bm(bm_steel, bm_cav, ox, 0.0, front_z, facing="+Z")

    # Rear: strain-relief cord entry / C14 inlet + grounding lug
    _add_power_inlet_bm(bm_steel, bm_cav, -0.170, 0.0, rear_z, kind="c14", facing="-Z")
    C.add_anchor("POWER_INLET_MAIN_ANCHOR", -0.170, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "MAIN",
        "inlet_type": "c14", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    C.add_screw(bm_steel, bm_cav, 0.185, 0.0, rear_z - 0.0015, radius=0.0040, facing="-Z")

    C._finalize_bm_obj("GEO_PDU_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_PDU_EARS_MODULES", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PDU_SLOTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PDU_BREAKER_ACCENT", bm_acc, pal["pdu_red"], root, bevel_w=0.0006, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "1U 6/8位 国标五孔横装PDU", "power_pdu_1u",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.006],
    )
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.15, 0.18, 0.22, 1.0),
        lambda mn, mx, d, c: [((0.36, 0.032, 0.004), (0.02, 0.0, mx[2] - 0.002), (0.42, 0.46, 0.52, 1.0))],
        export, render_thumbs,
    )


# ---------------------------------------------------------------------------
# 2. Vertical 0U PDUs (4 assets, anchor_origin aligned to PDU_0U_A/B)
# ---------------------------------------------------------------------------

def _build_vertical_0u_pdu(
    asset_key: str,
    family: str,
    strip_w: float,
    strip_h: float,
    strip_d: float,
    c13_count: int,
    c19_count: int,
    breaker_count: int,
    has_meter: bool,
    accent_mat_key: str,
    export: bool,
    render_thumbs: bool,
) -> dict:
    """Build a vertical 0U PDU aligned to rack PDU_0U_A/B anchor conventions.

    anchor_origin contract:
      - X centered at 0, Y centered at 0 (-strip_h/2 .. +strip_h/2)
      - Front outlet face at Z = +0.004m (protruding sockets/breakers up to ~+0.012m <= 0.06m)
      - Main aluminum extrusion body extends behind Z=0 down to Z = -strip_d
      - Toolless keyhole mounting buttons on rear face (Z = -strip_d .. -strip_d - 0.006)
    """
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    bm_body = bmesh.new()
    bm_steel = bmesh.new()
    bm_cav = bmesh.new()
    bm_acc = bmesh.new()

    front_z = 0.004
    rear_z = -strip_d

    # Main extruded aluminum channel (Z: rear_z .. front_z)
    C.add_box_to_bm(bm_body, strip_w, strip_h, strip_d + front_z, 0.0, 0.0, (rear_z + front_z) * 0.5)
    # Top and bottom end caps with mounting ears
    for sy in (-1, 1):
        cap_y = sy * (strip_h * 0.5 - 0.010)
        C.add_box_to_bm(bm_steel, strip_w + 0.002, 0.020, strip_d + 0.002, 0.0, cap_y, rear_z * 0.5)
        # Rear toolless mounting button pegs (snap into rack 0U keyhole slots)
        peg_y = sy * (strip_h * 0.36)
        C.add_box_to_bm(bm_steel, 0.014, 0.014, 0.006, 0.0, peg_y, rear_z - 0.003)
        C.add_box_to_bm(bm_steel, 0.020, 0.020, 0.0024, 0.0, peg_y, rear_z - 0.0062)

    # Color-coded vertical accent rails along left/right front chamfer
    for sx in (-1, 1):
        C.add_box_to_bm(bm_acc, 0.0032, strip_h - 0.048, 0.0020, sx * (strip_w * 0.5 - 0.0022), 0.0, front_z + 0.0008)

    # Center zone: digital ammeter OLED (if has_meter) + hydraulic breakers + status LEDs
    center_reserved_h = 0.0
    if has_meter:
        center_reserved_h = 0.145
        # Recessed bezel + HMI_SCREEN_METER
        C.add_box_to_bm(bm_cav, strip_w - 0.010, 0.072, 0.0036, 0.0, 0.016, front_z + 0.0014)
        C.add_quad_label("HMI_SCREEN_METER", strip_w - 0.016, 0.056, 0.0, 0.016, front_z + 0.0036,
                         pal["screen_dark"], parent=root, facing="+Z")
        # Management RJ45 port below meter
        _add_mgmt_rj45_bm(bm_steel, bm_cav, 0.0, -0.034, front_z, facing="+Z")
        C.add_anchor("PORT_ANCHOR_FRONT_1_1", 0.0, -0.034, front_z + 0.003, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 1,
            "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
        })
        C.add_led("STATUS_LED_PWR_MAIN", -0.012, -0.052, front_z + 0.0022, 0.0042, 0.0042, 0.0022,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": "PDU_MAIN", "connection_face": "front",
                  })
        C.add_led("STATUS_LED_ALARM_LOAD", 0.012, -0.052, front_z + 0.0022, 0.0042, 0.0042, 0.0022,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "alarm",
                      "module_id": "PDU_LOAD", "connection_face": "front",
                  })
    else:
        center_reserved_h = 0.075 if breaker_count >= 2 else 0.048
        C.add_led("STATUS_LED_PWR_MAIN", 0.0, 0.0, front_z + 0.0022, 0.0050, 0.0050, 0.0024,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": "PDU_MAIN", "connection_face": "front",
                  })

    # Hydraulic-magnetic circuit breakers positioned near bottom of strip (above input cord gland)
    breaker_zone_y = -strip_h * 0.5 + 0.068
    for bi in range(breaker_count):
        by = breaker_zone_y + bi * 0.036
        _add_breaker_bm(bm_steel, bm_cav, bm_acc, 0.0, by, front_z, w=0.020, h=0.026, facing="+Z")

    # Bottom heavy-duty cord strain-relief gland & POWER_INLET_MAIN_ANCHOR
    gland_y = -strip_h * 0.5 + 0.022
    C.add_box_to_bm(bm_cav, 0.022, 0.024, 0.014, 0.0, gland_y, rear_z * 0.4)
    C.add_anchor("POWER_INLET_MAIN_ANCHOR", 0.0, -strip_h * 0.5, rear_z * 0.45, root, {
        "component_type": "power_inlet_anchor", "psu_id": "MAIN",
        "inlet_type": "hardwired_cord", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")

    # Distribute outlets cleanly in top half and bottom half avoiding center reserved & breaker zones
    top_y_max = strip_h * 0.5 - 0.046
    top_y_min = center_reserved_h * 0.5 + 0.024
    bot_y_max = -center_reserved_h * 0.5 - 0.024
    bot_y_min = breaker_zone_y + breaker_count * 0.036 + 0.026

    # Build ordered list of outlet types: interleave C19 at bottom of each bank if present
    total_outlets = c13_count + c19_count
    half_n = total_outlets // 2
    c19_top = c19_count // 2
    c19_bot = c19_count - c19_top
    top_list = ["c13"] * (half_n - c19_top) + ["c19"] * c19_top
    bot_list = ["c13"] * ((total_outlets - half_n) - c19_bot) + ["c19"] * c19_bot

    for zone_list, y_hi, y_lo in ((top_list, top_y_max, top_y_min), (bot_list, bot_y_max, bot_y_min)):
        n = len(zone_list)
        if n <= 0:
            continue
        span = max(0.05, y_hi - y_lo)
        step = span / max(1, n - 1) if n > 1 else 0.0
        for idx, otype in enumerate(zone_list):
            oy = y_hi - idx * step if n > 1 else (y_hi + y_lo) * 0.5
            if otype == "c19":
                _add_c19_outlet_bm(bm_cav, bm_cav, 0.0, oy, front_z, facing="+Z")
            else:
                _add_c13_outlet_bm(bm_cav, bm_cav, 0.0, oy, front_z, facing="+Z", vertical_layout=False)

    C._finalize_bm_obj("GEO_PDU0U_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0014, bevel_segs=2, uv_scale=2.0)
    C._finalize_bm_obj("GEO_PDU0U_BRACKETS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PDU0U_OUTLETS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PDU0U_ACCENT", bm_acc, pal[accent_mat_key], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_0u_extras(asset_key, family, [strip_w, strip_h, strip_d + 0.012], strip_h)
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.13, 0.16, 0.20, 1.0),
        lambda mn, mx, d, c: [((strip_w * 0.62, strip_h * 0.86, 0.004), (0.0, 0.0, mx[2] - 0.002), (0.07, 0.09, 0.12, 1.0))],
        export, render_thumbs,
    )


def build_generic_pdu_0u(export: bool = True, render_thumbs: bool = False) -> dict:
    return _build_vertical_0u_pdu(
        "generic_pdu_0u", "0U 24-Outlet Standard Vertical PDU",
        strip_w=0.054, strip_h=1.680, strip_d=0.052,
        c13_count=20, c19_count=4, breaker_count=2, has_meter=False,
        accent_mat_key="pdu_red", export=export, render_thumbs=render_thumbs,
    )


def build_0u_16_c13_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    return _build_vertical_0u_pdu(
        "rack__0u_16_c13_pdu", "0U 16位 C13 竖装PDU",
        strip_w=0.052, strip_h=1.240, strip_d=0.050,
        c13_count=16, c19_count=0, breaker_count=1, has_meter=False,
        accent_mat_key="pdu_blue", export=export, render_thumbs=render_thumbs,
    )


def build_0u_24_c13_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    return _build_vertical_0u_pdu(
        "rack__0u_24_c13_pdu", "0U 24位 C13 竖装PDU",
        strip_w=0.054, strip_h=1.560, strip_d=0.052,
        c13_count=24, c19_count=0, breaker_count=2, has_meter=False,
        accent_mat_key="pdu_red", export=export, render_thumbs=render_thumbs,
    )


def build_0u_32_c13_c19_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    return _build_vertical_0u_pdu(
        "rack__0u_32_c13_c19_pdu", "0U 32位 C13/C19 混合PDU",
        strip_w=0.056, strip_h=1.760, strip_d=0.054,
        c13_count=24, c19_count=8, breaker_count=2, has_meter=True,
        accent_mat_key="amber_accent", export=export, render_thumbs=render_thumbs,
    )


# ---------------------------------------------------------------------------
# 3. Smart 1U PDUs (2 assets: Metered & Switched, with HMI_SCREEN ammeter)
# ---------------------------------------------------------------------------

def build_pdu_metered(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__pdu_metered: 1U Smart Metered PDU with HMI_SCREEN_METER ammeter, mgmt RJ45 & status LEDs."""
    asset_key = "rack__pdu_metered"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.135, 0.009
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(
        body_w, body_d, bezel_d, pal, root, with_side_vents=True,
    )
    bm_acc = bmesh.new()

    # Left smart metering module: OLED ammeter display + 2 nav buttons + RJ45 mgmt + status LEDs
    C.add_box_to_bm(bm_cav, 0.072, 0.028, 0.0036, -0.174, 0.0, front_z + 0.0014)
    C.add_quad_label("HMI_SCREEN_METER", 0.064, 0.022, -0.174, 0.0, front_z + 0.0036,
                     pal["screen_dark"], parent=root, facing="+Z")
    # Blue smart-PDU accent bar under HMI
    C.add_box_to_bm(bm_acc, 0.074, 0.0024, 0.0022, -0.174, -0.0165, front_z + 0.0010)
    # Two tactile navigation buttons
    for by in (0.006, -0.006):
        C.add_box_to_bm(bm_steel, 0.006, 0.005, 0.0032, -0.130, by, front_z + 0.0016)
    # Management Ethernet RJ45
    _add_mgmt_rj45_bm(bm_steel, bm_cav, -0.112, 0.0, front_z, facing="+Z")
    C.add_anchor("PORT_ANCHOR_FRONT_1_1", -0.112, 0.0, front_z + 0.003, root, {
        "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 1,
        "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    # Power & overload alarm LEDs
    C.add_led("STATUS_LED_PWR_MAIN", -0.095, 0.007, front_z + 0.0022, 0.0040, 0.0040, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "power",
                  "module_id": "PDU_MAIN", "connection_face": "front",
              })
    C.add_led("STATUS_LED_ALARM_LOAD", -0.095, -0.007, front_z + 0.0022, 0.0040, 0.0040, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "alarm",
                  "module_id": "PDU_METER", "connection_face": "front",
              })

    # Right: 8x IEC C13 metered outlets
    start_x = -0.062
    pitch = 0.0385
    for i in range(8):
        _add_c13_outlet_bm(bm_cav, bm_cav, start_x + i * pitch, 0.0, front_z, facing="+Z")

    # Rear: IEC C20 inlet + circuit breaker + earthing stud
    _add_power_inlet_bm(bm_steel, bm_cav, -0.168, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_MAIN_ANCHOR", -0.168, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "MAIN",
        "inlet_type": "c20", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, -0.115, 0.0, rear_z, w=0.018, h=0.024, facing="-Z")
    C.add_screw(bm_steel, bm_cav, 0.185, 0.0, rear_z - 0.0015, radius=0.0040, facing="-Z")

    C._finalize_bm_obj("GEO_PDU_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_PDU_EARS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PDU_OUTLETS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PDU_ACCENT", bm_acc, pal["pdu_blue"], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "智能计量PDU Metered", "power_pdu_smart",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.008],
        focus_zones={
            "leds": {"center": [-0.145, 0.0, 0.435], "face": "front", "distanceM": 0.14},
            "ports": {"center": [0.070, 0.0, 0.435], "face": "front", "distanceM": 0.28},
            "psu": {"center": [-0.150, 0.0, rear_z], "face": "rear", "distanceM": 0.22},
        },
    )
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.14, 0.17, 0.22, 1.0),
        lambda mn, mx, d, c: [((0.072, 0.026, 0.004), (-0.174, 0.0, mx[2] - 0.002), (0.04, 0.25, 0.72, 1.0))],
        export, render_thumbs,
    )


def build_pdu_switched(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__pdu_switched: 1U Smart Switched PDU with HMI_SCREEN_METER, per-outlet relay status LEDs & dual mgmt."""
    asset_key = "rack__pdu_switched"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.165, 0.009
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(
        body_w, body_d, bezel_d, pal, root, with_side_vents=True,
    )
    bm_acc = bmesh.new()

    # Left smart controller: OLED ammeter + Ethernet + Serial console + system LEDs
    C.add_box_to_bm(bm_cav, 0.068, 0.028, 0.0036, -0.176, 0.0, front_z + 0.0014)
    C.add_quad_label("HMI_SCREEN_METER", 0.060, 0.022, -0.176, 0.0, front_z + 0.0036,
                     pal["screen_dark"], parent=root, facing="+Z")
    C.add_box_to_bm(bm_acc, 0.070, 0.0024, 0.0022, -0.176, -0.0165, front_z + 0.0010)

    # Dual RJ45 (Ethernet + RS485/Env sensor)
    for idx, (px, media) in enumerate(((-0.128, "mgmt_rj45"), (-0.108, "console_rj45")), start=1):
        _add_mgmt_rj45_bm(bm_steel, bm_cav, px, 0.0, front_z, facing="+Z")
        C.add_anchor(f"PORT_ANCHOR_FRONT_1_{idx}", px, 0.0, front_z + 0.003, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": idx,
            "media": media, "connection_face": "front", "plug_insert_depth_m": 0.008,
        })

    C.add_led("STATUS_LED_PWR_MAIN", -0.090, 0.007, front_z + 0.0022, 0.0038, 0.0038, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "power",
                  "module_id": "PDU_MAIN", "connection_face": "front",
              })
    C.add_led("STATUS_LED_NET_MGMT", -0.090, -0.007, front_z + 0.0022, 0.0038, 0.0038, 0.0024,
              pal["led_status_off"], root, {
                  "component_type": "status_led", "led_channel": "network",
                  "module_id": "PDU_MGMT", "connection_face": "front",
              })

    # Right: 8x IEC C13 individually switched outlets, each with its own relay status LED above!
    start_x = -0.062
    pitch = 0.0385
    for i in range(8):
        ox = start_x + i * pitch
        _add_c13_outlet_bm(bm_cav, bm_cav, ox, -0.0035, front_z, facing="+Z")
        C.add_led(f"STATUS_LED_OUTLET_{i + 1:02d}", ox, 0.0135, front_z + 0.0022, 0.0046, 0.0026, 0.0022,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "outlet",
                      "module_id": f"OUTLET_{i + 1:02d}", "connection_face": "front",
                  })

    # Rear: IEC C20 inlet + hydraulic breaker + earthing stud
    _add_power_inlet_bm(bm_steel, bm_cav, -0.168, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_MAIN_ANCHOR", -0.168, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "MAIN",
        "inlet_type": "c20", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, -0.115, 0.0, rear_z, w=0.018, h=0.024, facing="-Z")
    C.add_screw(bm_steel, bm_cav, 0.185, 0.0, rear_z - 0.0015, radius=0.0040, facing="-Z")

    C._finalize_bm_obj("GEO_PDU_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_PDU_EARS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_PDU_OUTLETS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PDU_ACCENT", bm_acc, pal["amber_accent"], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "智能可控PDU Switched", "power_pdu_smart",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.008],
        focus_zones={
            "leds": {"center": [-0.145, 0.0, 0.435], "face": "front", "distanceM": 0.14},
            "ports": {"center": [0.070, 0.0, 0.435], "face": "front", "distanceM": 0.28},
            "psu": {"center": [-0.150, 0.0, rear_z], "face": "rear", "distanceM": 0.22},
        },
    )
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.14, 0.17, 0.21, 1.0),
        lambda mn, mx, d, c: [((0.070, 0.026, 0.004), (-0.176, 0.0, mx[2] - 0.002), (0.86, 0.45, 0.04, 1.0))],
        export, render_thumbs,
    )


# ---------------------------------------------------------------------------
# 4. Power Switching & DC (3 assets: 1U ATS, 1U STS, 1U DC PDU)
# ---------------------------------------------------------------------------

def build_1u_ats(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__ats: 1U Rack Automatic Transfer Switch with dual rear C20 inlets, front mimic HMI & A/B LEDs."""
    asset_key = "rack__ats"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.260, 0.010
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(
        body_w, body_d, bezel_d, pal, root, with_handles=True, with_side_vents=True,
    )
    bm_acc = bmesh.new()

    # Left-center: ATS Mimic Status Panel (Source A / Source B / Load LEDs + LCD HMI + source select button)
    C.add_box_to_bm(bm_cav, 0.088, 0.030, 0.0038, -0.160, 0.0, front_z + 0.0014)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.078, 0.023, -0.160, 0.0, front_z + 0.0037,
                     pal["screen_dark"], parent=root, facing="+Z")
    C.add_box_to_bm(bm_acc, 0.090, 0.0026, 0.0022, -0.160, -0.0170, front_z + 0.0010)

    # Source A / Source B / Active Output / Alarm LEDs
    led_specs = [
        ("STATUS_LED_PWR_SRC_A", "power", "FEED_A", -0.098, 0.009),
        ("STATUS_LED_PWR_SRC_B", "power", "FEED_B", -0.098, -0.009),
        ("STATUS_LED_OUTPUT_OK", "output", "ATS_OUT", -0.082, 0.009),
        ("STATUS_LED_ALARM_XFER", "alarm", "ATS_XFER", -0.082, -0.009),
    ]
    for lname, chan, mod_id, lx, ly in led_specs:
        C.add_led(lname, lx, ly, front_z + 0.0022, 0.0046, 0.0046, 0.0024,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": chan,
                      "module_id": mod_id, "connection_face": "front",
                  })

    # Front preference select pushbutton + Ethernet mgmt RJ45
    C.add_box_to_bm(bm_steel, 0.012, 0.012, 0.0042, -0.062, 0.0, front_z + 0.0020)
    _add_mgmt_rj45_bm(bm_steel, bm_cav, -0.038, 0.0, front_z, facing="+Z")
    C.add_anchor("PORT_ANCHOR_FRONT_1_1", -0.038, 0.0, front_z + 0.003, root, {
        "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": 1,
        "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })

    # Front right: front-accessible diagnostic outlets (4x C13) + airflow intake grille
    for i in range(4):
        _add_c13_outlet_bm(bm_cav, bm_cav, 0.015 + i * 0.038, 0.0, front_z, facing="+Z")
    for k in range(8):
        C.add_box_to_bm(bm_cav, 0.0032, 0.026, 0.0022, 0.165 + k * 0.0065, 0.0, front_z + 0.0008)

    # Rear: Dual redundant IEC C20 power inlets (Source A & Source B) + 8x C13 + 1x C19 output bank
    _add_power_inlet_bm(bm_steel, bm_cav, -0.180, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_A_ANCHOR", -0.180, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "FEED_A",
        "inlet_type": "c20", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    _add_power_inlet_bm(bm_steel, bm_cav, -0.130, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_B_ANCHOR", -0.130, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "FEED_B",
        "inlet_type": "c20", "feed_preference": "B", "connection_face": "rear",
    }, facing="-Z")
    # Rear output outlets: 1x C19 + 6x C13
    _add_c19_outlet_bm(bm_cav, bm_cav, -0.068, 0.0, rear_z, facing="-Z")
    for i in range(6):
        _add_c13_outlet_bm(bm_cav, bm_cav, -0.018 + i * 0.038, 0.0, rear_z, facing="-Z")

    C._finalize_bm_obj("GEO_ATS_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_ATS_EARS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ATS_OUTLETS_VENTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_ATS_ACCENT", bm_acc, pal["pdu_red"], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "机架式 ATS", "power_ats",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.014],
        airflow="front_to_back",
        focus_zones={
            "leds": {"center": [-0.130, 0.0, 0.435], "face": "front", "distanceM": 0.16},
            "ports": {"center": [0.060, 0.0, 0.435], "face": "front", "distanceM": 0.28},
            "psu": {"center": [-0.155, 0.0, rear_z], "face": "rear", "distanceM": 0.24},
        },
    )
    return _finalize_and_export(
        asset_key, f"power_rack/ats_sts/{asset_key}.blend", extras,
        (0.14, 0.17, 0.21, 1.0),
        lambda mn, mx, d, c: [((0.090, 0.028, 0.004), (-0.160, 0.0, mx[2] - 0.002), (0.70, 0.06, 0.06, 1.0))],
        export, render_thumbs,
    )


def build_1u_sts(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__sts: 1U Rack Static Transfer Switch (solid-state SCR chassis, dual rear inlets, front bypass breaker & HMI)."""
    asset_key = "rack__sts"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.340, 0.010
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(
        body_w, body_d, bezel_d, pal, root, with_handles=True, with_side_vents=True,
    )
    bm_acc = bmesh.new()

    # Left: front-intake honeycomb/slotted cooling grille for solid-state SCR heatsink
    for k in range(14):
        C.add_box_to_bm(bm_cav, 0.0034, 0.026, 0.0024, -0.205 + k * 0.0068, 0.0, front_z + 0.0008)

    # Center: wide solid-state mimic LCD HMI + A/B sync & SCR status LEDs
    C.add_box_to_bm(bm_cav, 0.112, 0.031, 0.0038, -0.042, 0.0, front_z + 0.0014)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.102, 0.024, -0.042, 0.0, front_z + 0.0037,
                     pal["screen_dark"], parent=root, facing="+Z")
    C.add_box_to_bm(bm_acc, 0.114, 0.0026, 0.0022, -0.042, -0.0172, front_z + 0.0010)

    led_specs = [
        ("STATUS_LED_PWR_SRC_A", "power", "FEED_A", 0.032, 0.009),
        ("STATUS_LED_PWR_SRC_B", "power", "FEED_B", 0.032, -0.009),
        ("STATUS_LED_SYNC_LOCK", "sync", "STS_SYNC", 0.048, 0.009),
        ("STATUS_LED_ALARM_SCR", "alarm", "STS_SCR", 0.048, -0.009),
    ]
    for lname, chan, mod_id, lx, ly in led_specs:
        C.add_led(lname, lx, ly, front_z + 0.0022, 0.0046, 0.0046, 0.0024,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": chan,
                      "module_id": mod_id, "connection_face": "front",
                  })

    # Right: Ethernet + RS485 management ports + dual A/B manual maintenance bypass breakers
    for idx, (px, media) in enumerate(((0.074, "mgmt_rj45"), (0.095, "console_rj45")), start=1):
        _add_mgmt_rj45_bm(bm_steel, bm_cav, px, 0.0, front_z, facing="+Z")
        C.add_anchor(f"PORT_ANCHOR_FRONT_1_{idx}", px, 0.0, front_z + 0.003, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": idx,
            "media": media, "connection_face": "front", "plug_insert_depth_m": 0.008,
        })
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, 0.145, 0.0, front_z, w=0.018, h=0.025, facing="+Z")
    _add_breaker_bm(bm_steel, bm_cav, bm_acc, 0.185, 0.0, front_z, w=0.018, h=0.025, facing="+Z")

    # Rear: Dual IEC C20 inlets (Feed A / Feed B) + 2x C19 + 4x C13 outputs + dual rear exhaust vents
    _add_power_inlet_bm(bm_steel, bm_cav, -0.180, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_A_ANCHOR", -0.180, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "FEED_A",
        "inlet_type": "c20", "feed_preference": "A", "connection_face": "rear",
    }, facing="-Z")
    _add_power_inlet_bm(bm_steel, bm_cav, -0.130, 0.0, rear_z, kind="c20", facing="-Z")
    C.add_anchor("POWER_INLET_B_ANCHOR", -0.130, 0.0, rear_z - 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "FEED_B",
        "inlet_type": "c20", "feed_preference": "B", "connection_face": "rear",
    }, facing="-Z")
    _add_c19_outlet_bm(bm_cav, bm_cav, -0.068, 0.0, rear_z, facing="-Z")
    _add_c19_outlet_bm(bm_cav, bm_cav, -0.024, 0.0, rear_z, facing="-Z")
    for i in range(4):
        _add_c13_outlet_bm(bm_cav, bm_cav, 0.026 + i * 0.036, 0.0, rear_z, facing="-Z")
    # Rear exhaust vent slots
    for k in range(5):
        C.add_box_to_bm(bm_cav, 0.004, 0.024, 0.0022, 0.175 + k * 0.007, 0.0, rear_z - 0.0008)

    C._finalize_bm_obj("GEO_STS_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_STS_EARS_STEEL", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_STS_OUTLETS_VENTS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_STS_ACCENT", bm_acc, pal["amber_accent"], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "机架式 STS", "power_sts",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.014],
        airflow="front_to_back",
        focus_zones={
            "leds": {"center": [0.040, 0.0, 0.435], "face": "front", "distanceM": 0.16},
            "ports": {"center": [-0.042, 0.0, 0.435], "face": "front", "distanceM": 0.26},
            "psu": {"center": [-0.155, 0.0, rear_z], "face": "rear", "distanceM": 0.24},
        },
    )
    return _finalize_and_export(
        asset_key, f"power_rack/ats_sts/{asset_key}.blend", extras,
        (0.14, 0.17, 0.21, 1.0),
        lambda mn, mx, d, c: [((0.112, 0.028, 0.004), (-0.042, 0.0, mx[2] - 0.002), (0.86, 0.45, 0.04, 1.0))],
        export, render_thumbs,
    )


def build_1u_dc_pdu(export: bool = True, render_thumbs: bool = False) -> dict:
    """rack__1u_dc_power_distribution_unit: 1U -48V DC PDU (dual A/B rear DC busbar terminals, front dual MCB banks + V/A HMI)."""
    asset_key = "rack__1u_dc_power_distribution_unit"
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    body_w, body_d, bezel_d = 0.440, 0.240, 0.010
    front_z, rear_z, bm_body, bm_steel, bm_cav = _build_1u_power_shell(
        body_w, body_d, bezel_d, pal, root, with_handles=True, with_side_vents=True,
    )
    bm_acc = bmesh.new()

    # Front left bank: Feed A 6x DC hydraulic-magnetic circuit breakers
    for i in range(6):
        bx = -0.194 + i * 0.0245
        _add_breaker_bm(bm_steel, bm_cav, bm_acc, bx, 0.0, front_z, w=0.016, h=0.025, facing="+Z")
    # Bank A accent strip
    C.add_box_to_bm(bm_acc, 0.145, 0.0026, 0.0020, -0.133, 0.0168, front_z + 0.0010)

    # Front center: -48V DC Volt/Amp digital meter HMI + Feed A/B/Alarm LEDs
    C.add_box_to_bm(bm_cav, 0.072, 0.028, 0.0036, 0.0, 0.0, front_z + 0.0014)
    C.add_quad_label("HMI_SCREEN_METER", 0.064, 0.022, 0.0, 0.0, front_z + 0.0036,
                     pal["screen_dark"], parent=root, facing="+Z")

    for lname, chan, mod_id, lx, ly in (
        ("STATUS_LED_PWR_DC_A", "power", "DC_FEED_A", -0.048, 0.008),
        ("STATUS_LED_PWR_DC_B", "power", "DC_FEED_B", 0.048, 0.008),
        ("STATUS_LED_ALARM_FUSE_A", "alarm", "DC_BREAKER_A", -0.048, -0.008),
        ("STATUS_LED_ALARM_FUSE_B", "alarm", "DC_BREAKER_B", 0.048, -0.008),
    ):
        C.add_led(lname, lx, ly, front_z + 0.0022, 0.0044, 0.0044, 0.0024,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": chan,
                      "module_id": mod_id, "connection_face": "front",
                  })

    # Front right bank: Feed B 6x DC hydraulic-magnetic circuit breakers
    for i in range(6):
        bx = 0.072 + i * 0.0245
        _add_breaker_bm(bm_steel, bm_cav, bm_acc, bx, 0.0, front_z, w=0.016, h=0.025, facing="+Z")
    C.add_box_to_bm(bm_steel, 0.145, 0.0026, 0.0020, 0.133, 0.0168, front_z + 0.0010)

    # Rear: Dual A/B heavy-current -48V DC input terminal blocks (with barrier walls & brass studs) + output terminal strip
    for side, feed_id, pref in ((-1, "DC_A", "A"), (1, "DC_B", "B")):
        tx = side * 0.158
        # Insulated terminal block housing + 3 barrier fins
        C.add_box_to_bm(bm_cav, 0.074, 0.028, 0.014, tx, 0.0, rear_z - 0.007)
        for fi in (-0.034, 0.0, 0.034):
            C.add_box_to_bm(bm_cav, 0.004, 0.030, 0.018, tx + fi, 0.0, rear_z - 0.009)
        # Dual hex lug studs (-48V & RTN)
        for sx in (-0.017, 0.017):
            C.add_screw(bm_steel, bm_cav, tx + sx, 0.0, rear_z - 0.0145, radius=0.0052, facing="-Z")
        C.add_anchor(f"POWER_INLET_{feed_id}_ANCHOR", tx, 0.0, rear_z - 0.015, root, {
            "component_type": "power_inlet_anchor", "psu_id": feed_id,
            "inlet_type": "dc_terminal", "feed_preference": pref, "connection_face": "rear",
        }, facing="-Z")

    # Center rear: 12-position DC output barrier terminal strip + dual-hole grounding lug
    C.add_box_to_bm(bm_cav, 0.168, 0.022, 0.010, 0.0, 0.0, rear_z - 0.005)
    for k in range(12):
        C.add_screw(bm_steel, bm_cav, -0.074 + k * 0.0135, 0.0, rear_z - 0.0105, radius=0.0028, facing="-Z")

    C._finalize_bm_obj("GEO_DCPDU_BODY", bm_body, pal["rack_frame"], root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_DCPDU_EARS_STUDS", bm_steel, pal["galv_steel"], root, bevel_w=0.0006, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_DCPDU_TERMINALS", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_DCPDU_BREAKERS", bm_acc, pal["pdu_red"], root, bevel_w=0.0005, bevel_segs=1)

    extras = _make_1u_extras(
        asset_key, "1U DC Power Distribution Unit", "power_dc_pdu",
        [C.EAR_OUTER_W, H_1U, body_d + bezel_d + 0.025],
        airflow="none",
        focus_zones={
            "leds": {"center": [0.0, 0.0, 0.435], "face": "front", "distanceM": 0.16},
            "ports": {"center": [0.0, 0.0, 0.435], "face": "front", "distanceM": 0.30},
            "psu": {"center": [0.0, 0.0, rear_z], "face": "rear", "distanceM": 0.28},
        },
    )
    return _finalize_and_export(
        asset_key, f"power_rack/pdu_rack/{asset_key}.blend", extras,
        (0.14, 0.17, 0.21, 1.0),
        lambda mn, mx, d, c: [((0.072, 0.026, 0.004), (0.0, 0.0, mx[2] - 0.002), (0.70, 0.06, 0.06, 1.0))],
        export, render_thumbs,
    )


# ---------------------------------------------------------------------------
# Registry of all 11 Phase 2 Rack Power Builders
# ---------------------------------------------------------------------------

BUILDERS = [
    ("rack__1u_8_c13_pdu", build_1u_8_c13_pdu),
    ("rack__1u_6_8_pdu", build_1u_gb5_pdu),
    ("generic_pdu_0u", build_generic_pdu_0u),
    ("rack__0u_16_c13_pdu", build_0u_16_c13_pdu),
    ("rack__0u_24_c13_pdu", build_0u_24_c13_pdu),
    ("rack__0u_32_c13_c19_pdu", build_0u_32_c13_c19_pdu),
    ("rack__pdu_metered", build_pdu_metered),
    ("rack__pdu_switched", build_pdu_switched),
    ("rack__ats", build_1u_ats),
    ("rack__sts", build_1u_sts),
    ("rack__1u_dc_power_distribution_unit", build_1u_dc_pdu),
]


def render_preview_sheet(out_dir: Path) -> None:
    """Render Cycles CPU verification previews of representative horizontal, smart, switching, and 0U assets."""
    out_dir.mkdir(parents=True, exist_ok=True)
    # 1. Horizontal 1U & Switching/Smart lineup (stacked cleanly with spacing for visual inspection)
    C.clear_scene()
    # Save temporary blank scratch scene so bpy.data.filepath != any asset .blend we append
    scratch_blend = TMP_THUMB_DIR / "_preview_scratch.blend"
    scratch_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(scratch_blend))
    row_1u = [
        ("power_rack/pdu_rack/rack__1u_8_c13_pdu.blend", 0.00),
        ("power_rack/pdu_rack/rack__1u_6_8_pdu.blend", 0.07),
        ("power_rack/pdu_rack/rack__pdu_metered.blend", 0.14),
        ("power_rack/pdu_rack/rack__pdu_switched.blend", 0.21),
        ("power_rack/ats_sts/rack__ats.blend", 0.28),
        ("power_rack/ats_sts/rack__sts.blend", 0.35),
        ("power_rack/pdu_rack/rack__1u_dc_power_distribution_unit.blend", 0.42),
    ]
    for idx, (rel, gy) in enumerate(row_1u):
        path = str(C.SRC_BLEND_DIR / rel)
        with bpy.data.libraries.load(path, link=False) as (df, dt):
            dt.objects = list(df.objects)
        root = None
        for o in dt.objects:
            if o is None:
                continue
            bpy.context.scene.collection.objects.link(o)
            o.name = f"P{idx}_{o.name}"
            if o.parent is None:
                root = o
        if root is not None:
            root.location = C.bl_pos(0.0, gy, 0.0)

    C.setup_studio_render(1280, 760, samples=16, bg_rgb=(0.13, 0.16, 0.21))
    C.add_three_point_lights((0.0, 0.21, 0.38), 0.72)
    C.render_view(out_dir / "power_1u_lineup_front.png", (0.24, 0.25, 1.12), (0.0, 0.21, 0.40), lens=46.0)
    C.add_three_point_lights((0.0, 0.21, 0.16), 0.78)
    C.render_view(out_dir / "power_1u_lineup_rear.png", (-0.28, 0.28, -0.58), (0.0, 0.21, 0.22), lens=44.0)

    # 2. Vertical 0U PDU lineup side-by-side
    C.clear_scene()
    row_0u = [
        ("power_rack/pdu_rack/rack__0u_16_c13_pdu.blend", -0.225),
        ("power_rack/pdu_rack/rack__0u_24_c13_pdu.blend", -0.075),
        ("power_rack/pdu_rack/generic_pdu_0u.blend", 0.075),
        ("power_rack/pdu_rack/rack__0u_32_c13_c19_pdu.blend", 0.225),
    ]
    for idx, (rel, gx) in enumerate(row_0u):
        path = str(C.SRC_BLEND_DIR / rel)
        with bpy.data.libraries.load(path, link=False) as (df, dt):
            dt.objects = list(df.objects)
        root = None
        for o in dt.objects:
            if o is None:
                continue
            bpy.context.scene.collection.objects.link(o)
            o.name = f"V{idx}_{o.name}"
            if o.parent is None:
                root = o
        if root is not None:
            root.location = C.bl_pos(gx, 0.0, 0.0)

    C.setup_studio_render(1024, 1024, samples=16, bg_rgb=(0.13, 0.16, 0.21))
    C.add_three_point_lights((0.0, 0.0, 0.0), 1.85)
    C.render_view(out_dir / "power_0u_lineup_front.png", (0.48, 0.18, 2.35), (0.0, 0.0, 0.0), lens=46.0)


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Build Phase 2 rack power accessories")
    parser.add_argument("--no-thumbs", action="store_true", help="Skip Cycles CPU thumbnail rendering")
    parser.add_argument("--preview-dir", type=str, default="", help="Optional dir for multi-asset Cycles preview PNGs")
    parser.add_argument("--only", type=str, default="", help="Comma-separated asset_keys to build")
    args = parser.parse_args(argv)

    only_set = {x.strip() for x in args.only.split(",") if x.strip()} if args.only else None
    built = []
    for key, fn in BUILDERS:
        if only_set and key not in only_set:
            continue
        info = fn(export=True, render_thumbs=not args.no_thumbs)
        built.append(info)
        print(f"BUILT {key}: dims={info['dims']}")

    if args.preview_dir:
        render_preview_sheet(Path(args.preview_dir))
        print(f"RENDERED previews to {args.preview_dir}")

    print(f"Total built: {len(built)} rack power assets.")


if __name__ == "__main__":
    main()
