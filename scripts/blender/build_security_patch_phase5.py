"""Build Phase 5 Security Appliances, Wireless ACs, Ops/ADC/TAP/OOB Devices,
and Rack Patch Panels / Sliding Rack ODFs (21 assets total).

Specs: docs/plans/rackvision_3d_blender_asset_and_slot_spec.md (§2.2, §4.4, §6.2, §8.2, §11, §13)

Deliverables (21 assets):
  1. Independent Vendor Firewalls & Wireless ACs (6, front_rail, pending_verification):
     - h3c_secpath_f1000_1u   : H3C brushed silver + red/charcoal 1U firewall
     - huawei_usg6000_1u      : Huawei metallic grey + dark faceplate + red 1U firewall
     - dptech_fw1000_1u       : DPtech steel-blue + cobalt 1U firewall
     - h3c_wx3500_ac_1u       : H3C silver 1U wireless AC
     - huawei_ac6805_1u       : Huawei dark aluminum 1U wireless AC
     - ruijie_ac_1u           : Ruijie blue-grey angled-vent 1U wireless AC
  2. Generic Security / Ops Registry Draft Entries (6, front_rail, generic_standard):
     - generic_firewall_2u    : 2U modular firewall (4x NIC slots)
     - rack__1u__7            : 1U generic security appliance
     - rack__2u__5            : 2U generic UTM/NGFW security appliance w/ HMI
     - rack__1u_adc           : 1U ADC load balancer w/ HMI
     - rack__1u_tap_npb       : 1U TAP/NPB optical packet broker
     - rack__1u_console_server: 1U OOB console server (32x RJ45 serial)
  3. Rack Patch Panels & Rack ODFs (9, short-depth front_rail, generic_standard):
     - generic_patch_panel_1u : 1U 24p Cat6 RJ45 patch panel (depth <= 0.15m)
     - rack__cat6_24_rj45     : 1U 24p Cat6 RJ45 patch panel w/ lacing bar (depth <= 0.15m)
     - rack__cat6a_24         : 1U 24p shielded Cat6A patch panel (depth <= 0.15m)
     - rack__cat6_48          : 2U 48p Cat6 RJ45 patch panel (depth <= 0.15m)
     - rack__lc_24            : 1U 24x LC duplex fiber patch panel (depth <= 0.15m)
     - rack__lc_48            : 1U 48x LC duplex HD fiber patch panel (depth <= 0.15m)
     - rack__mpo_mtp          : 1U MPO/MTP 4-cassette modular panel (depth <= 0.15m)
     - rack__1u_odf           : 1U sliding rack ODF tray w/ DRAWER_TRAY (depth <= 0.30m)
     - rack__2u_odf           : 2U sliding rack ODF tray w/ DRAWER_TRAY (depth <= 0.30m)

Usage:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background \
      --python scripts/blender/build_security_patch_phase5.py -- [--no-thumbs] [--only k1,k2]

IMPORTANT:
  - NEVER call bpy.ops.wm.read_factory_settings().
  - Uses Cycles CPU for direct WebP thumbnail & ortho front/rear renders.
  - Compact 256/512px procedural WebP PBR textures (q=74), <= 5 static mats,
    <= 4,500 tris for appliances, <= 2,500 tris for patch panels, total slice <= 4.0 MB.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

ASSET_VERSION = "3.1.0"
RAIL_Z = C.RAIL_FACE_Z          # +0.420m
EAR_W_TOTAL = C.EAR_OUTER_W     # 0.4826m
HOLE_X = C.HOLE_SPACING_X * 0.5 # 0.2325m
BODY_W = 0.440                  # standard 19" chassis body width
THUMB_DIR = C.THUMB_DIR

_IMG_CACHE: dict[str, bpy.types.Image] = {}


def _reset_cache() -> None:
    _IMG_CACHE.clear()


def u_height(u: int) -> float:
    return round(u * C.U_M - 0.0009, 5)


# ============================================================================
# Compact Procedural PBR & Silkscreen Texture Engine (NumPy -> Packed WebP)
# ============================================================================

_FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "D": ("11100", "10010", "10001", "10001", "10001", "10010", "11100"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01110", "10001", "10000", "10111", "10001", "10001", "01111"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10011", "10101", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    "+": ("00000", "00100", "00100", "11111", "00100", "00100", "00000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}


def _np_to_image(name: str, arr_rgba: np.ndarray, colorspace: str = "sRGB") -> bpy.types.Image:
    key = f"{name}|{colorspace}"
    cached = _IMG_CACHE.get(key)
    if cached is not None and cached.name in bpy.data.images:
        return cached
    h, w, _ = arr_rgba.shape
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    img.colorspace_settings.name = colorspace
    img.pixels.foreach_set(np.clip(arr_rgba, 0.0, 1.0).astype(np.float32).ravel())
    img.pack()
    _IMG_CACHE[key] = img
    return img


def _draw_rect(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int,
               rgb: tuple[float, float, float]) -> None:
    h, w, _ = buf.shape
    cx0, cx1 = max(0, int(x0)), min(w, int(x1))
    cy0, cy1 = max(0, int(y0)), min(h, int(y1))
    if cx1 <= cx0 or cy1 <= cy0:
        return
    buf[cy0:cy1, cx0:cx1, 0] = rgb[0]
    buf[cy0:cy1, cx0:cx1, 1] = rgb[1]
    buf[cy0:cy1, cx0:cx1, 2] = rgb[2]


def _draw_text(buf: np.ndarray, text: str, x: int, y_top: int, scale: int,
               rgb: tuple[float, float, float]) -> None:
    """Draw bitmap text with y_top measured from top of image (converted to Blender bottom-up)."""
    h, _, _ = buf.shape
    cx = x
    for ch in text.upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        for row_i, row in enumerate(glyph):
            for col_i, bit in enumerate(row):
                if bit == "1":
                    px0 = cx + col_i * scale
                    py1 = h - (y_top + row_i * scale)
                    py0 = py1 - scale
                    _draw_rect(buf, px0, py0, px0 + scale, py1, rgb)
        cx += 6 * scale


def make_brushed_pbr(
    name: str,
    base_rgb: tuple[float, float, float],
    metallic: float = 0.65,
    roughness: float = 0.38,
    grain: float = 0.045,
    seed: int = 11,
    size: int = 256,
    horizontal: bool = True,
) -> bpy.types.Material:
    """Create compact 256px brushed/powder-coat PBR material (Albedo + 128px ORM)."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    rng = np.random.default_rng(seed)
    streak = rng.normal(0.0, grain, (size, 1)) if horizontal else rng.normal(0.0, grain, (1, size))
    fine = rng.normal(0.0, grain * 0.25, (size, size))
    noise = streak + fine
    albedo = np.ones((size, size, 4), dtype=np.float32)
    for c in range(3):
        albedo[..., c] = np.clip(base_rgb[c] * (1.0 + noise), 0.025, 0.68)

    osize = 128
    rng2 = np.random.default_rng(seed + 37)
    r_var = rng2.normal(0.0, 0.024, (osize, 1)) + rng2.normal(0.0, 0.012, (osize, osize))
    orm = np.ones((osize, osize, 4), dtype=np.float32)
    orm[..., 0] = 0.94
    orm[..., 1] = np.clip(roughness + r_var, 0.28, 0.88)
    orm[..., 2] = metallic

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    t_col = nt.nodes.new("ShaderNodeTexImage")
    t_col.image = _np_to_image(f"TEX_{name}_col", albedo, "sRGB")
    nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

    t_orm = nt.nodes.new("ShaderNodeTexImage")
    t_orm.image = _np_to_image(f"TEX_{name}_orm", orm, "Non-Color")
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.mode = "RGB"
    nt.links.new(t_orm.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    try:
        ng = bpy.data.node_groups.get("glTF Material Output")
        if ng is None:
            ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
            ng.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        ao_node = nt.nodes.new("ShaderNodeGroup")
        ao_node.node_tree = ng
        nt.links.new(sep.outputs["Red"], ao_node.inputs["Occlusion"])
    except Exception:
        pass
    return mat


def make_badge_material(
    name: str,
    title: str,
    subtitle: str,
    bg_rgb: tuple[float, float, float],
    accent_rgb: tuple[float, float, float],
    fg_rgb: tuple[float, float, float] = (0.88, 0.90, 0.92),
    width: int = 512,
    height: int = 128,
) -> bpy.types.Material:
    """Create crisp silkscreen/brand nameplate texture (WebP compresses to ~2-4 KB)."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    buf = np.ones((height, width, 4), dtype=np.float32)
    buf[..., 0], buf[..., 1], buf[..., 2] = bg_rgb
    # Accent stripe left + subtle bottom rule
    _draw_rect(buf, 0, 0, 18, height, accent_rgb)
    _draw_rect(buf, 24, 12, width - 16, 18, accent_rgb)
    # Title & subtitle
    _draw_text(buf, title, 32, 22, 5, fg_rgb)
    if subtitle:
        sub_col = (fg_rgb[0] * 0.78, fg_rgb[1] * 0.80, fg_rgb[2] * 0.84)
        _draw_text(buf, subtitle, 34, 72, 3, sub_col)

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.42
    bsdf.inputs["Metallic"].default_value = 0.16
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = _np_to_image(f"TEX_{name}", buf, "sRGB")
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def make_patch_label_material(
    name: str,
    header: str,
    port_count: int,
    rows: int,
    bg_rgb: tuple[float, float, float],
    accent_rgb: tuple[float, float, float],
) -> bpy.types.Material:
    """Create crisp 512x64 numbered silkscreen strip for patch panels & ODFs."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    w, h = 512, 64
    buf = np.ones((h, w, 4), dtype=np.float32)
    buf[..., 0], buf[..., 1], buf[..., 2] = bg_rgb
    _draw_rect(buf, 0, h - 8, w, h, accent_rgb)
    _draw_rect(buf, 0, 0, w, 5, accent_rgb)
    # Left header label
    _draw_text(buf, header, 8, 16, 2, (0.90, 0.92, 0.94))
    # Port group numbers across strip
    per_row = max(4, port_count // max(1, rows))
    n_groups = min(8, max(4, per_row // 4))
    start_x = 148
    span_x = w - start_x - 10
    for g in range(n_groups):
        gx = start_x + int((g + 0.1) * span_x / n_groups)
        p_start = int(g * per_row / n_groups) + 1
        p_end = int((g + 1) * per_row / n_groups)
        lbl = f"{p_start}-{p_end}"
        _draw_rect(buf, gx - 2, 12, gx + len(lbl) * 12 + 2, 46, (0.80, 0.83, 0.86))
        _draw_text(buf, lbl, gx, 22, 2, (0.08, 0.10, 0.14))

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.44
    bsdf.inputs["Metallic"].default_value = 0.10
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = _np_to_image(f"TEX_{name}", buf, "sRGB")
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def make_hmi_material(name: str, title: str, accent_rgb: tuple[float, float, float]) -> bpy.types.Material:
    """Create compact 256x128 emissive LCD telemetry screen for ADC / 2U Security Gateway."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    w, h = 256, 128
    buf = np.ones((h, w, 4), dtype=np.float32)
    buf[..., 0], buf[..., 1], buf[..., 2] = (0.03, 0.08, 0.12)
    _draw_rect(buf, 0, h - 22, w, h, accent_rgb)
    _draw_text(buf, title, 8, 5, 2, (0.92, 0.96, 0.98))
    # Live status bars
    _draw_rect(buf, 10, 48, 120, 96, (0.05, 0.14, 0.20))
    for i, bh in enumerate((18, 28, 36, 24, 34, 30)):
        _draw_rect(buf, 16 + i * 16, 52, 26 + i * 16, 52 + bh, (0.14, 0.78, 0.62))
    _draw_rect(buf, 132, 48, 246, 96, (0.05, 0.14, 0.20))
    _draw_text(buf, "OK 99.9", 140, 44, 2, (0.20, 0.88, 0.50))
    _draw_text(buf, "HA ACT", 140, 68, 2, (0.28, 0.76, 0.94))
    _draw_rect(buf, 10, 12, 246, 38, (0.05, 0.12, 0.18))
    _draw_text(buf, "TRAFFIC NORMAL", 16, 94, 2, (0.72, 0.84, 0.90))

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.26
    bsdf.inputs["Metallic"].default_value = 0.10
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = _np_to_image(f"TEX_{name}", buf, "sRGB")
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 0.65
    return mat


# ============================================================================
# Lean Low-Poly Geometry & Port Bank Builders (<=4500 / <=2500 tris)
# ============================================================================

def _add_quad_to_bm(bm: bmesh.types.BMesh, w: float, h: float,
                    gx: float, gy: float, gz: float, facing: str = "+Z") -> None:
    uv = bm.loops.layers.uv.verify()
    p = C.bl_pos(gx, gy, gz)
    hw, hh = w * 0.5, h * 0.5
    if facing == "+Z":
        vs = [bm.verts.new((p.x - hw, p.y, p.z - hh)), bm.verts.new((p.x + hw, p.y, p.z - hh)),
              bm.verts.new((p.x + hw, p.y, p.z + hh)), bm.verts.new((p.x - hw, p.y, p.z + hh))]
    else:
        vs = [bm.verts.new((p.x + hw, p.y, p.z - hh)), bm.verts.new((p.x - hw, p.y, p.z - hh)),
              bm.verts.new((p.x - hw, p.y, p.z + hh)), bm.verts.new((p.x + hw, p.y, p.z + hh))]
    f = bm.faces.new(vs)
    for lp, coords in zip(f.loops, ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))):
        lp[uv].uv = coords


def _add_grouped_port_bank(
    bm_cage: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_insert: bmesh.types.BMesh,
    root: bpy.types.Object,
    x_start: float,
    y_center: float,
    z_face: float,
    count: int,
    pitch: float,
    port_w: float,
    port_h: float,
    media: str,
    start_index: int,
    slot: int = 1,
    add_leds: bool = False,
    led_mat: bpy.types.Material | None = None,
    led_y_offset: float = 0.0,
    lip_d: float = 0.0034,
    insert_style: str = "rj45",
) -> int:
    """Build a continuous recessed multi-port cage bank (~18-30 tris/port) + PORT_ANCHOR_* (+ optional PORT_LED_*)."""
    total_w = count * pitch + 0.0014
    cx = x_start + (count - 1) * pitch * 0.5
    wall = max(0.0007, (pitch - port_w) * 0.5)
    bar_h = 0.0011

    # Top and bottom continuous frame rails of the bank
    C.add_box_to_bm(bm_cage, total_w, bar_h, lip_d, cx, y_center + port_h * 0.5 + bar_h * 0.5, z_face + lip_d * 0.5)
    C.add_box_to_bm(bm_cage, total_w, bar_h, lip_d, cx, y_center - port_h * 0.5 - bar_h * 0.5, z_face + lip_d * 0.5)
    # N+1 vertical dividers
    for i in range(count + 1):
        dx = x_start - pitch * 0.5 + i * pitch
        C.add_box_to_bm(bm_cage, wall, port_h, lip_d, dx, y_center, z_face + lip_d * 0.5)

    # Continuous dark recessed interior cavity quad strictly proud of bezel plate
    _add_quad_to_bm(bm_cav, total_w - 0.001, port_h + 0.0004, cx, y_center, z_face + 0.0005, facing="+Z")

    for i in range(count):
        px = x_start + i * pitch
        p_idx = start_index + i
        # Interior keyed detail (lean 1 quad or 1 micro-bar -> 2-12 tris/port)
        if insert_style == "rj45":
            _add_quad_to_bm(bm_insert, port_w * 0.58, port_h * 0.22, px, y_center - port_h * 0.24, z_face + 0.0011, facing="+Z")
            C.add_box_to_bm(bm_cav, port_w * 0.36, port_h * 0.22, 0.0012, px, y_center + port_h * 0.30, z_face + 0.0010)
        elif insert_style in ("sfp", "qsfp"):
            C.add_box_to_bm(bm_insert, port_w * 0.72, 0.0014, 0.0016, px, y_center - port_h * 0.14, z_face + 0.0014)
        elif insert_style == "lc_duplex":
            # Dual optical ferrule sleeves inside colored coupler
            C.add_box_to_bm(bm_insert, port_w * 0.88, port_h * 0.84, 0.0020, px, y_center, z_face + 0.0012)
            _add_quad_to_bm(bm_cav, port_w * 0.28, port_h * 0.42, px - port_w * 0.21, y_center, z_face + 0.0023, facing="+Z")
            _add_quad_to_bm(bm_cav, port_w * 0.28, port_h * 0.42, px + port_w * 0.21, y_center, z_face + 0.0023, facing="+Z")
        elif insert_style == "mpo":
            C.add_box_to_bm(bm_insert, port_w * 0.86, port_h * 0.78, 0.0022, px, y_center, z_face + 0.0013)
            _add_quad_to_bm(bm_cav, port_w * 0.56, port_h * 0.34, px, y_center, z_face + 0.0025, facing="+Z")

        C.add_anchor(
            f"PORT_ANCHOR_FRONT_{slot}_{p_idx:02d}",
            px, y_center, z_face + lip_d,
            root,
            extras={
                "component_type": "port_anchor",
                "slot": slot,
                "subslot": 0,
                "port_index": p_idx,
                "media": media,
                "connection_face": "front",
                "plug_insert_depth_m": 0.008,
            },
            facing="+Z",
        )
        if add_leds and led_mat is not None:
            C.add_led(
                f"PORT_LED_{slot}_{p_idx:02d}",
                px, y_center + led_y_offset, z_face + lip_d + 0.0005,
                0.0026, 0.0018, 0.0012,
                led_mat, root,
                extras={
                    "component_type": "port_led",
                    "slot": slot,
                    "port_index": p_idx,
                    "connection_face": "front",
                },
            )
    return start_index + count


def _add_mounting_ears(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    h: float,
    ear_t: float = 0.0030,
    side_return_d: float = 0.022,
    screw_r: float = 0.0030,
) -> None:
    """19" front mounting ears: outer width 0.4826m, inner face strictly Z=+0.420m."""
    ear_w = (EAR_W_TOTAL - BODY_W) * 0.5  # 0.0213m
    ys = (-h * 0.28, h * 0.28) if h < 0.06 else (-h * 0.36, 0.0, h * 0.36)
    for s in (-1, 1):
        ex = s * (BODY_W * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_metal, ear_w, h, ear_t, ex, 0.0, RAIL_Z + ear_t * 0.5)
        # Side mounting bracket flange along chassis side
        C.add_box_to_bm(bm_metal, 0.0024, h - 0.002, side_return_d,
                        s * (BODY_W * 0.5 + 0.0012), 0.0, RAIL_Z - side_return_d * 0.5)
        for sy in ys:
            # Lean 6-sided screw cap + dark recess quad
            C.add_box_to_bm(bm_metal, screw_r * 1.9, screw_r * 1.9, 0.0016,
                            s * HOLE_X, sy, RAIL_Z + ear_t + 0.0008)
            _add_quad_to_bm(bm_cav, screw_r * 1.0, screw_r * 0.4,
                            s * HOLE_X, sy, RAIL_Z + ear_t + 0.0017, facing="+Z")


def _add_pull_handles(
    bm_handle: bmesh.types.BMesh,
    h: float,
    z_front: float,
    protrude: float = 0.014,
    x_pos: float = 0.209,
    style: str = "rounded",
) -> None:
    """Add left/right 19" front pull handles keeping maxZ safely <= 0.445m."""
    bar_h = min(h - 0.008, 0.056)
    for s in (-1, 1):
        hx = s * x_pos
        if style == "rounded":
            # Standoff posts + smooth vertical grip bar
            for sy in (-bar_h * 0.38, bar_h * 0.38):
                C.add_box_to_bm(bm_handle, 0.0055, 0.0055, protrude, hx, sy, z_front + protrude * 0.5)
            C.add_box_to_bm(bm_handle, 0.0060, bar_h, 0.0055, hx, 0.0, z_front + protrude - 0.0025)
        elif style == "chamfered":
            # Heavy industrial angular pull bracket
            for sy in (-bar_h * 0.40, bar_h * 0.40):
                C.add_box_to_bm(bm_handle, 0.0075, 0.0065, protrude, hx, sy, z_front + protrude * 0.5)
            C.add_box_to_bm(bm_handle, 0.0080, bar_h + 0.002, 0.0045, hx, 0.0, z_front + protrude - 0.0020)
        elif style == "slim_tab":
            # Low-profile recessed thumb-pull flange (Huawei/AC style)
            C.add_box_to_bm(bm_handle, 0.0065, bar_h * 0.85, protrude * 0.72, hx, 0.0, z_front + protrude * 0.36)


def _add_vent_grille(
    bm_bars: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, z_face: float,
    w: float, h: float,
    style: str = "horizontal",
    count: int = 5,
) -> None:
    """Real recessed vent cavity + crisp physical louver slats (zero flat black stickers)."""
    _add_quad_to_bm(bm_cav, w, h, gx, gy, z_face + 0.0004, facing="+Z")
    # Perimeter recess frame
    t = 0.0016
    d = 0.0024
    C.add_box_to_bm(bm_bars, w + t * 2, t, d, gx, gy + h * 0.5 + t * 0.5, z_face + d * 0.5)
    C.add_box_to_bm(bm_bars, w + t * 2, t, d, gx, gy - h * 0.5 - t * 0.5, z_face + d * 0.5)
    C.add_box_to_bm(bm_bars, t, h, d, gx - w * 0.5 - t * 0.5, gy, z_face + d * 0.5)
    C.add_box_to_bm(bm_bars, t, h, d, gx + w * 0.5 + t * 0.5, gy, z_face + d * 0.5)

    if style == "horizontal":
        step = h / (count + 1)
        for i in range(1, count + 1):
            sy = gy - h * 0.5 + i * step
            C.add_box_to_bm(bm_bars, w, 0.0014, d * 0.85, gx, sy, z_face + d * 0.45)
    elif style == "vertical":
        step = w / (count + 1)
        for i in range(1, count + 1):
            sx = gx - w * 0.5 + i * step
            C.add_box_to_bm(bm_bars, 0.0016, h, d * 0.85, sx, gy, z_face + d * 0.45)
    elif style == "angled":
        # Ruijie-style signature angled slash louvers
        step = w / (count + 1)
        for i in range(1, count + 1):
            sx = gx - w * 0.5 + i * step
            pos = C.bl_pos(sx, gy, z_face + d * 0.5)
            mat = (
                Matrix.Translation(pos)
                @ Matrix.Rotation(math.radians(24), 4, "Y")
                @ Matrix.Diagonal((0.0020, d * 0.9, h * 0.92, 1.0))
            )
            bmesh.ops.create_cube(bm_bars, size=1.0, matrix=mat)


def _add_nic_slot_bay(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_accent: bmesh.types.BMesh,
    root: bpy.types.Object,
    slot_num: int,
    gx: float, gy: float, z_face: float,
    w: float, h: float,
    slot_depth: float = 0.140,
) -> None:
    """Build recessed front NIC expansion bay w/ captive thumbscrews + NIC_SLOT_XX_ANCHOR."""
    frame_t = 0.0018
    lip_d = 0.0028
    # Outer bezel trim around expansion blank cover
    C.add_box_to_bm(bm_metal, w, frame_t, lip_d, gx, gy + h * 0.5 - frame_t * 0.5, z_face + lip_d * 0.5)
    C.add_box_to_bm(bm_metal, w, frame_t, lip_d, gx, gy - h * 0.5 + frame_t * 0.5, z_face + lip_d * 0.5)
    C.add_box_to_bm(bm_metal, frame_t, h, lip_d, gx - w * 0.5 + frame_t * 0.5, gy, z_face + lip_d * 0.5)
    C.add_box_to_bm(bm_metal, frame_t, h, lip_d, gx + w * 0.5 - frame_t * 0.5, gy, z_face + lip_d * 0.5)
    # Recessed blank cover plate inside seam
    _add_quad_to_bm(bm_cav, w - frame_t * 2.2, h - frame_t * 2.2, gx, gy, z_face + 0.0005, facing="+Z")
    C.add_box_to_bm(bm_metal, w - frame_t * 3.4, h - frame_t * 3.4, 0.0014, gx, gy, z_face + 0.0014)
    # Left & right knurled captive thumbscrews
    for s in (-1, 1):
        C.add_box_to_bm(bm_accent, 0.0044, 0.0044, 0.0036, gx + s * (w * 0.5 - 0.0055), gy, z_face + 0.0028)

    slot_id = f"NIC_SLOT_{slot_num:02d}"
    C.add_anchor(
        f"{slot_id}_ANCHOR",
        gx, gy, z_face + 0.0018,
        root,
        extras={
            "component_type": "slot_anchor",
            "slot_id": slot_id,
            "slot_number": slot_num,
            "slot_kind": "nic_bay",
            "orientation": "horizontal",
            "connection_face": "front",
            "slot_dims_m": [round(w, 4), round(h, 4), round(slot_depth, 4)],
            "accepted_fru_types": ["std_nic_4xge", "std_nic_4xsfp_plus", "std_nic_blank"],
            "default_fru_key": "fru_std_nic_blank",
        },
        facing="+Z",
    )


def _add_rear_dual_psu_and_fans(
    bm_metal: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_accent: bmesh.types.BMesh,
    root: bpy.types.Object,
    led_status_mat: bpy.types.Material,
    h: float,
    z_rear: float,
    fan_count: int = 2,
) -> None:
    """Build authentic rear panel: dual hot-swap PSU bays w/ C14 inlets + POWER_INLET_PSU1/2_ANCHOR + exhaust grilles."""
    psu_w = 0.078
    psu_h = min(h - 0.007, 0.036)
    psu_y = -h * 0.5 + psu_h * 0.5 + 0.0035 if h > 0.06 else 0.0
    psu_xs = (-0.165, -0.078)

    for idx, (px, feed) in enumerate(zip(psu_xs, ("A", "B")), start=1):
        # PSU bezel frame & pull tab on rear (-Z face)
        C.add_box_to_bm(bm_metal, psu_w, psu_h, 0.0026, px, psu_y, z_rear - 0.0013)
        # Colored release latch (A/B visual differentiation)
        C.add_box_to_bm(bm_accent, 0.007, psu_h * 0.55, 0.0055, px - psu_w * 0.42, psu_y, z_rear - 0.0030)
        # C14 power inlet recess
        inlet_x = px + 0.012
        inlet_w, inlet_h = 0.024, 0.016
        _add_quad_to_bm(bm_cav, inlet_w, inlet_h, inlet_x, psu_y, z_rear - 0.0028, facing="-Z")
        # 3 brass-colored IEC pins (represented cleanly in accent/metal without extra material)
        for bx, by in ((0.0, 0.0034), (-0.006, -0.0024), (0.006, -0.0024)):
            C.add_box_to_bm(bm_metal, 0.0020, 0.0038, 0.0026, inlet_x + bx, psu_y + by, z_rear - 0.0036)
        # PSU vent micro-slats
        _add_quad_to_bm(bm_cav, 0.018, psu_h * 0.56, px - 0.014, psu_y, z_rear - 0.0028, facing="-Z")

        C.add_anchor(
            f"POWER_INLET_PSU{idx}_ANCHOR",
            inlet_x, psu_y, z_rear - 0.0032,
            root,
            extras={
                "component_type": "power_inlet_anchor",
                "psu_id": f"PSU_{idx}",
                "inlet_type": "c14",
                "feed_preference": feed,
                "connection_face": "rear",
            },
            facing="-Z",
        )
        C.add_led(
            f"STATUS_LED_PWR_PSU{idx}",
            px + psu_w * 0.40, psu_y + psu_h * 0.24, z_rear - 0.0030,
            0.0030, 0.0024, 0.0012,
            led_status_mat, root,
            extras={
                "component_type": "status_led",
                "led_channel": "power",
                "module_id": f"PSU_{idx}",
                "connection_face": "rear",
            },
        )

    # Rear exhaust fan grilles on right side
    fan_area_x0 = -0.015
    fan_area_x1 = 0.200
    fw = min(0.056, (fan_area_x1 - fan_area_x0) / max(1, fan_count) - 0.010)
    fh = min(h - 0.008, 0.036 if h < 0.06 else 0.064)
    for fi in range(fan_count):
        fx = fan_area_x0 + (fi + 0.5) * (fan_area_x1 - fan_area_x0) / fan_count
        _add_quad_to_bm(bm_cav, fw, fh, fx, 0.0, z_rear - 0.0006, facing="-Z")
        # Horizontal fan guard bars
        for b in range(4):
            by = -fh * 0.36 + b * (fh * 0.72 / 3.0)
            C.add_box_to_bm(bm_metal, fw, 0.0016, 0.0018, fx, by, z_rear - 0.0014)
        C.add_box_to_bm(bm_metal, 0.0020, fh, 0.0018, fx, 0.0, z_rear - 0.0014)


# ============================================================================
# Compact Export, LOD1/LOD2, & Direct WebP Studio Thumbnail Pipeline
# ============================================================================

def _export_glb_compact(rel_name: str, quality: int = 74) -> tuple[list[Path], list[float], list[float], list[float]]:
    root = bpy.data.objects["NEXORA_ASSET_ROOT"]
    C.batch_apply_all_modifiers_and_transforms(root)
    mn, mx, exact_dims = C.compute_gltf_bbox(root)
    if "dimensionsM" in bpy.context.scene:
        bpy.context.scene["dimensionsM"] = exact_dims
    if "assetVersion" not in bpy.context.scene:
        bpy.context.scene["assetVersion"] = ASSET_VERSION

    paths: list[Path] = []
    first: Path | None = None
    for d in (C.BUILD_GLB_DIR, C.PUBLIC_GLB_DIR):
        p = d / rel_name
        p.parent.mkdir(parents=True, exist_ok=True)
        if first is None:
            bpy.ops.export_scene.gltf(
                filepath=str(p),
                export_format="GLB",
                export_yup=True,
                export_apply=False,
                export_texcoords=True,
                export_normals=True,
                export_materials="EXPORT",
                export_extras=True,
                export_image_format="WEBP",
                export_image_quality=quality,
                export_draco_mesh_compression_enable=False,
                use_selection=False,
            )
            first = p
        else:
            p.write_bytes(first.read_bytes())
        paths.append(p)
    return paths, mn, mx, exact_dims


def _export_lod_compact(
    rel_name: str,
    tier: str,
    mn: list[float],
    mx: list[float],
    main_rgba: tuple[float, float, float, float],
    accent_rgba: tuple[float, float, float, float],
    scene_extras: dict,
) -> None:
    C.clear_scene()
    _reset_cache()
    root = C.create_root()
    w, h, d = mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]
    cx, cy, cz = (mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5

    mat = C.make_solid_pbr(f"MAT_{tier}_MAIN", main_rgba, metallic=0.48, roughness=0.42)
    bm = bmesh.new()
    C.add_box_to_bm(bm, w, h, d, cx, cy, cz)
    C._finalize_bm_obj(f"GEO_{tier}_SHELL", bm, mat, root, bevel_w=0.0, weighted_normal=False, uv_scale=2.0)

    if tier == "LOD1":
        mat_a = C.make_solid_pbr(f"MAT_{tier}_ACCENT", accent_rgba, metallic=0.35, roughness=0.38)
        bm_a = bmesh.new()
        # Front bezel accent bar tucked flush inside outer silhouette so bbox matches LOD0 identically
        C.add_box_to_bm(bm_a, w * 0.86, min(h * 0.24, 0.012), 0.002, cx, cy + h * 0.28, mx[2] - 0.0012)
        C._finalize_bm_obj(f"GEO_{tier}_ACCENT", bm_a, mat_a, root, bevel_w=0.0, weighted_normal=False, uv_scale=2.0)

    lod_extras = dict(scene_extras)
    lod_extras["lodTier"] = tier
    lod_extras["dimensionsM"] = [round(w, 5), round(h, 5), round(d, 5)]
    C.set_scene_extras(lod_extras)
    sub = "lod1" if tier == "LOD1" else "lod2"
    _export_glb_compact(f"{sub}/{rel_name}", quality=72)


def _render_webp_thumbs(asset_key: str, mn: list[float], mx: list[float]) -> None:
    """Render Cycles CPU front/rear transparent ortho + 512x512 hero thumb directly as WebP."""
    cx, cy, cz = (mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5
    w, h, d = mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]
    center = (cx, cy, cz)
    span = max(w, h, d, 0.30)

    def _set_webp(q: int) -> None:
        scene = bpy.context.scene
        scene.render.image_settings.file_format = "WEBP"
        scene.render.image_settings.quality = q

    oh = max(160, int(512 * min(0.80, max(0.32, (h / max(w, 0.05)) * 1.45))))
    C.setup_studio_render(512, oh, samples=12, transparent=True)
    _set_webp(75)
    C.add_three_point_lights(center, max(0.50, span))
    ortho_s = max(w * 1.08, h * 1.25)
    C.render_view(THUMB_DIR / f"{asset_key}_front.webp", (cx, cy, mx[2] + 0.85), center, ortho_scale=ortho_s)
    C.render_view(THUMB_DIR / f"{asset_key}_rear.webp", (cx, cy, mn[2] - 0.85), center, ortho_scale=ortho_s)

    C.setup_studio_render(512, 512, samples=16, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
    _set_webp(75)
    C.add_three_point_lights(center, max(0.50, span))
    dist = max(0.46, span * 1.55)
    C.render_view(
        THUMB_DIR / f"{asset_key}_thumb.webp",
        (cx + dist * 0.56, cy + dist * 0.38, mx[2] + dist * 0.78),
        (cx, cy, cz + d * 0.12),
        lens=48.0,
    )


def _finalize_asset(
    asset_key: str,
    blend_subdir: str,
    extras: dict,
    lod_main_rgba: tuple[float, float, float, float],
    lod_accent_rgba: tuple[float, float, float, float],
    do_thumbs: bool = True,
) -> dict:
    C.set_scene_extras(extras)
    C.save_blend(f"{blend_subdir}/{asset_key}.blend")
    paths, mn, mx, dims = _export_glb_compact(f"{asset_key}.glb", quality=74)
    if do_thumbs:
        _render_webp_thumbs(asset_key, mn, mx)

    lod_extras = dict(extras)
    lod_extras["dimensionsM"] = dims
    _export_lod_compact(f"{asset_key}.glb", "LOD1", mn, mx, lod_main_rgba, lod_accent_rgba, lod_extras)
    _export_lod_compact(f"{asset_key}.glb", "LOD2", mn, mx, lod_main_rgba, lod_accent_rgba, lod_extras)
    return {
        "asset_key": asset_key,
        "dims": dims,
        "size_kb": round(paths[1].stat().st_size / 1024.0, 1),
    }


def _make_appliance_extras(
    asset_key: str,
    vendor: str,
    family: str,
    category: str,
    height_u: int,
    dim_status: str,
    depth_m: float,
    airflow: str = "front_to_back",
) -> dict:
    h = u_height(height_u)
    z_front = RAIL_Z + 0.012
    z_rear = RAIL_Z - depth_m
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": ASSET_VERSION,
        "vendor": vendor,
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_W_TOTAL, h, depth_m],
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": dim_status,
        "focusZones": {
            "leds": {"center": [-0.15, 0.0, z_front], "face": "front", "distanceM": 0.16},
            "ports": {"center": [-0.02, 0.0, z_front], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.12, 0.0, z_front], "face": "front", "distanceM": 0.18},
            "psu": {"center": [-0.12, 0.0, z_rear], "face": "rear", "distanceM": 0.22},
        },
        "rackvisionSilkscreen": [-0.16, h * 0.34, z_front, 0.11, 0.008],
    }


def _make_passive_extras(
    asset_key: str,
    family: str,
    category: str,
    height_u: int,
    depth_m: float,
) -> dict:
    h = u_height(height_u)
    z_front = RAIL_Z + 0.010
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": ASSET_VERSION,
        "vendor": "generic",
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_W_TOTAL, h, depth_m],
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "ports": {"center": [0.0, 0.0, z_front], "face": "front", "distanceM": 0.26},
        },
        "rackvisionSilkscreen": [-0.16, h * 0.35, z_front, 0.10, 0.007],
    }


