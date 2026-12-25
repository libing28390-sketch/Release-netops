"""Build Phase 3 cables & optics Prefab GLBs (all 34 items in assets/catalog/cables_optics.json).

Aligned with docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §2.2, §4.4, §5.2, §11:
  - Copper (2): Cat6 RJ45, Cat6A RJ45
  - Fiber patch (6): LC-LC (OS2/OM3/OM4), LC-SC (SC Duplex head), MPO12-MPO12, MPO16-MPO16
  - DAC / AOC (12): 10G SFP+, 25G SFP28, 40G QSFP+, 100G QSFP28, 200G QSFP56,
                    400G QSFP-DD, 400G QSFP112, 800G OSFP
  - Breakout (2): 100G QSFP28 -> 4x25G SFP28, 400G QSFP-DD -> 4x100G QSFP28
  - Standalone optics (9): 1G SFP, 10G SFP+, 25G SFP28, 40G QSFP+, 100G QSFP28,
                           200G QSFP56, 400G QSFP-DD, 400G QSFP112, 800G OSFP
                           (embedded PORT_ANCHOR_FRONT_OPTIC_1 for secondary patch cord insertion)
  - Power cords (3): C13-C14, C19-C20, GB 3-prong -> C13

IMPORTANT:
  - NEVER call bpy.ops.wm.read_factory_settings().
  - Uses Cycles CPU for thumbnail & showcase renders (headless EEVEE hangs on dual-GPU Windows).
  - Exports LOD0 GLBs to both assets/build/glb/ and public/assets/3d/ (byte-identical).
  - Outputs 512x512 WebP thumbnails to public/assets/3d/thumbnails/<asset_key>_thumb.webp.
  - Strictly enforces §4.4 budgets: <= 2,500 tris, <= 3 static mats, <= 150 KB, mount_reference="anchor_origin",
    zero Draco/Meshopt/KTX2/KHR_texture_transform.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Callable

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

BLEND_SUBDIR = "cables_optics"
OUT_THUMB_DIR = C.THUMB_DIR
CATALOG_PATH = C.REPO_ROOT / "assets" / "catalog" / "cables_optics.json"

# Standard readable colors (linear RGB) whose sRGB luma stays strictly inside [#1B222C (33.2) .. #DCE2E8 (225.2)]
COL_ZINC_METAL = (0.48, 0.51, 0.55, 1.0)     # Die-cast SFP/QSFP/OSFP shell
COL_NICKEL_SHIELD = (0.56, 0.58, 0.60, 1.0)  # Cat6A shielded metal shell
COL_DARK_BOOT = (0.042, 0.048, 0.056, 1.0)   # Dark matte strain-relief boot / power plug (luma ~60)
COL_DARK_THROAT = (0.032, 0.036, 0.044, 1.0) # Recessed optic receptacle throat (luma ~52)
COL_GOLD = (0.76, 0.52, 0.12, 1.0)           # Gold/brass contacts & prongs
COL_CERAMIC = (0.64, 0.66, 0.68, 1.0)        # Ceramic ferrule / ivory latch trim
COL_CLEAR_PC = (0.42, 0.52, 0.62, 1.0)       # Translucent polycarbonate RJ45 body

# Industry color accents
COL_OS2_YELLOW = (0.74, 0.56, 0.04, 1.0)     # Single-mode OS2 yellow
COL_OM3_AQUA = (0.04, 0.52, 0.58, 1.0)       # Multi-mode OM3 aqua
COL_OM4_MAGENTA = (0.56, 0.07, 0.36, 1.0)    # Multi-mode OM4 magenta (erika violet)
COL_SC_BLUE = (0.05, 0.24, 0.64, 1.0)        # SC UPC blue
COL_MPO16_GREEN = (0.06, 0.44, 0.22, 1.0)    # MPO-16 APC green
COL_CAT6_BLUE = (0.06, 0.28, 0.62, 1.0)      # Cat6 blue boot
COL_CAT6A_SLATE = (0.12, 0.20, 0.32, 1.0)    # Cat6A slate boot
COL_TAB_ORANGE = (0.72, 0.22, 0.04, 1.0)     # High-speed / 100G DAC / 800G accent
COL_TAB_RED = (0.58, 0.06, 0.06, 1.0)        # Red bail / A-feed collar
COL_TAB_TEAL = (0.04, 0.46, 0.40, 1.0)       # QSFP112 / 25G accent
COL_TAB_BEIGE = (0.54, 0.48, 0.38, 1.0)      # 1G / 40G bail


# ---------------------------------------------------------------------------
# BMesh helpers (glTF space: +Y up, +Z front/outward, -Z into cage)
# ---------------------------------------------------------------------------

def _new_bm() -> bmesh.types.BMesh:
    return bmesh.new()


def _bm_box(bm: bmesh.types.BMesh, w: float, h: float, d: float,
            gx: float, gy: float, gz: float) -> None:
    p = C.bl_pos(gx, gy, gz)
    bx, by, bz = C.bl_box_dims(w, h, d)
    mat = Matrix.Translation(p) @ Matrix.Diagonal((bx, by, bz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def _bm_cyl(bm: bmesh.types.BMesh, radius: float, length: float,
            gx: float, gy: float, gz: float, axis: str = "Z",
            segments: int = 12, radius_end: float | None = None) -> None:
    r1 = radius
    r2 = radius if radius_end is None else radius_end
    res = bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=r1,
        radius2=r2,
        depth=length,
    )
    verts = res["verts"]
    if axis == "Z":
        # Blender Z -> +Y (glTF -Z) so r1 sits at +Z (Blender -Y) when rotated +90 around X
        bmesh.ops.rotate(bm, verts=verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    elif axis == "X":
        bmesh.ops.rotate(bm, verts=verts, matrix=Matrix.Rotation(math.pi / 2, 3, "Y"))
    bmesh.ops.translate(bm, verts=verts, vec=C.bl_pos(gx, gy, gz))


def _bm_tapered_box(bm: bmesh.types.BMesh,
                    w0: float, h0: float, z0: float,
                    w1: float, h1: float, z1: float,
                    gx: float = 0.0, gy: float = 0.0) -> None:
    """Create a frustum/boot aligned along glTF Z from z0 (dimensions w0xh0) to z1 (w1xh1)."""
    hw0, hh0 = w0 * 0.5, h0 * 0.5
    hw1, hh1 = w1 * 0.5, h1 * 0.5
    c0 = [
        C.bl_pos(gx - hw0, gy - hh0, z0),
        C.bl_pos(gx + hw0, gy - hh0, z0),
        C.bl_pos(gx + hw0, gy + hh0, z0),
        C.bl_pos(gx - hw0, gy + hh0, z0),
    ]
    c1 = [
        C.bl_pos(gx - hw1, gy - hh1, z1),
        C.bl_pos(gx + hw1, gy - hh1, z1),
        C.bl_pos(gx + hw1, gy + hh1, z1),
        C.bl_pos(gx - hw1, gy + hh1, z1),
    ]
    v0 = [bm.verts.new(p) for p in c0]
    v1 = [bm.verts.new(p) for p in c1]
    bm.faces.new((v0[3], v0[2], v0[1], v0[0]))
    bm.faces.new((v1[0], v1[1], v1[2], v1[3]))
    for i in range(4):
        ni = (i + 1) % 4
        bm.faces.new((v0[i], v0[ni], v1[ni], v1[i]))


def _bm_tube_seg(bm: bmesh.types.BMesh, p0: tuple[float, float, float],
                 p1: tuple[float, float, float], r0: float, r1: float,
                 segments: int = 8) -> None:
    """Create a tapered cylinder segment between two glTF points."""
    a = C.bl_pos(*p0)
    b = C.bl_pos(*p1)
    vec = b - a
    length = vec.length
    if length < 1e-6:
        return
    res = bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=r0,
        radius2=r1,
        depth=length,
    )
    rot = Vector((0.0, 0.0, 1.0)).rotation_difference(vec.normalized()).to_matrix()
    bmesh.ops.rotate(bm, verts=res["verts"], matrix=rot)
    bmesh.ops.translate(bm, verts=res["verts"], vec=(a + b) * 0.5)


def _finalize_group(name: str, bm: bmesh.types.BMesh, mat: bpy.types.Material,
                    parent: bpy.types.Object, bevel: float = 0.0,
                    uv_scale: float = 28.0) -> bpy.types.Object | None:
    if len(bm.verts) == 0 or len(bm.faces) == 0:
        bm.free()
        return None
    return C._finalize_bm_obj(
        name=name,
        bm=bm,
        mat=mat,
        parent=parent,
        bevel_w=bevel,
        bevel_segs=1 if bevel > 0.0 else 1,
        weighted_normal=False,
        uv_scale=uv_scale,
    )


def _mat(name: str, rgba: tuple[float, float, float, float],
         metallic: float = 0.0, roughness: float = 0.45,
         alpha: float = 1.0) -> bpy.types.Material:
    m = C.make_solid_pbr(name, rgba, metallic=metallic, roughness=roughness, alpha=alpha)
    if alpha < 1.0:
        if hasattr(m, "blend_method"):
            try:
                m.blend_method = "BLEND"
            except Exception:
                pass
        if hasattr(m, "surface_render_method"):
            m.surface_render_method = "DITHERED"
    return m


def _add_heatsink_fins(bm: bmesh.types.BMesh, width: float, y_base: float,
                       fin_h: float, z_front: float, z_back: float,
                       count: int, fin_thick: float = 0.00075) -> None:
    depth = z_front - z_back
    zc = (z_front + z_back) * 0.5
    if count <= 1:
        _bm_box(bm, fin_thick, fin_h, depth, 0.0, y_base + fin_h * 0.5, zc)
        return
    span = width - fin_thick
    for i in range(count):
        x = -span * 0.5 + span * (i / (count - 1))
        _bm_box(bm, fin_thick, fin_h, depth, x, y_base + fin_h * 0.5, zc)


def _add_pull_tab_loop(bm: bmesh.types.BMesh, w: float, y_top: float,
                       z_pivot: float, length: float = 0.015,
                       thickness: float = 0.0014, drop_y: float = 0.003) -> None:
    """Create a realistic flat bail/pull-tab extending toward +Z from the plug face."""
    # Side rails
    rail_x = w * 0.42
    _bm_box(bm, thickness, thickness, length, -rail_x, y_top - drop_y * 0.5, z_pivot + length * 0.5)
    _bm_box(bm, thickness, thickness, length, rail_x, y_top - drop_y * 0.5, z_pivot + length * 0.5)
    # End crossbar / grip tab
    _bm_box(bm, w * 0.96, thickness * 1.4, thickness * 2.2, 0.0, y_top - drop_y * 0.5, z_pivot + length)


# ---------------------------------------------------------------------------
# Family Builders (each returns (root, mats_used_dict, description))
# ---------------------------------------------------------------------------

def build_rj45(root: bpy.types.Object, shielded: bool = False) -> None:
    """Cat6 translucent crystal RJ45 or Cat6A shielded metal RJ45 (mount: anchor_origin)."""
    bm_shell = _new_bm()
    bm_boot = _new_bm()
    bm_gold = _new_bm()

    # Main crystal/shielded plug body: 11.7 x 8.2 mm, extending behind lock plane (-Z) to +Z
    w = 0.0124 if shielded else 0.0117
    h = 0.0088 if shielded else 0.0082
    _bm_box(bm_shell, w, h, 0.0195, 0.0, 0.0, -0.0038)
    # Locking latch tab on top (+Y) rising rearward toward +Z
    _bm_box(bm_shell, 0.0046, 0.0014, 0.0115, 0.0, h * 0.5 + 0.0012, -0.0020)
    _bm_box(bm_shell, 0.0062, 0.0028, 0.0022, 0.0, h * 0.5 + 0.0019, 0.0042)
    # Front tapered nose
    _bm_tapered_box(bm_shell, w * 0.94, h * 0.92, -0.0136, w * 0.78, h * 0.78, -0.0155)
    # Shield collar flange for Cat6A
    if shielded:
        _bm_box(bm_shell, w + 0.0016, h + 0.0014, 0.0026, 0.0, 0.0, 0.0052)

    # 8 gold 8P8C pins at bottom-front face (-Y, -Z)
    for i in range(8):
        px = (i - 3.5) * 0.00102
        _bm_box(bm_gold, 0.00058, 0.0016, 0.0062, px, -h * 0.34, -0.0102)

    # Molded snagless strain-relief boot (extending toward +Z, thicker for Cat6A)
    boot_r = 0.0048 if shielded else 0.0041
    cable_r = 0.0034 if shielded else 0.0029
    _bm_tapered_box(bm_boot, w * 0.96, h * 0.94, 0.0058, boot_r * 2.1, boot_r * 2.0, 0.0155)
    # Snagless dome over latch tip
    _bm_box(bm_boot, 0.0074, 0.0034, 0.0075, 0.0, h * 0.5 + 0.0020, 0.0088)
    # Ribbed strain-relief segments
    for k in range(3):
        z0 = 0.0155 + k * 0.0036
        rr = boot_r * (0.94 - k * 0.12)
        _bm_cyl(bm_boot, rr, 0.0024, 0.0, 0.0, z0 + 0.0012, axis="Z", segments=10)
    # Short cable stub tail
    _bm_cyl(bm_boot, cable_r, 0.014, 0.0, 0.0, 0.032, axis="Z", segments=10)

    if shielded:
        m_shell = _mat("MAT_RJ45_SHIELD", COL_NICKEL_SHIELD, metallic=0.88, roughness=0.28)
        m_boot = _mat("MAT_RJ45_BOOT_6A", COL_CAT6A_SLATE, metallic=0.05, roughness=0.46)
    else:
        m_shell = _mat("MAT_RJ45_CRYSTAL", COL_CLEAR_PC, metallic=0.05, roughness=0.24, alpha=0.62)
        m_boot = _mat("MAT_RJ45_BOOT_6", COL_CAT6_BLUE, metallic=0.04, roughness=0.44)
    m_gold = _mat("MAT_CONTACT_GOLD_CONN", COL_GOLD, metallic=0.92, roughness=0.26)

    _finalize_group("GEO_PLUG_SHELL", bm_shell, m_shell, root, bevel=0.00035 if not shielded else 0.0003)
    _finalize_group("GEO_PLUG_BOOT", bm_boot, m_boot, root, bevel=0.00025)
    _finalize_group("GEO_PLUG_CONTACTS", bm_gold, m_gold, root, bevel=0.0)


def build_lc_duplex(root: bpy.types.Object, color_rgba: tuple[float, float, float, float],
                    variant_tag: str) -> None:
    """LC Duplex fiber patch connector (OS2 yellow / OM3 aqua / OM4 magenta)."""
    bm_body = _new_bm()
    bm_ferrule = _new_bm()
    bm_boot = _new_bm()

    # Twin LC bodies joined by duplex clip (pitch 6.25 mm)
    for sx in (-1.0, 1.0):
        cx = sx * 0.00312
        _bm_box(bm_body, 0.0048, 0.0048, 0.0185, cx, 0.0, -0.0018)
        # Spring latch arm on top
        _bm_box(bm_body, 0.0028, 0.0010, 0.0110, cx, 0.0032, 0.0010)
        _bm_box(bm_body, 0.0026, 0.0020, 0.0016, cx, 0.0036, 0.0068)
        # White ceramic ferrule protruding forward (-Z into transceiver)
        _bm_cyl(bm_ferrule, 0.00062, 0.0058, cx, 0.0, -0.0138, axis="Z", segments=10)
        # Tapered strain-relief boot (+Z)
        _bm_cyl(bm_boot, 0.0022, 0.0145, cx, 0.0, 0.0145, axis="Z", segments=10, radius_end=0.0013)
        # Thin fiber stub
        _bm_cyl(bm_boot, 0.0010, 0.012, cx, 0.0, 0.0275, axis="Z", segments=8)

    # Duplex yoke clip bridging the two LC plugs
    _bm_box(bm_ferrule, 0.0122, 0.0028, 0.0068, 0.0, 0.0014, 0.0038)

    m_body = _mat(f"MAT_LC_BODY_{variant_tag}", color_rgba, metallic=0.04, roughness=0.40)
    m_ferr = _mat("MAT_LC_FERRULE_CERAMIC", COL_CERAMIC, metallic=0.06, roughness=0.28)
    m_boot = _mat(f"MAT_LC_BOOT_{variant_tag}", color_rgba, metallic=0.04, roughness=0.52)

    _finalize_group("GEO_LC_BODY", bm_body, m_body, root, bevel=0.00025)
    _finalize_group("GEO_LC_CLIP_FERRULE", bm_ferrule, m_ferr, root, bevel=0.0)
    _finalize_group("GEO_LC_BOOTS", bm_boot, m_boot, root, bevel=0.0)


def build_sc_duplex(root: bpy.types.Object) -> None:
    """SC Duplex square push-pull connector (used for cable__lc_sc)."""
    bm_body = _new_bm()
    bm_ferrule = _new_bm()
    bm_boot = _new_bm()

    # Twin SC square outer housings (pitch 12.7 mm, slightly larger classic push-pull silhouette)
    for sx in (-1.0, 1.0):
        cx = sx * 0.00635
        # Inner ferrule barrel sleeve
        _bm_box(bm_ferrule, 0.0074, 0.0074, 0.0125, cx, 0.0, -0.0082)
        # White ceramic ferrule tip
        _bm_cyl(bm_ferrule, 0.00125, 0.0046, cx, 0.0, -0.0165, axis="Z", segments=10)
        # Blue push-pull outer grip shell
        _bm_box(bm_body, 0.0096, 0.0092, 0.0185, cx, 0.0, 0.0025)
        # Raised grip ridges on top/bottom
        for kz in (-0.002, 0.002, 0.006):
            _bm_box(bm_body, 0.0082, 0.0102, 0.0012, cx, 0.0, kz)
        # Strain-relief boot
        _bm_cyl(bm_boot, 0.0026, 0.0155, cx, 0.0, 0.0195, axis="Z", segments=10, radius_end=0.0014)
        _bm_cyl(bm_boot, 0.0012, 0.011, cx, 0.0, 0.0325, axis="Z", segments=8)

    # Duplex yoke bridge
    _bm_box(bm_body, 0.0226, 0.0046, 0.0085, 0.0, 0.0, 0.0055)

    m_body = _mat("MAT_SC_BODY_BLUE", COL_SC_BLUE, metallic=0.04, roughness=0.40)
    m_ferr = _mat("MAT_SC_FERRULE_CERAMIC", COL_CERAMIC, metallic=0.06, roughness=0.28)
    m_boot = _mat("MAT_SC_BOOT_YELLOW", COL_OS2_YELLOW, metallic=0.04, roughness=0.50)

    _finalize_group("GEO_SC_BODY", bm_body, m_body, root, bevel=0.0003)
    _finalize_group("GEO_SC_FERRULES", bm_ferrule, m_ferr, root, bevel=0.0)
    _finalize_group("GEO_SC_BOOTS", bm_boot, m_boot, root, bevel=0.0)


def build_mpo(root: bpy.types.Object, lanes: int = 12) -> None:
    """MPO-12 or MPO-16 high-density parallel fiber push-pull connector."""
    bm_body = _new_bm()
    bm_ferrule = _new_bm()
    bm_boot = _new_bm()

    is_16 = lanes == 16
    w = 0.0148 if is_16 else 0.0124
    h = 0.0088 if is_16 else 0.0080
    accent_col = COL_MPO16_GREEN if is_16 else COL_OM3_AQUA

    # Inner MT ferrule core protruding -Z
    _bm_box(bm_ferrule, w * 0.72, h * 0.44, 0.0085, 0.0, 0.0, -0.0108)
    # Two precision guide pin tips
    for sx in (-1.0, 1.0):
        _bm_cyl(bm_ferrule, 0.00042, 0.0032, sx * w * 0.28, 0.0, -0.0160, axis="Z", segments=8)

    # Outer push-pull coupling sleeve
    _bm_box(bm_body, w, h, 0.0205, 0.0, 0.0, 0.0018)
    # Offset polarity key on top (distinguishes MPO-16 offset vs MPO-12 centered)
    key_x = 0.0024 if is_16 else 0.0
    _bm_box(bm_body, 0.0024, 0.0018, 0.0165, key_x, h * 0.5 + 0.0008, -0.0012)
    # Grip ridges
    for kz in (0.003, 0.0065, 0.010):
        _bm_box(bm_body, w + 0.0008, h * 0.86, 0.0012, 0.0, 0.0, kz)

    # Wide tapered oval/rectangular strain-relief boot
    boot_w = 0.0098 if is_16 else 0.0082
    boot_h = 0.0066 if is_16 else 0.0056
    _bm_tapered_box(bm_boot, w * 0.84, h * 0.82, 0.0120, boot_w, boot_h, 0.0245)
    # Flat trunk fiber stub
    _bm_cyl(bm_boot, 0.0026 if is_16 else 0.0021, 0.016, 0.0, 0.0, 0.0325, axis="Z", segments=10)

    m_body = _mat(f"MAT_MPO{lanes}_BODY", accent_col, metallic=0.05, roughness=0.40)
    m_ferr = _mat("MAT_MPO_FERRULE", COL_CERAMIC, metallic=0.08, roughness=0.30)
    m_boot = _mat("MAT_MPO_BOOT_DARK", COL_DARK_BOOT, metallic=0.04, roughness=0.52)

    _finalize_group("GEO_MPO_BODY", bm_body, m_body, root, bevel=0.0003)
    _finalize_group("GEO_MPO_FERRULE", bm_ferrule, m_ferr, root, bevel=0.0)
    _finalize_group("GEO_MPO_BOOT", bm_boot, m_boot, root, bevel=0.0)


def build_dac_aoc(root: bpy.types.Object, form: str, is_dac: bool,
                  tab_color: tuple[float, float, float, float], tag: str) -> None:
    """DAC / AOC integrated plug head with pull tab and strain-relief boot."""
    dims = {
        "sfp":     (0.0138, 0.0088, 0.028, 0.009, 0.0034 if is_dac else 0.0021, 0),
        "sfp28":   (0.0138, 0.0088, 0.028, 0.009, 0.0035 if is_dac else 0.0021, 0),
        "qsfp":    (0.0184, 0.0086, 0.032, 0.010, 0.0044 if is_dac else 0.0026, 0),
        "qsfp28":  (0.0184, 0.0086, 0.032, 0.010, 0.0046 if is_dac else 0.0026, 0),
        "qsfp56":  (0.0184, 0.0088, 0.033, 0.010, 0.0045 if is_dac else 0.0027, 4),
        "qsfp_dd": (0.0184, 0.0092, 0.038, 0.012, 0.0046 if is_dac else 0.0029, 5),
        "qsfp112": (0.0184, 0.0092, 0.036, 0.011, 0.0045 if is_dac else 0.0028, 5),
        "osfp":    (0.0226, 0.0130, 0.040, 0.013, 0.0054 if is_dac else 0.0036, 7),
    }
    w, h, inner_d, outer_d, cable_r, fins = dims[form]
    bm_metal = _new_bm()
    bm_boot = _new_bm()
    bm_tab = _new_bm()

    # Main die-cast shell extending from -inner_d into cage to +outer_d past lock plane
    z_back = -inner_d
    z_front = outer_d
    _bm_box(bm_metal, w, h, z_front - z_back, 0.0, 0.0, (z_front + z_back) * 0.5)
    # Lock flange lip at Z=0
    _bm_box(bm_metal, w + 0.0012, h + 0.0010, 0.0024, 0.0, 0.0, 0.0005)
    # Heatsink fins for high-speed forms
    if fins > 0:
        fin_h = 0.0026 if form == "osfp" else 0.0014
        _add_heatsink_fins(bm_metal, w * 0.88, h * 0.5, fin_h, z_front - 0.0015, z_back + 0.003, fins)

    # Strain-relief boot (thick shielded for DAC, slim for AOC)
    boot_w = min(w * 0.78, cable_r * 3.0)
    boot_h = min(h * 0.78, cable_r * 2.6)
    _bm_tapered_box(bm_boot, boot_w, boot_h, z_front, cable_r * 2.2, cable_r * 2.2, z_front + 0.0115)
    # 2 ribbed collar rings sitting cleanly past the tapered boot face (no diamond intersection)
    for k in range(2):
        rz = z_front + 0.0132 + k * 0.0036
        rr = cable_r * (1.28 - k * 0.14)
        _bm_cyl(bm_boot, rr, 0.0020, 0.0, 0.0, rz, axis="Z", segments=12)
    # Short cable stub tail
    _bm_cyl(bm_boot, cable_r, 0.018, 0.0, 0.0, z_front + 0.0250, axis="Z", segments=12)

    # Pull tab loop
    _add_pull_tab_loop(bm_tab, w * 0.82, -h * 0.5 - 0.0002, z_front - 0.0015,
                       length=0.016, thickness=0.0013, drop_y=-0.0024)

    m_metal = _mat("MAT_TRANSCEIVER_SHELL", COL_ZINC_METAL, metallic=0.86, roughness=0.28)
    m_boot = _mat(f"MAT_BOOT_{'DAC' if is_dac else 'AOC'}", COL_DARK_BOOT, metallic=0.05, roughness=0.48)
    m_tab = _mat(f"MAT_PULLTAB_{tag}", tab_color, metallic=0.08, roughness=0.38)

    _finalize_group("GEO_PLUG_SHELL", bm_metal, m_metal, root, bevel=0.0003)
    _finalize_group("GEO_PLUG_BOOT", bm_boot, m_boot, root, bevel=0.0)
    _finalize_group("GEO_PLUG_PULLTAB", bm_tab, m_tab, root, bevel=0.0)


def build_breakout(root: bpy.types.Object, main_form: str,
                   tab_color: tuple[float, float, float, float], tag: str) -> None:
    """Breakout cable main plug + Y-boot divider manifold + 4 fanout leg stubs (maxZ <= 0.059m)."""
    is_400g = main_form == "qsfp_dd"
    w = 0.0184
    h = 0.0092 if is_400g else 0.0086
    z_back = -0.036 if is_400g else -0.030
    z_front = 0.011

    bm_metal = _new_bm()
    bm_boot = _new_bm()
    bm_tab = _new_bm()

    # Main QSFP28 / QSFP-DD housing
    _bm_box(bm_metal, w, h, z_front - z_back, 0.0, 0.0, (z_front + z_back) * 0.5)
    _bm_box(bm_metal, w + 0.0012, h + 0.0010, 0.0024, 0.0, 0.0, 0.0005)
    if is_400g:
        _add_heatsink_fins(bm_metal, w * 0.88, h * 0.5, 0.0014, z_front - 0.001, z_back + 0.004, 5)

    # Trunk collar -> 1-to-4 Y-boot breakout node (z: 0.011 -> 0.034)
    _bm_tapered_box(bm_boot, 0.0125, 0.0076, z_front, 0.0155, 0.0092, 0.0225)
    _bm_tapered_box(bm_boot, 0.0155, 0.0092, 0.0225, 0.0240, 0.0120, 0.0345)

    # 4 fanout leg stubs fanning out symmetrically (strictly <= 0.058m Z)
    leg_r = 0.0024 if is_400g else 0.0019
    leg_offsets = [(-0.0095, 0.0032), (-0.0032, -0.0032), (0.0032, 0.0032), (0.0095, -0.0032)]
    for lx, ly in leg_offsets:
        p0 = (lx * 0.55, ly * 0.55, 0.0335)
        p1 = (lx * 1.45, ly * 1.35, 0.0565)
        _bm_tube_seg(bm_boot, p0, p1, leg_r * 1.15, leg_r * 0.88, segments=8)
        # Color-coded leg band ring for breakout lane identification
        mid = tuple((p0[i] + p1[i]) * 0.5 for i in range(3))
        end_b = tuple(p0[i] + (p1[i] - p0[i]) * 0.68 for i in range(3))
        _bm_tube_seg(bm_tab, mid, end_b, leg_r * 1.24, leg_r * 1.20, segments=8)

    # Pull tab under the main plug
    _add_pull_tab_loop(bm_tab, w * 0.82, -h * 0.5 - 0.0002, z_front - 0.001,
                       length=0.014, thickness=0.0013, drop_y=-0.0024)

    m_metal = _mat("MAT_TRANSCEIVER_SHELL", COL_ZINC_METAL, metallic=0.86, roughness=0.28)
    m_boot = _mat("MAT_BREAKOUT_BOOT", COL_DARK_BOOT, metallic=0.05, roughness=0.48)
    m_tab = _mat(f"MAT_BREAKOUT_ACCENT_{tag}", tab_color, metallic=0.08, roughness=0.38)

    _finalize_group("GEO_BREAKOUT_SHELL", bm_metal, m_metal, root, bevel=0.0003)
    _finalize_group("GEO_BREAKOUT_YBOOT", bm_boot, m_boot, root, bevel=0.0)
    _finalize_group("GEO_BREAKOUT_ACCENT", bm_tab, m_tab, root, bevel=0.0)


def build_standalone_optic(root: bpy.types.Object, form: str, media: str,
                           bail_color: tuple[float, float, float, float], tag: str) -> None:
    """Standalone transceiver module (SFP..OSFP) with fins, bail latch, and PORT_ANCHOR_FRONT_OPTIC_1."""
    dims = {
        "sfp":     (0.0138, 0.0088, 0.044, 0.011, 0),
        "sfp_p":   (0.0138, 0.0088, 0.044, 0.011, 0),
        "sfp28":   (0.0138, 0.0088, 0.044, 0.012, 0),
        "qsfp":    (0.0184, 0.0086, 0.052, 0.013, 0),
        "qsfp28":  (0.0184, 0.0086, 0.052, 0.013, 0),
        "qsfp56":  (0.0184, 0.0088, 0.054, 0.014, 4),
        "qsfp_dd": (0.0184, 0.0092, 0.058, 0.016, 6),
        "qsfp112": (0.0184, 0.0092, 0.056, 0.015, 5),
        "osfp":    (0.0226, 0.0130, 0.062, 0.018, 8),
    }
    w, h, inner_d, outer_d, fins = dims[form]
    bm_metal = _new_bm()
    bm_throat = _new_bm()
    bm_bail = _new_bm()

    # Main brushed metal housing extending behind lock plane (-Z)
    z_back = -inner_d
    z_front = outer_d
    _bm_box(bm_metal, w, h, z_front - z_back, 0.0, 0.0, (z_front + z_back) * 0.5)
    # Bezel rim lip framing recessed receptacle cavity at +Z front face
    wall = 0.0014
    lip_d = 0.0032
    _bm_box(bm_metal, w + 0.0010, wall, lip_d, 0.0, h * 0.5 - wall * 0.5 + 0.0005, z_front + lip_d * 0.5)
    _bm_box(bm_metal, w + 0.0010, wall, lip_d, 0.0, -h * 0.5 + wall * 0.5 - 0.0005, z_front + lip_d * 0.5)
    _bm_box(bm_metal, wall, h + 0.0010, lip_d, -w * 0.5 + wall * 0.5 - 0.0005, 0.0, z_front + lip_d * 0.5)
    _bm_box(bm_metal, wall, h + 0.0010, lip_d, w * 0.5 - wall * 0.5 + 0.0005, 0.0, z_front + lip_d * 0.5)

    # Cooling heatsink fins for 200G / 400G / 800G modules
    if fins > 0:
        fin_h = 0.0032 if form == "osfp" else 0.0019
        _add_heatsink_fins(bm_metal, w * 0.90, h * 0.5, fin_h, z_front - 0.001, z_back + 0.008, fins)

    # Recessed dark receptacle insert (LC duplex or MPO wide port)
    cav_w = w - 2.4 * wall
    cav_h = h - 2.4 * wall
    _bm_box(bm_throat, cav_w, cav_h, 0.0020, 0.0, 0.0, z_front + 0.0006)
    if media == "lc_duplex":
        # Center septum divider between TX/RX LC barrels
        _bm_box(bm_metal, 0.0010, cav_h * 0.85, 0.0026, 0.0, 0.0, z_front + 0.0012)

    # Colored bail latch wire / pull bar wrapped around lower front edge
    _bm_box(bm_bail, w * 0.96, 0.0016, 0.0020, 0.0, -h * 0.5 - 0.0008, z_front + 0.0020)
    for sx in (-1.0, 1.0):
        _bm_box(bm_bail, 0.0014, h * 0.55, 0.0018, sx * (w * 0.5 + 0.0004), -h * 0.22, z_front + 0.0016)
        _bm_box(bm_bail, 0.0014, 0.0016, 0.0110, sx * (w * 0.5 + 0.0004), 0.0004, z_front - 0.0035)
    # Mini pull handle tab sticking forward
    _bm_box(bm_bail, w * 0.62, 0.0018, 0.0065, 0.0, -h * 0.5 - 0.0012, z_front + 0.0058)

    m_metal = _mat("MAT_OPTIC_BODY", COL_ZINC_METAL, metallic=0.86, roughness=0.27)
    m_throat = _mat("MAT_OPTIC_THROAT", COL_DARK_THROAT, metallic=0.06, roughness=0.72)
    m_bail = _mat(f"MAT_OPTIC_BAIL_{tag}", bail_color, metallic=0.14, roughness=0.36)

    _finalize_group("GEO_OPTIC_SHELL", bm_metal, m_metal, root, bevel=0.0003)
    _finalize_group("GEO_OPTIC_THROAT", bm_throat, m_throat, root, bevel=0.0)
    _finalize_group("GEO_OPTIC_BAIL", bm_bail, m_bail, root, bevel=0.0)

    # Embedded secondary PORT_ANCHOR_* for patch cord insertion (spec §5.2 & validator regex)
    C.add_anchor(
        "PORT_ANCHOR_FRONT_OPTIC_1",
        0.0, 0.0, z_front + 0.0022,
        parent=root,
        extras={
            "component_type": "port_anchor",
            "slot": 0,
            "subslot": 0,
            "port_index": 1,
            "media": media,
            "connection_face": "front",
            "plug_insert_depth_m": 0.006,
        },
        facing="+Z",
    )


def build_power_plug(root: bpy.types.Object, kind: str) -> None:
    """Power connector Prefab: C13 (c13_c14), C19 (c19_c20), or GB 3-prong (gb_3prong_c13)."""
    bm_body = _new_bm()
    bm_metal = _new_bm()
    bm_collar = _new_bm()

    if kind == "c13_c14":
        # IEC C13 female molded plug (chamfered top corners)
        _bm_box(bm_body, 0.0230, 0.0156, 0.0320, 0.0, 0.0, -0.0040)
        _bm_box(bm_body, 0.0190, 0.0026, 0.0260, 0.0, 0.0086, -0.0040)
        # Rear molded grip flare & boot
        _bm_tapered_box(bm_body, 0.0245, 0.0178, 0.0120, 0.0160, 0.0125, 0.0240)
        _bm_cyl(bm_body, 0.0052, 0.016, 0.0, 0.0, 0.0320, axis="Z", segments=12, radius_end=0.0042)
        # Red A-feed collar accent ring
        _bm_cyl(bm_collar, 0.0058, 0.0032, 0.0, 0.0, 0.0255, axis="Z", segments=12)
        # 3 recessed brass contact sleeves at -Z mating face
        for px, py in [(0.0, 0.0036), (-0.0068, -0.0028), (0.0068, -0.0028)]:
            _bm_box(bm_metal, 0.0024, 0.0040, 0.0040, px, py, -0.0192)
    elif kind == "c19_c20":
        # Heavy-duty IEC C19 high-current rectangular plug
        _bm_box(bm_body, 0.0320, 0.0220, 0.0360, 0.0, 0.0, -0.0050)
        _bm_tapered_box(bm_body, 0.0330, 0.0230, 0.0130, 0.0210, 0.0155, 0.0260)
        _bm_cyl(bm_body, 0.0068, 0.018, 0.0, 0.0, 0.0350, axis="Z", segments=12, radius_end=0.0056)
        # High-power amber/orange collar accent ring
        _bm_cyl(bm_collar, 0.0074, 0.0036, 0.0, 0.0, 0.0275, axis="Z", segments=12)
        # 3 horizontal C19 brass blade slots at -Z mating face
        for px, py in [(0.0, 0.0048), (-0.0085, -0.0036), (0.0085, -0.0036)]:
            _bm_box(bm_metal, 0.0054, 0.0024, 0.0042, px, py, -0.0222)
    else:
        # GB 3-prong wall plug (Type I angled flat brass blades extending -Z)
        _bm_box(bm_body, 0.0360, 0.0330, 0.0200, 0.0, 0.0, 0.0080)
        _bm_tapered_box(bm_body, 0.0320, 0.0280, 0.0180, 0.0180, 0.0150, 0.0280)
        _bm_cyl(bm_body, 0.0052, 0.016, 0.0, 0.0, 0.0360, axis="Z", segments=12, radius_end=0.0042)
        # Blue collar ring
        _bm_cyl(bm_collar, 0.0058, 0.0032, 0.0, 0.0, 0.0295, axis="Z", segments=12)
        # Top vertical ground blade (-Z)
        _bm_box(bm_metal, 0.0018, 0.0066, 0.0180, 0.0, 0.0082, -0.0095)
        # Two angled L/N blades (-Z)
        for sx in (-1.0, 1.0):
            res = bmesh.ops.create_cube(
                bm_metal, size=1.0,
                matrix=Matrix.Diagonal((0.0018, 0.0180, 0.0064, 1.0)),
            )
            bmesh.ops.rotate(bm_metal, verts=res["verts"],
                             matrix=Matrix.Rotation(sx * math.radians(30), 3, "Y"))
            bmesh.ops.translate(bm_metal, verts=res["verts"],
                                vec=C.bl_pos(sx * 0.0068, -0.0058, -0.0095))

    collar_col = COL_TAB_RED if kind == "c13_c14" else (COL_TAB_ORANGE if kind == "c19_c20" else COL_CAT6_BLUE)
    m_body = _mat("MAT_POWER_BODY", COL_DARK_BOOT, metallic=0.05, roughness=0.46)
    m_metal = _mat("MAT_POWER_BRASS", COL_GOLD, metallic=0.90, roughness=0.28)
    m_collar = _mat(f"MAT_POWER_COLLAR_{kind}", collar_col, metallic=0.08, roughness=0.38)

    _finalize_group("GEO_PWR_BODY", bm_body, m_body, root, bevel=0.0005)
    _finalize_group("GEO_PWR_CONTACTS", bm_metal, m_metal, root, bevel=0.0)
    _finalize_group("GEO_PWR_COLLAR", bm_collar, m_collar, root, bevel=0.0)


# ---------------------------------------------------------------------------
# Full 34-Item Registry Specification (matches assets/catalog/cables_optics.json)
# ---------------------------------------------------------------------------

ASSET_SPECS: list[dict] = [
    # Copper (2)
    {"catalog_key": "cable__cat6_rj45", "asset_key": "cable_cat6_rj45", "vendor": "generic", "family": "Copper Patch", "category": "cable_connector", "builder": lambda r: build_rj45(r, shielded=False)},
    {"catalog_key": "cable__cat6a_rj45", "asset_key": "cable_cat6a_rj45", "vendor": "generic", "family": "Copper Patch", "category": "cable_connector", "builder": lambda r: build_rj45(r, shielded=True)},
    # Fiber patch (6)
    {"catalog_key": "cable__lc_lc_os2", "asset_key": "cable_lc_lc_os2", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_lc_duplex(r, COL_OS2_YELLOW, "OS2")},
    {"catalog_key": "cable__lc_lc_om3", "asset_key": "cable_lc_lc_om3", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_lc_duplex(r, COL_OM3_AQUA, "OM3")},
    {"catalog_key": "cable__lc_lc_om4", "asset_key": "cable_lc_lc_om4", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_lc_duplex(r, COL_OM4_MAGENTA, "OM4")},
    {"catalog_key": "cable__lc_sc", "asset_key": "cable_lc_sc", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_sc_duplex(r)},
    {"catalog_key": "cable__mpo12_mpo12", "asset_key": "cable_mpo12_mpo12", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_mpo(r, lanes=12)},
    {"catalog_key": "cable__mpo16_mpo16", "asset_key": "cable_mpo16_mpo16", "vendor": "generic", "family": "Fiber Patch", "category": "cable_connector", "builder": lambda r: build_mpo(r, lanes=16)},
    # DAC / AOC (12)
    {"catalog_key": "cable__10g_sfp_dac", "asset_key": "cable_10g_sfp_dac", "vendor": "generic", "family": "DAC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "sfp", True, COL_TAB_ORANGE, "10GDAC")},
    {"catalog_key": "cable__10g_sfp_aoc", "asset_key": "cable_10g_sfp_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "sfp", False, COL_OM3_AQUA, "10GAOC")},
    {"catalog_key": "cable__25g_sfp28_dac", "asset_key": "cable_25g_sfp28_dac", "vendor": "generic", "family": "DAC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "sfp28", True, COL_SC_BLUE, "25GDAC")},
    {"catalog_key": "cable__25g_sfp28_aoc", "asset_key": "cable_25g_sfp28_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "sfp28", False, COL_TAB_TEAL, "25GAOC")},
    {"catalog_key": "cable__40g_qsfp_dac", "asset_key": "cable_40g_qsfp_dac", "vendor": "generic", "family": "DAC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp", True, COL_TAB_BEIGE, "40GDAC")},
    {"catalog_key": "cable__40g_qsfp_aoc", "asset_key": "cable_40g_qsfp_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp", False, COL_OM3_AQUA, "40GAOC")},
    {"catalog_key": "cable__100g_qsfp28_dac", "asset_key": "cable_100g_qsfp28_dac", "vendor": "generic", "family": "DAC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp28", True, COL_TAB_RED, "100GDAC")},
    {"catalog_key": "cable__100g_qsfp28_aoc", "asset_key": "cable_100g_qsfp28_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp28", False, COL_OS2_YELLOW, "100GAOC")},
    {"catalog_key": "cable__200g_qsfp56_aoc", "asset_key": "cable_200g_qsfp56_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp56", False, COL_OM4_MAGENTA, "200GAOC")},
    {"catalog_key": "cable__400g_qsfp_dd_aoc", "asset_key": "cable_400g_qsfp_dd_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp_dd", False, COL_SC_BLUE, "400GDDAOC")},
    {"catalog_key": "cable__400g_qsfp112_aoc", "asset_key": "cable_400g_qsfp112_aoc", "vendor": "generic", "family": "AOC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "qsfp112", False, COL_MPO16_GREEN, "400G112AOC")},
    {"catalog_key": "cable__800g_osfp", "asset_key": "cable_800g_osfp", "vendor": "generic", "family": "AOC/DAC", "category": "cable_connector", "builder": lambda r: build_dac_aoc(r, "osfp", True, COL_TAB_ORANGE, "800GOSFP")},
    # Breakout (2)
    {"catalog_key": "cable__100g_qsfp28_4_25g_sfp28", "asset_key": "cable_100g_qsfp28_4x25g_sfp28", "vendor": "generic", "family": "Breakout", "category": "cable_connector", "builder": lambda r: build_breakout(r, "qsfp28", COL_OM3_AQUA, "100G4X25")},
    {"catalog_key": "cable__400g_qsfp_dd_4_100g_qsfp28", "asset_key": "cable_400g_qsfp_dd_4x100g_qsfp28", "vendor": "generic", "family": "Breakout", "category": "cable_connector", "builder": lambda r: build_breakout(r, "qsfp_dd", COL_TAB_ORANGE, "400G4X100")},
    # Standalone optics (9)
    {"catalog_key": "cable__1g_sfp", "asset_key": "optic_1g_sfp", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "sfp", "lc_duplex", COL_TAB_BEIGE, "1GSFP")},
    {"catalog_key": "cable__10g_sfp", "asset_key": "optic_10g_sfp_plus", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "sfp_p", "lc_duplex", COL_SC_BLUE, "10GSFP")},
    {"catalog_key": "cable__25g_sfp28", "asset_key": "optic_25g_sfp28", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "sfp28", "lc_duplex", COL_OM3_AQUA, "25GSFP28")},
    {"catalog_key": "cable__40g_qsfp", "asset_key": "optic_40g_qsfp_plus", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "qsfp", "mpo12", COL_TAB_BEIGE, "40GQSFP")},
    {"catalog_key": "cable__100g_qsfp28", "asset_key": "optic_100g_qsfp28", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "qsfp28", "lc_duplex", COL_SC_BLUE, "100GQSFP28")},
    {"catalog_key": "cable__200g_qsfp56", "asset_key": "optic_200g_qsfp56", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "qsfp56", "mpo12", COL_OM4_MAGENTA, "200GQSFP56")},
    {"catalog_key": "cable__400g_qsfp_dd", "asset_key": "optic_400g_qsfp_dd", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "qsfp_dd", "mpo12", COL_TAB_ORANGE, "400GQSFPDD")},
    {"catalog_key": "cable__400g_qsfp112", "asset_key": "optic_400g_qsfp112", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "qsfp112", "mpo12", COL_TAB_TEAL, "400GQSFP112")},
    {"catalog_key": "cable__800g_osfp__2", "asset_key": "optic_800g_osfp", "vendor": "generic", "family": "Optic Transceiver", "category": "optic_transceiver", "builder": lambda r: build_standalone_optic(r, "osfp", "mpo16", COL_TAB_RED, "800GOSFP")},
    # Power cords (3)
    {"catalog_key": "cable__c13_c14", "asset_key": "pwr_c13_c14", "vendor": "generic", "family": "Power Cord", "category": "power_connector", "builder": lambda r: build_power_plug(r, "c13_c14")},
    {"catalog_key": "cable__c19_c20", "asset_key": "pwr_c19_c20", "vendor": "generic", "family": "Power Cord", "category": "power_connector", "builder": lambda r: build_power_plug(r, "c19_c20")},
    {"catalog_key": "cable__c13", "asset_key": "pwr_gb_3prong_c13", "vendor": "generic", "family": "Power Cord", "category": "power_connector", "builder": lambda r: build_power_plug(r, "gb_3prong_c13")},
]


def _render_thumb_webp(asset_key: str, mn: list[float], mx: list[float], dims: list[float]) -> Path:
    """Render 512x512 Cycles CPU WebP thumbnail directly to public/assets/3d/thumbnails/."""
    OUT_THUMB_DIR.mkdir(parents=True, exist_ok=True)
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
    span = max(dims[0], dims[1], dims[2], 0.025)
    C.setup_studio_render(512, 512, samples=12, transparent=False, bg_rgb=(0.12, 0.15, 0.19))
    bpy.context.scene.render.image_settings.file_format = "WEBP"
    bpy.context.scene.render.image_settings.quality = 86
    bpy.context.scene.view_settings.exposure = -0.15
    C.add_three_point_lights(center, max(0.06, span * 2.2))
    # Tiny clip_start for mm-scale connector framing
    dist = span * 2.15
    cam_data = bpy.data.cameras.new("ThumbCam")
    cam_data.type = "PERSP"
    cam_data.lens = 50.0
    cam_data.clip_start = 0.001
    cam_data.clip_end = 10.0
    cam_obj = bpy.data.objects.new("ThumbCam", cam_data)
    cam_obj.location = C.bl_pos(center[0] + dist * 0.72, center[1] + dist * 0.44, center[2] + dist * 0.78)
    direction = C.bl_pos(*center) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    out_path = OUT_THUMB_DIR / f"{asset_key}_thumb.webp"
    bpy.context.scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(cam_obj, do_unlink=True)
    bpy.data.cameras.remove(cam_data, do_unlink=True)
    return out_path


def _render_showcase_sheet(out_png: Path, keys: list[str], title: str) -> Path:
    """Append selected cable/optic .blend assets side-by-side and render one Cycles CPU showcase PNG."""
    # Render showcase without calling libraries.load on the currently open .blend file
    first_path = C.SRC_BLEND_DIR / BLEND_SUBDIR / f"{keys[0]}.blend"
    bpy.ops.wm.open_mainfile(filepath=str(first_path))
    spacing = 0.052
    n = len(keys)
    start_x = -0.5 * (n - 1) * spacing
    first_root = bpy.data.objects.get("NEXORA_ASSET_ROOT")
    if first_root is not None:
        first_root.name = "SHOW_0_ROOT"
        first_root.location = C.bl_pos(start_x, 0.0, 0.0)
    for i, key in enumerate(keys[1:], start=1):
        bpath = C.SRC_BLEND_DIR / BLEND_SUBDIR / f"{key}.blend"
        if not bpath.exists():
            continue
        with bpy.data.libraries.load(str(bpath), link=False) as (df, dt):
            dt.objects = list(df.objects)
        root = None
        for obj in dt.objects:
            if obj is None:
                continue
            bpy.context.scene.collection.objects.link(obj)
            obj.name = f"SHOW_{i}_{obj.name}"
            if obj.parent is None:
                root = obj
        if root is not None:
            root.location = C.bl_pos(start_x + i * spacing, 0.0, 0.0)

    span = max(0.16, n * spacing * 0.85)
    C.setup_studio_render(1280, 440, samples=24, transparent=False, bg_rgb=(0.13, 0.16, 0.21))
    bpy.context.scene.view_settings.exposure = -0.45
    C.add_three_point_lights((0.0, 0.0, 0.0), span * 1.1)
    cam_data = bpy.data.cameras.new("ShowCam")
    cam_data.type = "PERSP"
    cam_data.lens = 45.0
    cam_data.clip_start = 0.001
    cam_data.clip_end = 10.0
    cam_obj = bpy.data.objects.new("ShowCam", cam_data)
    cam_obj.location = C.bl_pos(0.0, span * 0.42, span * 1.55)
    direction = C.bl_pos(0.0, 0.0, 0.0) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    out_png.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.scene.render.filepath = str(out_png)
    bpy.ops.render.render(write_still=True)
    print(f"Rendered showcase {title}: {out_png}")
    return out_png


def build_one(spec: dict, skip_thumbs: bool = False) -> dict:
    key = spec["asset_key"]
    C.clear_scene()
    root = C.create_root("NEXORA_ASSET_ROOT")
    spec["builder"](root)

    # Apply modifiers first so bbox calculation is exact
    C.batch_apply_all_modifiers_and_transforms(root)
    mn, mx, dims = C.compute_gltf_bbox(root)

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": key,
        "assetVersion": "3.1.0",
        "catalogKey": spec["catalog_key"],
        "vendor": spec["vendor"],
        "family": spec["family"],
        "category": spec["category"],
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "module",
        "dimensionsM": dims,
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
    }
    C.set_scene_extras(extras)

    blend_path = C.save_blend(f"{BLEND_SUBDIR}/{key}.blend")
    glb_paths, mn, mx, exact_dims = C.export_glb(f"{key}.glb")
    thumb_path = None
    if not skip_thumbs:
        thumb_path = _render_thumb_webp(key, mn, mx, exact_dims)

    tris = sum(len(o.data.polygons) * 2 for o in bpy.data.objects if o.type == "MESH")
    size_kb = glb_paths[0].stat().st_size / 1024.0
    print(
        f"BUILT {key:<34} <- {spec['catalog_key']:<36} "
        f"{size_kb:5.1f} KiB  dims={exact_dims}  z=[{mn[2]:.4f},{mx[2]:.4f}]"
    )
    return {
        "asset_key": key,
        "catalog_key": spec["catalog_key"],
        "glb": f"{key}.glb",
        "blend": str(blend_path),
        "thumb": str(thumb_path) if thumb_path else None,
        "size_kb": round(size_kb, 1),
        "dims": exact_dims,
    }


def _parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser()
    p.add_argument("--only", type=str, default="", help="Comma-separated asset_keys to build")
    p.add_argument("--skip-thumbs", action="store_true")
    p.add_argument("--preview-dir", type=str, default="", help="If set, render family showcase PNGs into dir")
    return p.parse_args(argv)


def main() -> None:
    args = _parse_args()
    # Sanity-check exact coverage against assets/catalog/cables_optics.json
    if CATALOG_PATH.exists():
        cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        cat_keys = {e["catalog_key"] for e in cat}
        spec_keys = {s["catalog_key"] for s in ASSET_SPECS}
        missing = cat_keys - spec_keys
        extra = spec_keys - cat_keys
        if missing or extra:
            raise RuntimeError(f"Catalog mismatch! missing={sorted(missing)} extra={sorted(extra)}")
        assert len(ASSET_SPECS) == len(cat), f"Expected {len(cat)} specs, got {len(ASSET_SPECS)}"

    only = {x.strip() for x in args.only.split(",") if x.strip()}
    selected = [s for s in ASSET_SPECS if not only or s["asset_key"] in only]
    if not selected:
        raise SystemExit(f"No specs matched --only={args.only}")

    results = []
    for spec in selected:
        results.append(build_one(spec, skip_thumbs=args.skip_thumbs))

    if args.preview_dir:
        pdir = Path(args.preview_dir)
        _render_showcase_sheet(
            pdir / "cables_copper_fiber_showcase.png",
            ["cable_cat6_rj45", "cable_cat6a_rj45", "cable_lc_lc_os2", "cable_lc_lc_om3",
             "cable_lc_lc_om4", "cable_lc_sc", "cable_mpo12_mpo12", "cable_mpo16_mpo16"],
            "Copper & Fiber",
        )
        _render_showcase_sheet(
            pdir / "cables_dac_aoc_breakout_showcase.png",
            ["cable_10g_sfp_dac", "cable_10g_sfp_aoc", "cable_100g_qsfp28_dac", "cable_400g_qsfp_dd_aoc",
             "cable_800g_osfp", "cable_100g_qsfp28_4x25g_sfp28", "cable_400g_qsfp_dd_4x100g_qsfp28"],
            "DAC/AOC & Breakout",
        )
        _render_showcase_sheet(
            pdir / "optics_power_showcase.png",
            ["optic_1g_sfp", "optic_10g_sfp_plus", "optic_100g_qsfp28", "optic_400g_qsfp_dd",
             "optic_800g_osfp", "pwr_c13_c14", "pwr_c19_c20", "pwr_gb_3prong_c13"],
            "Optics & Power",
        )

    print(f"Done: built {len(results)} / {len(ASSET_SPECS)} cables & optics assets.")


if __name__ == "__main__":
    main()