# ============================================================================
# GROUP 1: 6 Independent Vendor Firewalls & Wireless ACs (front_rail)
# ============================================================================

def build_vendor_1u_appliance(
    asset_key: str,
    vendor: str,
    family: str,
    category: str,
    badge_title: str,
    badge_sub: str,
    face_rgb: tuple[float, float, float],
    body_rgb: tuple[float, float, float],
    accent_rgb: tuple[float, float, float],
    badge_bg: tuple[float, float, float],
    badge_fg: tuple[float, float, float],
    handle_style: str,
    vent_style: str,
    port_layout: str,
    depth_m: float = 0.42,
    seed: int = 11,
    do_thumbs: bool = True,
) -> dict:
    """Build distinct 1U vendor firewall or wireless AC (<=5 static mats, <=4500 tris)."""
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)  # 0.04355m
    bezel_d = 0.0070
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m

    # Strictly 5 static materials + 2 dynamic LED materials
    mat_face = make_brushed_pbr(f"MAT_{asset_key}_FACE", face_rgb, metallic=0.62, roughness=0.38, grain=0.048, seed=seed, size=128)
    mat_metal = C.make_solid_pbr(f"MAT_{asset_key}_METAL", (*body_rgb, 1.0), metallic=0.72, roughness=0.36)
    mat_accent = C.make_solid_pbr(f"MAT_{asset_key}_ACCENT", (*accent_rgb, 1.0), metallic=0.28, roughness=0.34)
    mat_cav = C.make_solid_pbr(f"MAT_{asset_key}_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_badge = make_badge_material(f"MAT_{asset_key}_BADGE", badge_title, badge_sub, badge_bg, accent_rgb, badge_fg)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face = bmesh.new()
    bm_metal = bmesh.new()
    bm_accent = bmesh.new()
    bm_cav = bmesh.new()

    # Main 19" chassis box (use face material only on front bezel; metal on enclosure)
    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    # Front faceplate (Z = RAIL_Z .. RAIL_Z + bezel_d)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)

    # Distinct vendor styling flourishes on front bezel
    if vendor == "h3c" and category == "firewall":
        # H3C SecPath: bold left red vertical bar + top thin red hairline + charcoal recessed port strip
        C.add_box_to_bm(bm_accent, 0.007, h - 0.004, 0.0024, -0.196, 0.0, z_face + 0.0012)
        C.add_box_to_bm(bm_accent, 0.382, 0.0024, 0.0016, 0.0, h * 0.5 - 0.0024, z_face + 0.0008)
        C.add_box_to_bm(bm_cav, 0.210, h - 0.011, 0.0012, -0.028, -0.001, z_face + 0.0005)
    elif vendor == "huawei" and category == "firewall":
        # Huawei USG: stepped dark charcoal center faceplate + red top-left chevron bar + silver bottom lip
        C.add_box_to_bm(bm_accent, 0.044, 0.0038, 0.0022, -0.172, h * 0.5 - 0.0042, z_face + 0.0011)
        C.add_box_to_bm(bm_metal, 0.412, 0.0032, 0.0022, 0.0, -h * 0.5 + 0.0028, z_face + 0.0011)
    elif vendor == "dptech":
        # DPtech FW1000: cobalt chevron band left + cobalt lower rail + chamfered recessed center frame
        C.add_box_to_bm(bm_accent, 0.010, h - 0.005, 0.0026, -0.194, 0.0, z_face + 0.0013)
        C.add_box_to_bm(bm_accent, 0.390, 0.0034, 0.0018, 0.002, -h * 0.5 + 0.0030, z_face + 0.0009)
        C.add_box_to_bm(bm_metal, 0.390, 0.0024, 0.0016, 0.002, h * 0.5 - 0.0026, z_face + 0.0008)
    elif vendor == "h3c" and category == "wireless_ac":
        # H3C WX3500: silver faceplate + crisp red badge strip + recessed dark LED pillar
        C.add_box_to_bm(bm_accent, 0.005, h - 0.006, 0.0020, -0.130, 0.0, z_face + 0.0010)
        C.add_box_to_bm(bm_cav, 0.022, h - 0.008, 0.0016, -0.114, 0.0, z_face + 0.0008)
    elif vendor == "huawei" and category == "wireless_ac":
        # Huawei AC6805: dark anodized bezel + brushed silver upper/lower chamfer rails + red left jewel
        C.add_box_to_bm(bm_metal, 0.420, 0.0028, 0.0020, 0.0, h * 0.5 - 0.0022, z_face + 0.0010)
        C.add_box_to_bm(bm_metal, 0.420, 0.0028, 0.0020, 0.0, -h * 0.5 + 0.0022, z_face + 0.0010)
        C.add_box_to_bm(bm_accent, 0.012, 0.014, 0.0024, -0.194, 0.007, z_face + 0.0012)
    elif vendor == "ruijie":
        # Ruijie AC: cyan-blue signature horizontal light bar top-left + beveled blue-grey face trim
        C.add_box_to_bm(bm_accent, 0.115, 0.0036, 0.0024, -0.135, h * 0.5 - 0.0046, z_face + 0.0012)
        C.add_box_to_bm(bm_accent, 0.006, h - 0.008, 0.0022, 0.195, 0.0, z_face + 0.0011)

    # 19" mounting ears & side handles
    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal if vendor in ("h3c", "huawei") else bm_face, h, z_face,
                      protrude=0.013, x_pos=0.209, style=handle_style)

    # Left intake ventilation grille (distinct per vendor)
    _add_vent_grille(bm_face, bm_cav, -0.162, -0.004, z_face, 0.048, 0.020, style=vent_style, count=5)

    # Brand badge plate (clean UV [0,1] quad, seated proud of bezel & red hairline)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.058, 0.013, -0.158, 0.011, z_face + 0.0022, mat_badge, parent=root, facing="+Z")

    # System & Alarm LEDs
    for idx, (lname, ch, lx) in enumerate((("STATUS_LED_SYS", "sys", -0.120), ("STATUS_LED_ALM", "alarm", -0.112))):
        C.add_led(
            lname, lx, 0.008, z_face + 0.0014,
            0.0032, 0.0022, 0.0012, mat_led_s, root,
            extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"},
        )

    # Ports layout
    p_next = 1
    if port_layout == "fw_8ge_4sfp":
        # CON/MGMT (2x RJ45 stacked/inline) + 8x GE RJ45 + 4x 10G SFP+
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.098, y_center=-0.002, z_face=z_face,
            count=2, pitch=0.0155, port_w=0.0135, port_h=0.0115,
            media="mgmt_rj45", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085,
            insert_style="rj45",
        )
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.056, y_center=-0.002, z_face=z_face,
            count=8, pitch=0.0150, port_w=0.0130, port_h=0.0115,
            media="rj45", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085,
            insert_style="rj45",
        )
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=0.072, y_center=-0.002, z_face=z_face,
            count=4, pitch=0.0155, port_w=0.0138, port_h=0.0095,
            media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080,
            insert_style="sfp",
        )
        # Dual compact NIC expansion slots on right (stacked 2-bay or side-by-side)
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 1, 0.162, 0.009, z_face, 0.062, 0.015)
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 2, 0.162, -0.009, z_face, 0.062, 0.015)
    elif port_layout == "ac_12sfp_2qsfp":
        # Huawei AC6805: 2x6 10G SFP+ + 2x 40G QSFP28 + 2x NIC slots
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.092, y_center=0.007, z_face=z_face,
            count=6, pitch=0.0152, port_w=0.0136, port_h=0.0090,
            media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0068,
            insert_style="sfp",
        )
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.092, y_center=-0.008, z_face=z_face,
            count=6, pitch=0.0152, port_w=0.0136, port_h=0.0090,
            media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=-0.0068,
            insert_style="sfp",
        )
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=0.014, y_center=-0.001, z_face=z_face,
            count=2, pitch=0.0220, port_w=0.0190, port_h=0.0100,
            media="qsfp28", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080,
            insert_style="qsfp",
        )
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 1, 0.095, 0.0, z_face, 0.056, 0.024)
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 2, 0.160, 0.0, z_face, 0.056, 0.024)

    # Rear dual PSU inlets & exhaust fans
    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=2)

    # Finalize merged meshes (bevel_segs=1 on face/metal for crisp highlights & low tri count)
    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0007, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_VENDOR_ACCENT", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, vendor, family, category, 1, "pending_verification", depth_m)
    return _finalize_asset(
        asset_key, "security", extras,
        (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs,
    )


# ============================================================================
# GROUP 2: 6 Generic Security / Ops Appliances (front_rail, generic_standard)
# ============================================================================

def build_generic_2u_firewall(
    asset_key: str,
    family: str,
    badge_title: str,
    with_hmi: bool,
    depth_m: float,
    accent_rgb: tuple[float, float, float],
    seed: int,
    do_thumbs: bool = True,
) -> dict:
    """Build 2U generic firewall (`generic_firewall_2u`) or 2U UTM/NGFW (`rack__2u__5`)."""
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(2)  # 0.08800m
    bezel_d = 0.0080
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m
    face_rgb = (0.14, 0.17, 0.21) if not with_hmi else (0.18, 0.21, 0.25)

    mat_face = make_brushed_pbr(f"MAT_{asset_key}_FACE", face_rgb, metallic=0.58, roughness=0.40, seed=seed, size=128)
    mat_metal = C.make_solid_pbr(f"MAT_{asset_key}_METAL", (0.34, 0.38, 0.43, 1.0), metallic=0.72, roughness=0.36)
    mat_accent = C.make_solid_pbr(f"MAT_{asset_key}_ACCENT", (*accent_rgb, 1.0), metallic=0.26, roughness=0.36)
    mat_cav = C.make_solid_pbr(f"MAT_{asset_key}_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    if with_hmi:
        mat_fifth = make_hmi_material(f"MAT_{asset_key}_HMI", "UTM NGFW 2U", accent_rgb)
    else:
        mat_fifth = make_badge_material(f"MAT_{asset_key}_BADGE", badge_title, "2U MODULAR SECURITY", (0.10, 0.13, 0.17), accent_rgb)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face = bmesh.new()
    bm_metal = bmesh.new()
    bm_accent = bmesh.new()
    bm_cav = bmesh.new()

    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    # Center horizontal divider bar between upper expansion deck and lower fixed-port deck
    C.add_box_to_bm(bm_accent, 0.398, 0.0034, 0.0024, 0.0, 0.002, z_face + 0.0012)

    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal, h, z_face, protrude=0.015, x_pos=0.209, style="chamfered")

    # Left vent grille
    _add_vent_grille(bm_face, bm_cav, -0.158, -0.020, z_face, 0.062, 0.032, style="horizontal", count=6)

    if with_hmi:
        # Recessed LCD bezel + HMI_SCREEN_MAIN on upper left
        C.add_box_to_bm(bm_metal, 0.076, 0.032, 0.0024, -0.154, 0.023, z_face + 0.0012)
        C.add_quad_label("HMI_SCREEN_MAIN", 0.068, 0.025, -0.154, 0.023, z_face + 0.0026, mat_fifth, parent=root, facing="+Z")
        # 2 wide upper NIC slots + 12x SFP+ & 4x RJ45 on lower deck
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 1, -0.020, 0.023, z_face, 0.118, 0.028)
        _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 2, 0.118, 0.023, z_face, 0.118, 0.028)
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.104, y_center=-0.020, z_face=z_face,
            count=4, pitch=0.0152, port_w=0.0132, port_h=0.0115,
            media="rj45", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085,
            insert_style="rj45",
        )
        _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.026, y_center=-0.020, z_face=z_face,
            count=12, pitch=0.0155, port_w=0.0138, port_h=0.0095,
            media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080,
            insert_style="sfp",
        )
    else:
        C.add_quad_label("BADGE_PLATE_BRAND", 0.070, 0.020, -0.156, 0.024, z_face + 0.0018, mat_fifth, parent=root, facing="+Z")
        # 4x NIC expansion slots across upper deck
        for i, sx in enumerate((-0.072, 0.006, 0.084, 0.162), start=1):
            _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, i, sx, 0.023, z_face, 0.070, 0.026)
        # Lower deck: 8x RJ45 + 8x SFP+
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=-0.106, y_center=-0.020, z_face=z_face,
            count=8, pitch=0.0150, port_w=0.0130, port_h=0.0115,
            media="rj45", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085,
            insert_style="rj45",
        )
        _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=0.028, y_center=-0.020, z_face=z_face,
            count=8, pitch=0.0152, port_w=0.0136, port_h=0.0095,
            media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080,
            insert_style="sfp",
        )

    for lname, ch, lx in (("STATUS_LED_SYS", "sys", -0.118), ("STATUS_LED_ALM", "alarm", -0.110)):
        C.add_led(
            lname, lx, 0.014, z_face + 0.0016,
            0.0034, 0.0024, 0.0012, mat_led_s, root,
            extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"},
        )

    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=3)

    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0008, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_TRIM", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, "generic", family, "firewall", 2, "generic_standard", depth_m)
    return _finalize_asset(asset_key, "security", extras, (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_generic_1u_security(do_thumbs: bool = True) -> dict:
    """Build `rack__1u__7` (Generic 1U Firewall / Security Appliance)."""
    asset_key = "rack__1u__7"
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    depth_m = 0.40
    bezel_d = 0.0070
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m
    face_rgb = (0.16, 0.19, 0.23)
    accent_rgb = (0.76, 0.36, 0.06)  # security amber-orange

    mat_face = make_brushed_pbr("MAT_FW1U_FACE", face_rgb, metallic=0.58, roughness=0.40, seed=31, size=128)
    mat_metal = C.make_solid_pbr("MAT_FW1U_METAL", (0.36, 0.40, 0.45, 1.0), metallic=0.72, roughness=0.36)
    mat_accent = C.make_solid_pbr("MAT_FW1U_ACCENT", (*accent_rgb, 1.0), metallic=0.24, roughness=0.36)
    mat_cav = C.make_solid_pbr("MAT_FW1U_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_badge = make_badge_material("MAT_FW1U_BADGE", "FIREWALL 1U", "SECURITY GATEWAY", (0.10, 0.13, 0.17), accent_rgb)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    C.add_box_to_bm(bm_accent, 0.396, 0.0030, 0.0018, 0.0, h * 0.5 - 0.0028, z_face + 0.0009)

    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal, h, z_face, protrude=0.012, x_pos=0.209, style="rounded")
    _add_vent_grille(bm_face, bm_cav, -0.162, -0.005, z_face, 0.048, 0.018, style="horizontal", count=4)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.056, 0.013, -0.158, 0.010, z_face + 0.0016, mat_badge, parent=root, facing="+Z")

    for lname, ch, lx in (("STATUS_LED_SYS", "sys", -0.120), ("STATUS_LED_ALM", "alarm", -0.112)):
        C.add_led(lname, lx, 0.007, z_face + 0.0014, 0.0030, 0.0022, 0.0012, mat_led_s, root,
                  extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"})

    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.092, y_center=-0.002, z_face=z_face,
        count=6, pitch=0.0155, port_w=0.0134, port_h=0.0115,
        media="rj45", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085, insert_style="rj45",
    )
    _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=0.012, y_center=-0.002, z_face=z_face,
        count=4, pitch=0.0158, port_w=0.0138, port_h=0.0095,
        media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080, insert_style="sfp",
    )
    _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 1, 0.136, 0.0, z_face, 0.092, 0.024)
    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=2)

    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0007, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_TRIM", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, "generic", "Generic 1U Firewall", "firewall", 1, "generic_standard", depth_m)
    return _finalize_asset(asset_key, "security", extras, (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_adc_1u(do_thumbs: bool = True) -> dict:
    """Build `rack__1u_adc` (1U ADC / Load Balancer w/ front LCD HMI + 8x SFP+ + 2x QSFP28 + NIC bay)."""
    asset_key = "rack__1u_adc"
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    depth_m = 0.48
    bezel_d = 0.0075
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m
    face_rgb = (0.24, 0.28, 0.33)
    accent_rgb = (0.06, 0.56, 0.62)  # ADC cyan-teal

    mat_face = make_brushed_pbr("MAT_ADC_FACE", face_rgb, metallic=0.64, roughness=0.36, seed=41, size=128)
    mat_metal = C.make_solid_pbr("MAT_ADC_METAL", (0.42, 0.46, 0.50, 1.0), metallic=0.74, roughness=0.34)
    mat_accent = C.make_solid_pbr("MAT_ADC_ACCENT", (*accent_rgb, 1.0), metallic=0.28, roughness=0.34)
    mat_cav = C.make_solid_pbr("MAT_ADC_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_hmi = make_hmi_material("MAT_ADC_HMI", "ADC LOAD BAL", accent_rgb)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    C.add_box_to_bm(bm_accent, 0.396, 0.0032, 0.0020, 0.0, -h * 0.5 + 0.0028, z_face + 0.0010)

    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal, h, z_face, protrude=0.013, x_pos=0.209, style="chamfered")

    # Left compact LCD display + 4-way keypad buttons
    C.add_box_to_bm(bm_metal, 0.066, 0.026, 0.0024, -0.160, 0.001, z_face + 0.0012)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.058, 0.020, -0.160, 0.001, z_face + 0.0026, mat_hmi, parent=root, facing="+Z")
    for ky in (-0.005, 0.006):
        C.add_box_to_bm(bm_accent, 0.0045, 0.0045, 0.0022, -0.120, ky, z_face + 0.0011)

    for lname, ch, lx in (("STATUS_LED_SYS", "sys", -0.110), ("STATUS_LED_ALM", "alarm", -0.103)):
        C.add_led(lname, lx, 0.009, z_face + 0.0014, 0.0028, 0.0020, 0.0012, mat_led_s, root,
                  extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"})

    # 2x RJ45 MGMT/HA + 8x 10G SFP+ + 2x 100G QSFP28 + 1x NIC slot
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.092, y_center=-0.002, z_face=z_face,
        count=2, pitch=0.0152, port_w=0.0132, port_h=0.0112,
        media="mgmt_rj45", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0085, insert_style="rj45",
    )
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.052, y_center=-0.002, z_face=z_face,
        count=8, pitch=0.0152, port_w=0.0136, port_h=0.0095,
        media="sfp_plus", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0080, insert_style="sfp",
    )
    _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=0.076, y_center=-0.002, z_face=z_face,
        count=2, pitch=0.0220, port_w=0.0190, port_h=0.0102,
        media="qsfp28", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0082, insert_style="qsfp",
    )
    _add_nic_slot_bay(bm_metal, bm_cav, bm_accent, root, 1, 0.156, 0.0, z_face, 0.072, 0.024)
    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=3)

    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0007, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_TRIM", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, "generic", "Generic 1U ADC / Load Balancer", "adc", 1, "generic_standard", depth_m)
    return _finalize_asset(asset_key, "security", extras, (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_tap_npb_1u(do_thumbs: bool = True) -> dict:
    """Build `rack__1u_tap_npb` (1U TAP/NPB optical packet broker: 16x SFP28 + 4x QSFP28 + 4x LC TAP)."""
    asset_key = "rack__1u_tap_npb"
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    depth_m = 0.44
    bezel_d = 0.0070
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m
    face_rgb = (0.12, 0.15, 0.19)
    accent_rgb = (0.82, 0.56, 0.06)  # optical TAP amber-gold

    mat_face = make_brushed_pbr("MAT_TAP_FACE", face_rgb, metallic=0.60, roughness=0.40, seed=51, size=128)
    mat_metal = C.make_solid_pbr("MAT_TAP_METAL", (0.38, 0.42, 0.46, 1.0), metallic=0.74, roughness=0.35)
    mat_accent = C.make_solid_pbr("MAT_TAP_ACCENT", (*accent_rgb, 1.0), metallic=0.22, roughness=0.36)
    mat_cav = C.make_solid_pbr("MAT_TAP_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_badge = make_badge_material("MAT_TAP_BADGE", "TAP / NPB 1U", "OPTICAL BROKER", (0.09, 0.12, 0.16), accent_rgb)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    C.add_box_to_bm(bm_accent, 0.006, h - 0.004, 0.0022, -0.197, 0.0, z_face + 0.0011)
    C.add_box_to_bm(bm_accent, 0.064, 0.0026, 0.0018, 0.156, h * 0.5 - 0.0032, z_face + 0.0009)

    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal, h, z_face, protrude=0.012, x_pos=0.209, style="slim_tab")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.058, 0.014, -0.162, 0.009, z_face + 0.0016, mat_badge, parent=root, facing="+Z")

    for lname, ch, lx in (("STATUS_LED_SYS", "sys", -0.175), ("STATUS_LED_ALM", "alarm", -0.165)):
        C.add_led(lname, lx, -0.009, z_face + 0.0014, 0.0030, 0.0022, 0.0012, mat_led_s, root,
                  extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"})

    # 16x SFP28 (2 rows x 8) + 4x QSFP28 + 4x LC duplex optical TAP ports
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.118, y_center=0.0075, z_face=z_face,
        count=8, pitch=0.0150, port_w=0.0134, port_h=0.0088,
        media="sfp28", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0066, insert_style="sfp",
    )
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.118, y_center=-0.0075, z_face=z_face,
        count=8, pitch=0.0150, port_w=0.0134, port_h=0.0088,
        media="sfp28", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=-0.0066, insert_style="sfp",
    )
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=0.016, y_center=0.0, z_face=z_face,
        count=4, pitch=0.0220, port_w=0.0190, port_h=0.0102,
        media="qsfp28", start_index=p_next, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0082, insert_style="qsfp",
    )
    _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=0.116, y_center=-0.001, z_face=z_face,
        count=4, pitch=0.0165, port_w=0.0140, port_h=0.0102,
        media="lc_duplex", start_index=p_next, add_leds=False, insert_style="lc_duplex",
    )
    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=3)

    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0007, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_TRIM", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, "generic", "1U TAP / NPB", "tap_npb", 1, "generic_standard", depth_m)
    return _finalize_asset(asset_key, "security", extras, (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_console_server_1u(do_thumbs: bool = True) -> dict:
    """Build `rack__1u_console_server` (1U OOB Console Server w/ 32x RJ45 serial ports + 2x MGMT)."""
    asset_key = "rack__1u_console_server"
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    depth_m = 0.34
    bezel_d = 0.0068
    z_face = RAIL_Z + bezel_d
    z_rear = RAIL_Z - depth_m
    face_rgb = (0.28, 0.32, 0.36)
    accent_rgb = (0.10, 0.56, 0.28)  # OOB management green

    mat_face = make_brushed_pbr("MAT_OOB_FACE", face_rgb, metallic=0.60, roughness=0.40, seed=61, size=128)
    mat_metal = C.make_solid_pbr("MAT_OOB_METAL", (0.44, 0.48, 0.52, 1.0), metallic=0.74, roughness=0.36)
    mat_accent = C.make_solid_pbr("MAT_OOB_ACCENT", (*accent_rgb, 1.0), metallic=0.22, roughness=0.38)
    mat_cav = C.make_solid_pbr("MAT_OOB_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_badge = make_badge_material("MAT_OOB_BADGE", "OOB CONSOLE", "32X RJ45 SERIAL", (0.11, 0.14, 0.18), accent_rgb)
    mat_led_p = C.make_solid_pbr("MAT_LED_PORT_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.26)
    mat_led_s = C.make_solid_pbr("MAT_LED_STATUS_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.26)

    bm_face, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    C.add_box_to_bm(bm_metal, BODY_W, h, depth_m, 0.0, 0.0, RAIL_Z - depth_m * 0.5)
    C.add_box_to_bm(bm_face, BODY_W - 0.002, h - 0.0006, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)
    C.add_box_to_bm(bm_accent, 0.396, 0.0028, 0.0018, 0.0, h * 0.5 - 0.0024, z_face + 0.0009)

    _add_mounting_ears(bm_metal, bm_cav, h)
    _add_pull_handles(bm_metal, h, z_face, protrude=0.011, x_pos=0.209, style="slim_tab")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.064, 0.014, -0.164, 0.008, z_face + 0.0016, mat_badge, parent=root, facing="+Z")

    for lname, ch, lx in (("STATUS_LED_SYS", "sys", -0.184), ("STATUS_LED_ALM", "alarm", -0.174)):
        C.add_led(lname, lx, -0.009, z_face + 0.0014, 0.0030, 0.0022, 0.0012, mat_led_s, root,
                  extras={"component_type": "status_led", "led_channel": ch, "connection_face": "front"})

    # 2x GE MGMT RJ45 on left + 32x RJ45 serial console ports (2 rows x 4 banks of 4 ports = 32)
    p_next = _add_grouped_port_bank(
        bm_metal, bm_cav, bm_accent, root,
        x_start=-0.154, y_center=-0.008, z_face=z_face,
        count=2, pitch=0.0142, port_w=0.0124, port_h=0.0102,
        media="mgmt_rj45", start_index=1, add_leds=True, led_mat=mat_led_p, led_y_offset=0.0072, insert_style="rj45",
    )
    bank_xs = (-0.114, -0.036, 0.042, 0.120)
    for row_y, led_dy in ((0.0078, 0.0070), (-0.0082, -0.0070)):
        for bx in bank_xs:
            p_next = _add_grouped_port_bank(
                bm_metal, bm_cav, bm_accent, root,
                x_start=bx, y_center=row_y, z_face=z_face,
                count=4, pitch=0.0142, port_w=0.0124, port_h=0.0102,
                media="console_rj45", start_index=p_next, add_leds=False, insert_style="rj45",
            )
    _add_rear_dual_psu_and_fans(bm_metal, bm_cav, bm_accent, root, mat_led_s, h, z_rear, fan_count=2)

    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0007, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CHASSIS_PORTS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_TRIM", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_appliance_extras(asset_key, "generic", "1U OOB Console Server", "console_server", 1, "generic_standard", depth_m)
    return _finalize_asset(asset_key, "security", extras, (*face_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


# ============================================================================
# GROUP 3: 9 Short-Depth Rack Patch Panels & Sliding Rack ODFs (front_rail)
# ============================================================================

def build_rj45_patch_panel(
    asset_key: str,
    family: str,
    header: str,
    height_u: int,
    port_count: int,
    shielded: bool,
    depth_m: float,
    accent_rgb: tuple[float, float, float],
    seed: int,
    do_thumbs: bool = True,
) -> dict:
    """Build 1U/2U Cat6/Cat6A 24/48-port RJ45 patch panel (short-depth <= 0.15m, <=2500 tris)."""
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(height_u)
    plate_t = 0.0032
    z_front = RAIL_Z + plate_t
    body_depth = depth_m - plate_t - 0.004  # keeps total bbox depth <= depth_m (<= 0.15m)
    z_rear = RAIL_Z - body_depth

    panel_rgb = (0.48, 0.52, 0.56) if shielded else (0.14, 0.17, 0.21)
    mat_panel = make_brushed_pbr(f"MAT_{asset_key}_PANEL", panel_rgb, metallic=0.76 if shielded else 0.55, roughness=0.36 if shielded else 0.44, seed=seed, size=128)
    mat_metal = C.make_solid_pbr(f"MAT_{asset_key}_METAL", (0.52, 0.56, 0.60, 1.0) if shielded else (0.30, 0.34, 0.38, 1.0), metallic=0.78, roughness=0.34)
    mat_accent = C.make_solid_pbr(f"MAT_{asset_key}_ACCENT", (*accent_rgb, 1.0), metallic=0.22, roughness=0.38)
    mat_cav = C.make_solid_pbr(f"MAT_{asset_key}_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    rows = 2 if port_count == 48 else 1
    mat_label = make_patch_label_material(f"MAT_{asset_key}_LABEL", header, port_count, rows, (0.12, 0.15, 0.19), accent_rgb)

    bm_panel, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Main 19" front plate (outer width 0.4826m, inner mounting face strictly Z=+0.420m)
    C.add_box_to_bm(bm_panel, EAR_W_TOTAL, h, plate_t, 0.0, 0.0, RAIL_Z + plate_t * 0.5)
    # Top & bottom sheet-metal stiffening return flanges extending into -Z
    for sy in (-1, 1):
        C.add_box_to_bm(bm_panel, BODY_W, 0.0024, 0.026, 0.0, sy * (h * 0.5 - 0.0012), RAIL_Z - 0.013)

    # Rear PCB / 110 IDC punch-down block modules behind port banks
    C.add_box_to_bm(bm_cav, 0.402, h - 0.010, 0.024, 0.0, 0.0, RAIL_Z - 0.014)
    if shielded:
        # Shielded Cat6A metallic EMI rear enclosure + grounding lug
        C.add_box_to_bm(bm_metal, 0.406, h - 0.006, 0.032, 0.0, 0.0, RAIL_Z - 0.022)
        C.add_box_to_bm(bm_accent, 0.012, 0.010, 0.008, 0.210, 0.0, RAIL_Z - 0.032)

    # Rear steel cable-management lacing bar (extends back to z_rear, keeping total depth <= 0.15m!)
    for s in (-1, 1):
        C.add_box_to_bm(bm_metal, 0.004, h - 0.012, body_depth, s * 0.214, 0.0, RAIL_Z - body_depth * 0.5)
    bar_ys = (0.0,) if height_u == 1 else (-h * 0.24, h * 0.24)
    for by in bar_ys:
        C.add_box_to_bm(bm_metal, 0.432, 0.006, 0.005, 0.0, by, z_rear + 0.0025)

    # Category color accent bar + mounting screws
    C.add_box_to_bm(bm_accent, 0.422, 0.0024, 0.0016, 0.0, -h * 0.5 + 0.0028, z_front + 0.0008)
    screw_ys = (-h * 0.28, h * 0.28) if height_u == 1 else (-h * 0.36, 0.0, h * 0.36)
    for s in (-1, 1):
        for sy in screw_ys:
            C.add_box_to_bm(bm_metal, 0.0060, 0.0060, 0.0016, s * HOLE_X, sy, z_front + 0.0008)
            _add_quad_to_bm(bm_cav, 0.0032, 0.0012, s * HOLE_X, sy, z_front + 0.0017, facing="+Z")

    # Silkscreen numbering strip(s)
    row_ys = (0.0,) if rows == 1 else (h * 0.22, -h * 0.22)
    for r_i, ry in enumerate(row_ys):
        lbl_name = "BADGE_PLATE_BRAND" if r_i == 0 else f"BADGE_PLATE_ROW{r_i + 1}"
        C.add_quad_label(lbl_name, 0.408, 0.0095, 0.0, ry + 0.0125, z_front + 0.0008, mat_label, parent=root, facing="+Z")

    # 4 banks of 6 RJ45 ports per row (24p for 1U, 48p for 2U) — placed on bm_metal (unbeveled) to keep tris <= 2,500
    bank_xs = (-0.188, -0.088, 0.012, 0.112)
    p_next = 1
    for ry in row_ys:
        for bx in bank_xs:
            p_next = _add_grouped_port_bank(
                bm_metal, bm_cav, bm_accent, root,
                x_start=bx, y_center=ry - 0.003, z_face=z_front,
                count=6, pitch=0.0152, port_w=0.0132, port_h=0.0115,
                media="rj45", start_index=p_next, add_leds=False, lip_d=0.0032, insert_style="rj45",
            )

    C._finalize_bm_obj("GEO_PANEL_PLATE", bm_panel, mat_panel, root, bevel_w=0.0006, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CAGES_SUPPORT", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ACCENT_INSERTS", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_passive_extras(asset_key, family, "patch_panel", height_u, depth_m)
    return _finalize_asset(asset_key, "accessories", extras, (*panel_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_lc_fiber_patch_panel(
    asset_key: str,
    family: str,
    header: str,
    port_count: int,
    depth_m: float,
    accent_rgb: tuple[float, float, float],
    seed: int,
    do_thumbs: bool = True,
) -> dict:
    """Build 1U 24-port or 48-port LC duplex fiber patch panel (short-depth <= 0.15m, <=2500 tris)."""
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    plate_t = 0.0032
    z_front = RAIL_Z + plate_t
    front_ring_protrude = 0.014
    body_depth = depth_m - plate_t - front_ring_protrude  # total depth strictly <= 0.15m
    z_rear = RAIL_Z - body_depth

    panel_rgb = (0.14, 0.17, 0.21)
    mat_panel = make_brushed_pbr(f"MAT_{asset_key}_PANEL", panel_rgb, metallic=0.56, roughness=0.42, seed=seed, size=128)
    mat_metal = C.make_solid_pbr(f"MAT_{asset_key}_METAL", (0.34, 0.38, 0.43, 1.0), metallic=0.74, roughness=0.36)
    mat_accent = C.make_solid_pbr(f"MAT_{asset_key}_ACCENT", (*accent_rgb, 1.0), metallic=0.14, roughness=0.38)
    mat_cav = C.make_solid_pbr(f"MAT_{asset_key}_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    rows = 2 if port_count == 48 else 1
    mat_label = make_patch_label_material(f"MAT_{asset_key}_LABEL", header, port_count, rows, (0.10, 0.13, 0.17), accent_rgb)

    bm_panel, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Compact enclosed optical tray housing (strictly short-depth)
    C.add_box_to_bm(bm_panel, BODY_W, h, body_depth, 0.0, 0.0, RAIL_Z - body_depth * 0.5)
    C.add_box_to_bm(bm_panel, EAR_W_TOTAL, h, plate_t, 0.0, 0.0, RAIL_Z + plate_t * 0.5)

    # Front protective fiber trough lip + 2 routing rings protruding +14mm
    C.add_box_to_bm(bm_metal, 0.424, 0.0024, front_ring_protrude, 0.0, -h * 0.5 + 0.0012, z_front + front_ring_protrude * 0.5)
    for rx in (-0.198, 0.198):
        C.add_box_to_bm(bm_metal, 0.004, 0.018, front_ring_protrude, rx, -0.004, z_front + front_ring_protrude * 0.5)
        C.add_box_to_bm(bm_metal, 0.014, 0.003, 0.003, rx, 0.004, z_front + front_ring_protrude - 0.0015)

    # Rear rubber cable entry glands
    for gx in (-0.160, 0.160):
        C.add_box_to_bm(bm_cav, 0.024, 0.018, 0.006, gx, 0.0, z_rear - 0.002)

    # Mounting ear screws
    for s in (-1, 1):
        for sy in (-h * 0.28, h * 0.28):
            C.add_box_to_bm(bm_metal, 0.0060, 0.0060, 0.0016, s * HOLE_X, sy, z_front + 0.0008)
            _add_quad_to_bm(bm_cav, 0.0032, 0.0012, s * HOLE_X, sy, z_front + 0.0017, facing="+Z")

    C.add_quad_label("BADGE_PLATE_BRAND", 0.390, 0.0072, 0.0, h * 0.5 - 0.0046, z_front + 0.0008, mat_label, parent=root, facing="+Z")

    # LC duplex adapter plates
    p_next = 1
    if port_count == 24:
        bank_xs = (-0.180, -0.084, 0.012, 0.108)
        for bx in bank_xs:
            p_next = _add_grouped_port_bank(
                bm_metal, bm_cav, bm_accent, root,
                x_start=bx, y_center=-0.002, z_face=z_front,
                count=6, pitch=0.0145, port_w=0.0122, port_h=0.0096,
                media="lc_duplex", start_index=p_next, add_leds=False, lip_d=0.0030, insert_style="lc_duplex",
            )
    else:
        # 48x LC duplex high-density: 2 rows x 4 banks of 6
        bank_xs = (-0.180, -0.084, 0.012, 0.108)
        for ry in (0.0055, -0.0085):
            for bx in bank_xs:
                p_next = _add_grouped_port_bank(
                    bm_metal, bm_cav, bm_accent, root,
                    x_start=bx, y_center=ry, z_face=z_front,
                    count=6, pitch=0.0145, port_w=0.0122, port_h=0.0086,
                    media="lc_duplex", start_index=p_next, add_leds=False, lip_d=0.0028, insert_style="lc_duplex",
                )

    C._finalize_bm_obj("GEO_HOUSING", bm_panel, mat_panel, root, bevel_w=0.0006, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ADAPTER_FRAMES", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_LC_COUPLERS", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_passive_extras(asset_key, family, "fiber_patch_panel", 1, depth_m)
    return _finalize_asset(asset_key, "accessories", extras, (*panel_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_mpo_mtp_panel(do_thumbs: bool = True) -> dict:
    """Build `rack__mpo_mtp` (1U MPO/MTP modular 4-cassette panel, short-depth <= 0.15m, CASSETTE_01..04_ANCHOR)."""
    asset_key = "rack__mpo_mtp"
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(1)
    depth_m = 0.146
    plate_t = 0.0032
    front_lip = 0.012
    body_depth = depth_m - plate_t - front_lip
    z_front = RAIL_Z + plate_t
    z_rear = RAIL_Z - body_depth

    panel_rgb = (0.15, 0.18, 0.22)
    accent_rgb = (0.64, 0.16, 0.56)  # OM4 violet-magenta MPO accent
    mat_panel = make_brushed_pbr("MAT_MPO_PANEL", panel_rgb, metallic=0.58, roughness=0.40, seed=81, size=128)
    mat_metal = C.make_solid_pbr("MAT_MPO_METAL", (0.40, 0.44, 0.48, 1.0), metallic=0.74, roughness=0.35)
    mat_accent = C.make_solid_pbr("MAT_MPO_ACCENT", (*accent_rgb, 1.0), metallic=0.16, roughness=0.38)
    mat_cav = C.make_solid_pbr("MAT_MPO_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    mat_label = make_patch_label_material("MAT_MPO_LABEL", "MPO/MTP 4X", 12, 1, (0.10, 0.13, 0.17), accent_rgb)

    bm_panel, bm_metal, bm_accent, bm_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    C.add_box_to_bm(bm_panel, BODY_W, h, body_depth, 0.0, 0.0, RAIL_Z - body_depth * 0.5)
    C.add_box_to_bm(bm_panel, EAR_W_TOTAL, h, plate_t, 0.0, 0.0, RAIL_Z + plate_t * 0.5)
    C.add_box_to_bm(bm_metal, 0.422, 0.0024, front_lip, 0.0, -h * 0.5 + 0.0012, z_front + front_lip * 0.5)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.390, 0.0072, 0.0, h * 0.5 - 0.0046, z_front + 0.0008, mat_label, parent=root, facing="+Z")

    for s in (-1, 1):
        for sy in (-h * 0.28, h * 0.28):
            C.add_box_to_bm(bm_metal, 0.0060, 0.0060, 0.0016, s * HOLE_X, sy, z_front + 0.0008)
            _add_quad_to_bm(bm_cav, 0.0032, 0.0012, s * HOLE_X, sy, z_front + 0.0017, facing="+Z")

    # 4 Modular Cassette Bays (CASSETTE_01..04_ANCHOR) + 3x MPO12 ports per cassette (12 total)
    cassette_xs = (-0.144, -0.048, 0.048, 0.144)
    p_next = 1
    for ci, cx in enumerate(cassette_xs, start=1):
        cw, ch = 0.090, 0.025
        C.add_box_to_bm(bm_metal, cw, ch, 0.0024, cx, -0.002, z_front + 0.0012)
        # Cassette pull tab on right edge
        C.add_box_to_bm(bm_accent, 0.005, 0.016, 0.0055, cx + cw * 0.5 - 0.004, -0.002, z_front + 0.0038)
        C.add_anchor(
            f"CASSETTE_{ci:02d}_ANCHOR",
            cx, -0.002, z_front + 0.0024,
            root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": f"CASSETTE_{ci:02d}",
                "slot_number": ci,
                "slot_kind": "cassette",
                "orientation": "horizontal",
                "connection_face": "front",
                "slot_dims_m": [0.090, 0.025, 0.110],
                "accepted_fru_types": ["std_mpo_cassette"],
                "default_fru_key": "fru_std_mpo_cassette",
            },
            facing="+Z",
        )
        p_next = _add_grouped_port_bank(
            bm_metal, bm_cav, bm_accent, root,
            x_start=cx - 0.024, y_center=-0.002, z_face=z_front + 0.0024,
            count=3, pitch=0.021, port_w=0.0165, port_h=0.0098,
            media="mpo12", start_index=p_next, add_leds=False, lip_d=0.0028, insert_style="mpo",
        )

    # Rear trunk support bar & entry grommets
    for gx in (-0.144, -0.048, 0.048, 0.144):
        C.add_box_to_bm(bm_cav, 0.022, 0.014, 0.004, gx, 0.0, z_rear - 0.0015)

    C._finalize_bm_obj("GEO_HOUSING", bm_panel, mat_panel, root, bevel_w=0.0006, bevel_segs=1, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_CASSETTE_FRAMES", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_MPO_ADAPTERS", bm_accent, mat_accent, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_CAVITIES", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_passive_extras(asset_key, "1U MPO/MTP Modular Cassette Panel", "fiber_patch_panel", 1, depth_m)
    return _finalize_asset(asset_key, "accessories", extras, (*panel_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


def build_sliding_rack_odf(
    asset_key: str,
    family: str,
    height_u: int,
    port_count: int,
    depth_m: float,
    max_pull_m: float,
    seed: int,
    do_thumbs: bool = True,
) -> dict:
    """Build 1U/2U sliding rack ODF tray (depth <= 0.30m, DRAWER_TRAY w/ maxPullM, LC duplex OS2 blue)."""
    C.clear_scene()
    _reset_cache()
    root = C.create_root()

    h = u_height(height_u)
    ear_t = 0.0032
    handle_protrude = 0.015
    body_depth = depth_m - ear_t - handle_protrude  # total depth <= 0.285m (strictly <= 0.30m)
    z_front = RAIL_Z + ear_t
    z_rear = RAIL_Z - body_depth

    chassis_rgb = (0.46, 0.50, 0.54)  # telecom industrial light metallic grey
    accent_rgb = (0.08, 0.36, 0.78)   # OS2 single-mode blue couplers
    mat_chassis = make_brushed_pbr(f"MAT_{asset_key}_CHASSIS", chassis_rgb, metallic=0.60, roughness=0.40, seed=seed, size=128)
    mat_metal = C.make_solid_pbr(f"MAT_{asset_key}_METAL", (0.28, 0.32, 0.37, 1.0), metallic=0.72, roughness=0.38)
    mat_accent = C.make_solid_pbr(f"MAT_{asset_key}_ACCENT", (*accent_rgb, 1.0), metallic=0.14, roughness=0.36)
    mat_cav = C.make_solid_pbr(f"MAT_{asset_key}_CAVITY", (0.024, 0.032, 0.044, 1.0), metallic=0.08, roughness=0.76)
    rows = 2 if height_u == 2 else 1
    mat_label = make_patch_label_material(f"MAT_{asset_key}_LABEL", f"ODF {height_u}U", port_count, rows, (0.14, 0.18, 0.23), accent_rgb)

    bm_shell, bm_metal, bm_cav = bmesh.new(), bmesh.new(), bmesh.new()

    # Outer stationary rack enclosure (top, bottom, left, right walls + rear wall)
    wall_t = 0.0028
    C.add_box_to_bm(bm_shell, BODY_W, wall_t, body_depth, 0.0, h * 0.5 - wall_t * 0.5, RAIL_Z - body_depth * 0.5)
    C.add_box_to_bm(bm_shell, BODY_W, wall_t, body_depth, 0.0, -h * 0.5 + wall_t * 0.5, RAIL_Z - body_depth * 0.5)
    for s in (-1, 1):
        C.add_box_to_bm(bm_shell, wall_t, h, body_depth, s * (BODY_W * 0.5 - wall_t * 0.5), 0.0, RAIL_Z - body_depth * 0.5)
        # Telescopic ball-bearing drawer slide rails on inner walls
        C.add_box_to_bm(bm_metal, 0.008, 0.014, body_depth - 0.014, s * (BODY_W * 0.5 - 0.007), 0.0, RAIL_Z - body_depth * 0.5)
    C.add_box_to_bm(bm_shell, BODY_W, h, wall_t, 0.0, 0.0, z_rear + wall_t * 0.5)

    # Rear trunk fiber entry glands & strain-relief clamps
    for gx in (-0.165, -0.115, 0.115, 0.165):
        C.add_box_to_bm(bm_cav, 0.022, 0.018, 0.010, gx, 0.0, z_rear - 0.003)

    # 19" stationary mounting ears
    _add_mounting_ears(bm_metal, bm_cav, h, ear_t=ear_t)

    C._finalize_bm_obj("GEO_ODF_ENCLOSURE", bm_shell, mat_chassis, root, bevel_w=0.0006, bevel_segs=1, weighted_normal=False, uv_scale=2.5)
    C._finalize_bm_obj("GEO_ODF_RAILS_EARS", bm_metal, mat_metal, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_ODF_REAR_GLANDS", bm_cav, mat_cav, root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    # Movable sliding tray sub-assembly: DRAWER_TRAY (Empty w/ maxPullM)
    drawer = bpy.data.objects.new("DRAWER_TRAY", None)
    drawer.empty_display_type = "ARROWS"
    drawer.empty_display_size = 0.020
    drawer.parent = root
    drawer["maxPullM"] = max_pull_m
    bpy.context.scene.collection.objects.link(drawer)

    bm_d_body, bm_d_metal, bm_d_accent, bm_d_cav = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    tray_w = BODY_W - 0.022
    tray_h = h - 0.008
    tray_d = body_depth - 0.016
    # Sliding tray front face + tray floor + internal splice spool guides
    C.add_box_to_bm(bm_d_body, tray_w, tray_h, 0.0036, 0.0, 0.0, z_front + 0.0018)
    C.add_box_to_bm(bm_d_body, tray_w - 0.004, 0.0024, tray_d, 0.0, -tray_h * 0.5 + 0.0014, RAIL_Z - tray_d * 0.5)
    # Internal bend-radius fiber management spools (visible when drawer is pulled out!)
    for sx in (-0.110, 0.110):
        C.add_box_to_bm(bm_d_accent, 0.056, min(0.018, tray_h * 0.55), 0.056, sx, -tray_h * 0.5 + 0.011, RAIL_Z - tray_d * 0.52)
    # Center splice cassette holder
    C.add_box_to_bm(bm_d_metal, 0.095, min(0.014, tray_h * 0.45), 0.130, 0.0, -tray_h * 0.5 + 0.009, RAIL_Z - tray_d * 0.54)

    # Front sliding tray pull handles & knurled quick-release push-latches
    _add_pull_handles(bm_d_metal, tray_h, z_front + 0.0036, protrude=handle_protrude - 0.0036, x_pos=0.194, style="rounded")
    for s in (-1, 1):
        C.add_box_to_bm(bm_d_accent, 0.007, 0.007, 0.006, s * 0.178, 0.0, z_front + 0.006)

    # Silkscreen label strip(s) on drawer front
    z_dface = z_front + 0.0036
    row_ys = (0.0,) if rows == 1 else (tray_h * 0.22, -tray_h * 0.22)
    for r_i, ry in enumerate(row_ys):
        lbl_name = "BADGE_PLATE_BRAND" if r_i == 0 else f"BADGE_PLATE_ROW{r_i + 1}"
        C.add_quad_label(lbl_name, 0.340, 0.0075, 0.0, ry + 0.0105, z_dface + 0.0007, mat_label, parent=drawer, facing="+Z")

    # LC duplex OS2 blue adapter banks inside DRAWER_TRAY
    bank_xs = (-0.160, -0.072, 0.016, 0.104)
    p_next = 1
    for ry in row_ys:
        for bx in bank_xs:
            p_next = _add_grouped_port_bank(
                bm_d_metal, bm_d_cav, bm_d_accent, drawer,
                x_start=bx, y_center=ry - 0.0025, z_face=z_dface,
                count=6, pitch=0.0132, port_w=0.0112, port_h=0.0092,
                media="lc_duplex", start_index=p_next, add_leds=False, lip_d=0.0028, insert_style="lc_duplex",
            )

    C._finalize_bm_obj("GEO_DRAWER_TRAY_BODY", bm_d_body, mat_chassis, drawer, bevel_w=0.0005, bevel_segs=1, weighted_normal=False, uv_scale=2.5)
    C._finalize_bm_obj("GEO_DRAWER_HARDWARE", bm_d_metal, mat_metal, drawer, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)
    C._finalize_bm_obj("GEO_DRAWER_LC_SPOOLS", bm_d_accent, mat_accent, drawer, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_DRAWER_CAVITIES", bm_d_cav, mat_cav, drawer, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)

    extras = _make_passive_extras(asset_key, family, "rack_odf", height_u, depth_m)
    return _finalize_asset(asset_key, "accessories", extras, (*chassis_rgb, 1.0), (*accent_rgb, 1.0), do_thumbs=do_thumbs)


# ============================================================================
# Asset Registry & Main Entry Point (All 21 Assets)
# ============================================================================

def get_builders():
    return {
        # --- Group 1: 6 Independent Vendor Firewalls & Wireless ACs ---
        "h3c_secpath_f1000_1u": lambda th: build_vendor_1u_appliance(
            "h3c_secpath_f1000_1u", "h3c", "SecPath F1000", "firewall",
            "H3C SECPATH", "F1000 FIREWALL",
            face_rgb=(0.56, 0.59, 0.62), body_rgb=(0.24, 0.27, 0.31), accent_rgb=(0.72, 0.06, 0.09),
            badge_bg=(0.14, 0.16, 0.20), badge_fg=(0.90, 0.92, 0.94),
            handle_style="rounded", vent_style="vertical", port_layout="fw_8ge_4sfp",
            depth_m=0.42, seed=101, do_thumbs=th,
        ),
        "huawei_usg6000_1u": lambda th: build_vendor_1u_appliance(
            "huawei_usg6000_1u", "huawei", "HiSecEngine USG6000", "firewall",
            "HUAWEI USG", "USG6000 NGFW",
            face_rgb=(0.14, 0.16, 0.19), body_rgb=(0.46, 0.49, 0.53), accent_rgb=(0.76, 0.08, 0.12),
            badge_bg=(0.10, 0.12, 0.15), badge_fg=(0.90, 0.92, 0.94),
            handle_style="slim_tab", vent_style="horizontal", port_layout="fw_8ge_4sfp",
            depth_m=0.44, seed=102, do_thumbs=th,
        ),
        "dptech_fw1000_1u": lambda th: build_vendor_1u_appliance(
            "dptech_fw1000_1u", "dptech", "DPtech FW1000", "firewall",
            "DPTECH FW", "FW1000 SERIES",
            face_rgb=(0.20, 0.30, 0.44), body_rgb=(0.30, 0.36, 0.44), accent_rgb=(0.08, 0.44, 0.84),
            badge_bg=(0.10, 0.17, 0.28), badge_fg=(0.90, 0.93, 0.96),
            handle_style="chamfered", vent_style="vertical", port_layout="fw_8ge_4sfp",
            depth_m=0.44, seed=103, do_thumbs=th,
        ),
        "h3c_wx3500_ac_1u": lambda th: build_vendor_1u_appliance(
            "h3c_wx3500_ac_1u", "h3c", "WX3500H Wireless AC", "wireless_ac",
            "H3C WX3500H", "WIRELESS AC",
            face_rgb=(0.58, 0.61, 0.64), body_rgb=(0.32, 0.35, 0.39), accent_rgb=(0.70, 0.07, 0.10),
            badge_bg=(0.16, 0.18, 0.22), badge_fg=(0.90, 0.92, 0.94),
            handle_style="rounded", vent_style="horizontal", port_layout="fw_8ge_4sfp",
            depth_m=0.42, seed=104, do_thumbs=th,
        ),
        "huawei_ac6805_1u": lambda th: build_vendor_1u_appliance(
            "huawei_ac6805_1u", "huawei", "AirEngine AC6805", "wireless_ac",
            "HUAWEI AC", "AC6805 10G",
            face_rgb=(0.16, 0.18, 0.22), body_rgb=(0.48, 0.51, 0.55), accent_rgb=(0.76, 0.08, 0.12),
            badge_bg=(0.10, 0.12, 0.16), badge_fg=(0.90, 0.92, 0.94),
            handle_style="slim_tab", vent_style="horizontal", port_layout="ac_12sfp_2qsfp",
            depth_m=0.44, seed=105, do_thumbs=th,
        ),
        "ruijie_ac_1u": lambda th: build_vendor_1u_appliance(
            "ruijie_ac_1u", "ruijie", "RG-WS Wireless AC", "wireless_ac",
            "RUIJIE AC", "RG-WS SERIES",
            face_rgb=(0.24, 0.30, 0.38), body_rgb=(0.36, 0.40, 0.46), accent_rgb=(0.06, 0.56, 0.86),
            badge_bg=(0.11, 0.16, 0.23), badge_fg=(0.90, 0.93, 0.96),
            handle_style="chamfered", vent_style="angled", port_layout="fw_8ge_4sfp",
            depth_m=0.42, seed=106, do_thumbs=th,
        ),
        # --- Group 2: 6 Generic Security / Ops Appliances ---
        "generic_firewall_2u": lambda th: build_generic_2u_firewall(
            "generic_firewall_2u", "Generic 2U Firewall", "FIREWALL 2U",
            with_hmi=False, depth_m=0.48, accent_rgb=(0.74, 0.24, 0.10), seed=201, do_thumbs=th,
        ),
        "rack__1u__7": lambda th: build_generic_1u_security(do_thumbs=th),
        "rack__2u__5": lambda th: build_generic_2u_firewall(
            "rack__2u__5", "Generic 2U Security Gateway", "SECURITY 2U",
            with_hmi=True, depth_m=0.50, accent_rgb=(0.14, 0.50, 0.78), seed=203, do_thumbs=th,
        ),
        "rack__1u_adc": lambda th: build_adc_1u(do_thumbs=th),
        "rack__1u_tap_npb": lambda th: build_tap_npb_1u(do_thumbs=th),
        "rack__1u_console_server": lambda th: build_console_server_1u(do_thumbs=th),
        # --- Group 3: 9 Short-Depth Rack Patch Panels & Rack ODFs ---
        "generic_patch_panel_1u": lambda th: build_rj45_patch_panel(
            "generic_patch_panel_1u", "Generic 1U 24p Patch Panel", "CAT6 24P",
            height_u=1, port_count=24, shielded=False, depth_m=0.110,
            accent_rgb=(0.16, 0.42, 0.74), seed=301, do_thumbs=th,
        ),
        "rack__cat6_24_rj45": lambda th: build_rj45_patch_panel(
            "rack__cat6_24_rj45", "Cat6 24p RJ45 Patch Panel", "CAT6 24P",
            height_u=1, port_count=24, shielded=False, depth_m=0.125,
            accent_rgb=(0.10, 0.48, 0.82), seed=302, do_thumbs=th,
        ),
        "rack__cat6a_24": lambda th: build_rj45_patch_panel(
            "rack__cat6a_24", "Cat6A 24p Shielded Patch Panel", "CAT6A STP",
            height_u=1, port_count=24, shielded=True, depth_m=0.132,
            accent_rgb=(0.08, 0.54, 0.58), seed=303, do_thumbs=th,
        ),
        "rack__cat6_48": lambda th: build_rj45_patch_panel(
            "rack__cat6_48", "Cat6 48p 2U Patch Panel", "CAT6 48P",
            height_u=2, port_count=48, shielded=False, depth_m=0.135,
            accent_rgb=(0.14, 0.46, 0.80), seed=304, do_thumbs=th,
        ),
        "rack__lc_24": lambda th: build_lc_fiber_patch_panel(
            "rack__lc_24", "1U 24x LC Duplex Fiber Patch Panel", "LC 24P",
            port_count=24, depth_m=0.138, accent_rgb=(0.08, 0.58, 0.68), seed=305, do_thumbs=th,
        ),
        "rack__lc_48": lambda th: build_lc_fiber_patch_panel(
            "rack__lc_48", "1U 48x LC Duplex HD Fiber Patch Panel", "LC 48P HD",
            port_count=48, depth_m=0.144, accent_rgb=(0.10, 0.42, 0.82), seed=306, do_thumbs=th,
        ),
        "rack__mpo_mtp": lambda th: build_mpo_mtp_panel(do_thumbs=th),
        "rack__1u_odf": lambda th: build_sliding_rack_odf(
            "rack__1u_odf", "1U Sliding Rack ODF Tray", height_u=1, port_count=24,
            depth_m=0.260, max_pull_m=0.22, seed=308, do_thumbs=th,
        ),
        "rack__2u_odf": lambda th: build_sliding_rack_odf(
            "rack__2u_odf", "2U Sliding Rack ODF Tray", height_u=2, port_count=48,
            depth_m=0.280, max_pull_m=0.24, seed=309, do_thumbs=th,
        ),
    }


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-thumbs", action="store_true")
    parser.add_argument("--only", type=str, default="")
    args = parser.parse_args(argv)

    builders = get_builders()
    keys = [k.strip() for k in args.only.split(",") if k.strip()] if args.only else list(builders.keys())
    do_thumbs = not args.no_thumbs

    results = []
    for k in keys:
        if k not in builders:
            raise SystemExit(f"Unknown asset key: {k}")
        res = builders[k](do_thumbs)
        results.append(res)
        print(f"BUILT {res['asset_key']:26s} dims={res['dims']} lod0={res['size_kb']} KB", flush=True)

    print(f"Phase 5 Security & Patch Panel build complete: {len(results)} assets.", flush=True)


if __name__ == "__main__":
    main()
