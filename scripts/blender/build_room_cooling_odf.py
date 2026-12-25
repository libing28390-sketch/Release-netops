"""Build Phase 4 room cooling (CRAC perimeter vs InRow) & modular ODF cabinets (v3.1).

Covers all 14 room facility assets from docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §9.1:
  Perimeter CRAC (mountReference="floor", airflowDirection="downflow", HINGE_DOOR_L/R,
                  FAN_MOD_01..02_ANCHOR, ROT_FAN_01..02, louvers, HMI_SCREEN_MAIN, BADGE_PLATE_BRAND):
    1. room_crac_perimeter_vertiv      (Vertiv Liebert PEX)
    2. room_crac_perimeter_huawei      (Huawei NetCol8000-A)
    3. room_crac_perimeter_schneider   (Schneider Uniflair)
    4. room_crac_perimeter_envicool    (Envicool)
    5. room_crac_perimeter_generic     (Generic unbranded)
  InRow Cooling (mountReference="floor", airflowDirection="front_to_back", 300mm narrow deep cabinet,
                 perforated front/rear, FAN_MOD_01..03_ANCHOR, ROT_FAN_01..03, narrow HMI_SCREEN_MAIN):
    6. room_crac_inrow_vertiv          (Vertiv Liebert CRV)
    7. room_crac_inrow_huawei          (Huawei NetCol5000-A/C)
    8. room_crac_inrow_schneider       (Schneider InRow)
    9. room_crac_inrow_envicool        (Envicool InRow)
   10. room_crac_inrow_generic         (Generic unbranded)
  Modular ODF Fiber Cabinets (mountReference="floor", airflowDirection="none", tempered glass HINGE_DOOR_FRONT,
                              ODF_TRAY_01..12_ANCHOR + DRAWER_ODF_TRAY_01..12, side fiber bend-radius rings):
   11. room_odf_huawei                 (Huawei ODF)
   12. room_odf_fiberhome              (FiberHome ODF)
   13. room_odf_commscope              (CommScope ODF)
   14. room_odf_generic                (Generic unbranded)

All assets:
  - +Y up, +Z front (export_yup=True)
  - Bottom Y = 0.000m, X/Z centered
  - Zero read_factory_settings() calls
  - Compact 512px WebP textures (quality=74), <=6 static mats, <=1 LED mat, <=8,000 tris LOD0
  - Cycles CPU studio thumbnails (_front.webp, _rear.webp, _thumb.webp)
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

ASSET_VERSION = "3.1.0"
WEBP_QUALITY = 74
TMP_TEX_DIR = C.REPO_ROOT / "assets" / "source" / "textures" / "room_cooling_odf"
FONT_5X7: dict[str, list[str]] = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01111", "10000", "10000", "10111", "10001", "10001", "01111"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10011", "10101", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00110", "01000", "10000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["01110", "10000", "11110", "10001", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    "%": ["11001", "11010", "00100", "00100", "01011", "10011", "00000"],
    ":": ["00000", "01100", "01100", "00000", "01100", "01100", "00000"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}


def _srgb_to_lin(rgb: tuple[float, float, float]) -> tuple[float, float, float, float]:
    out = []
    for c in rgb:
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (out[0], out[1], out[2], 1.0)


def _draw_text(canvas: np.ndarray, text: str, x0: int, y0: int, scale: int, color: tuple[float, float, float]) -> None:
    h, w, _ = canvas.shape
    cx = x0
    for ch in text.upper():
        glyph = FONT_5X7.get(ch, FONT_5X7[" "])
        for ry, row in enumerate(glyph):
            for rx, bit in enumerate(row):
                if bit == "1":
                    py0 = max(0, y0 + ry * scale)
                    py1 = min(h, py0 + scale)
                    px0 = max(0, cx + rx * scale)
                    px1 = min(w, px0 + scale)
                    if py1 > py0 and px1 > px0:
                        canvas[py0:py1, px0:px1, :3] = color
        cx += 6 * scale


def _new_packed_image(name: str, rgba_arr: np.ndarray, colorspace: str = "sRGB") -> bpy.types.Image:
    """Write a top-down float RGBA numpy array to PNG on disk, reload, and pack cleanly into Blender 5.3."""
    TMP_TEX_DIR.mkdir(parents=True, exist_ok=True)
    path = TMP_TEX_DIR / f"{name}.png"
    h, w, _ = rgba_arr.shape
    tmp_name = f"__TMP_{name}"
    if tmp_name in bpy.data.images:
        bpy.data.images.remove(bpy.data.images[tmp_name])
    tmp_img = bpy.data.images.new(name=tmp_name, width=w, height=h, alpha=True, float_buffer=False)
    # Blender stores pixels bottom-to-top
    flipped = np.flipud(np.clip(rgba_arr, 0.0, 1.0)).astype(np.float32)
    tmp_img.pixels.foreach_set(flipped.ravel())
    tmp_img.filepath_raw = str(path)
    tmp_img.file_format = "PNG"
    tmp_img.save()
    bpy.data.images.remove(tmp_img)

    if name in bpy.data.images:
        bpy.data.images.remove(bpy.data.images[name])
    img = bpy.data.images.load(str(path), check_existing=False)
    img.name = name
    img.colorspace_settings.name = colorspace
    img.pack()
    return img


def make_powdercoat_pbr(
    mat_name: str,
    base_rgb: tuple[float, float, float],
    metallic: float = 0.22,
    roughness: float = 0.44,
    size: int = 256,
) -> bpy.types.Material:
    """Compact procedural powder-coated steel PBR (BaseColor + ORM + Normal embedded as WebP)."""
    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    rng = np.random.default_rng(abs(hash(mat_name)) % (2**31))
    noise = rng.normal(0.0, 0.018, (size, size)).astype(np.float32)
    # Subtle micro-grain smoothing
    noise = (noise + np.roll(noise, 1, 0) + np.roll(noise, 1, 1) + np.roll(noise, -1, 0)) * 0.25

    # Base Color (sRGB clamped to readable luma range)
    col = np.ones((size, size, 4), dtype=np.float32)
    for i in range(3):
        col[:, :, i] = np.clip(base_rgb[i] + noise * 0.65, 0.12, 0.85)
    # Subtle panel vignette edge AO
    yy, xx = np.mgrid[0:size, 0:size]
    edge = np.minimum(np.minimum(xx, size - 1 - xx), np.minimum(yy, size - 1 - yy)) / float(size * 0.12)
    ao = np.clip(0.88 + 0.12 * np.clip(edge, 0.0, 1.0), 0.82, 1.0)
    col[:, :, :3] *= ao[:, :, None]

    # ORM (R=AO, G=Roughness, B=Metallic)
    orm = np.ones((size, size, 4), dtype=np.float32)
    orm[:, :, 0] = ao
    orm[:, :, 1] = np.clip(roughness + noise * 1.4, 0.26, 0.88)
    orm[:, :, 2] = np.clip(metallic, 0.0, 1.0)

    # Normal map (subtle orange-peel powdercoat)
    gx = np.roll(noise, -1, 1) - np.roll(noise, 1, 1)
    gy = np.roll(noise, -1, 0) - np.roll(noise, 1, 0)
    nrm = np.ones((size, size, 4), dtype=np.float32)
    nrm[:, :, 0] = np.clip(0.5 + gx * 3.0, 0.3, 0.7)
    nrm[:, :, 1] = np.clip(0.5 + gy * 3.0, 0.3, 0.7)
    nrm[:, :, 2] = 0.98

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    t_col = nt.nodes.new("ShaderNodeTexImage")
    t_col.image = _new_packed_image(f"IMG_{mat_name}_COL", col, "sRGB")
    nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

    t_orm = nt.nodes.new("ShaderNodeTexImage")
    t_orm.image = _new_packed_image(f"IMG_{mat_name}_ORM", orm, "Non-Color")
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

    t_nrm = nt.nodes.new("ShaderNodeTexImage")
    t_nrm.image = _new_packed_image(f"IMG_{mat_name}_NRM", nrm, "Non-Color")
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.inputs["Strength"].default_value = 0.22
    nt.links.new(t_nrm.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_perf_grille_pbr(
    mat_name: str,
    steel_rgb: tuple[float, float, float],
    hole_rgb: tuple[float, float, float] = (0.04, 0.05, 0.07),
    cols: int = 16,
    rows: int = 28,
    size: int = 512,
) -> bpy.types.Material:
    """Opaque 512px perforated hex/round grille PBR texture (zero alpha-sorting overhead, compact WebP)."""
    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    cell_w = size / float(cols)
    cell_h = size / float(rows)
    row_idx = np.floor(yy / cell_h)
    offset = (row_idx % 2) * (cell_w * 0.5)
    lx = ((xx + offset) % cell_w) / cell_w - 0.5
    ly = (yy % cell_h) / cell_h - 0.5
    dist = np.sqrt((lx * 1.0) ** 2 + (ly * 1.05) ** 2)
    hole = dist < 0.34
    bevel = (dist >= 0.34) & (dist < 0.42)

    col = np.ones((size, size, 4), dtype=np.float32)
    for i in range(3):
        c = np.full((size, size), steel_rgb[i], dtype=np.float32)
        c[bevel] *= 1.15
        c[hole] = hole_rgb[i]
        col[:, :, i] = np.clip(c, 0.02, 0.90)

    # Normal rim around perforations
    dx = lx * bevel.astype(np.float32) * 0.9
    dy = ly * bevel.astype(np.float32) * 0.9
    nrm = np.ones((size, size, 4), dtype=np.float32)
    nrm[:, :, 0] = np.clip(0.5 + dx, 0.1, 0.9)
    nrm[:, :, 1] = np.clip(0.5 + dy, 0.1, 0.9)
    nrm[:, :, 2] = 0.95

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Metallic"].default_value = 0.45
    bsdf.inputs["Roughness"].default_value = 0.48
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    t_col = nt.nodes.new("ShaderNodeTexImage")
    t_col.image = _new_packed_image(f"IMG_{mat_name}_COL", col, "sRGB")
    nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

    t_nrm = nt.nodes.new("ShaderNodeTexImage")
    t_nrm.image = _new_packed_image(f"IMG_{mat_name}_NRM", nrm, "Non-Color")
    nm = nt.nodes.new("ShaderNodeNormalMap")
    nm.inputs["Strength"].default_value = 0.55
    nt.links.new(t_nrm.outputs["Color"], nm.inputs["Color"])
    nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_hmi_material(
    mat_name: str,
    title: str,
    accent_rgb: tuple[float, float, float],
    portrait: bool = False,
) -> bpy.types.Material:
    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    w, h = (256, 384) if portrait else (512, 320)
    canvas = np.ones((h, w, 4), dtype=np.float32)
    canvas[:, :, :3] = (0.04, 0.08, 0.12)
    # Header bar
    hdr_h = int(h * 0.16)
    canvas[:hdr_h, :, :3] = accent_rgb
    # Outer UI border
    canvas[:3, :, :3] = (0.35, 0.45, 0.55)
    canvas[-3:, :, :3] = (0.35, 0.45, 0.55)
    canvas[:, :3, :3] = (0.35, 0.45, 0.55)
    canvas[:, -3:, :3] = (0.35, 0.45, 0.55)
    _draw_text(canvas, title[:10], 14, int(hdr_h * 0.25), 2 if portrait else 3, (0.94, 0.96, 0.98))

    if portrait:
        _draw_text(canvas, "21.8C", 24, 96, 5, (0.28, 0.88, 0.72))
        _draw_text(canvas, "RH 48%", 24, 160, 4, (0.38, 0.76, 0.95))
        _draw_text(canvas, "FAN 65%", 24, 214, 3, (0.90, 0.92, 0.96))
        # Status bars
        for idx, frac in enumerate((0.68, 0.52, 0.74)):
            by = 266 + idx * 28
            canvas[by:by + 16, 20:w - 20, :3] = (0.14, 0.20, 0.26)
            canvas[by:by + 16, 20:20 + int((w - 40) * frac), :3] = accent_rgb
    else:
        _draw_text(canvas, "SUP 21.8", 22, 82, 4, (0.26, 0.90, 0.70))
        _draw_text(canvas, "RET 29.4", 22, 134, 4, (0.96, 0.62, 0.24))
        _draw_text(canvas, "RH 48%  OK", 22, 192, 3, (0.42, 0.78, 0.96))
        # Airflow bars
        for idx, frac in enumerate((0.72, 0.64)):
            by = 246 + idx * 26
            canvas[by:by + 16, 22:w - 22, :3] = (0.14, 0.20, 0.26)
            canvas[by:by + 16, 22:22 + int((w - 44) * frac), :3] = accent_rgb
        # Mini trend sparkline box on right
        canvas[76:180, 320:w - 24, :3] = (0.07, 0.13, 0.19)
        for sx in range(328, w - 32, 6):
            sy = 128 + int(22 * math.sin(sx * 0.08))
            canvas[sy - 2:sy + 2, sx:sx + 5, :3] = (0.26, 0.90, 0.70)

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.28
    bsdf.inputs["Metallic"].default_value = 0.08
    img = _new_packed_image(f"IMG_{mat_name}", canvas, "sRGB")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 0.55
    return mat


def make_badge_material(
    mat_name: str,
    label: str,
    bg_rgb: tuple[float, float, float],
    fg_rgb: tuple[float, float, float],
    accent_rgb: tuple[float, float, float],
) -> bpy.types.Material:
    if mat_name in bpy.data.materials:
        return bpy.data.materials[mat_name]
    w, h = 512, 128
    canvas = np.ones((h, w, 4), dtype=np.float32)
    canvas[:, :, :3] = bg_rgb
    canvas[:8, :, :3] = accent_rgb
    canvas[-8:, :, :3] = accent_rgb
    canvas[:, :12, :3] = accent_rgb
    scale = 6 if len(label) <= 10 else 5 if len(label) <= 14 else 4
    text_w = len(label) * 6 * scale - scale
    tx = max(24, (w - text_w) // 2)
    ty = (h - 7 * scale) // 2
    _draw_text(canvas, label, tx, ty, scale, fg_rgb)

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.36
    bsdf.inputs["Metallic"].default_value = 0.25
    img = _new_packed_image(f"IMG_{mat_name}", canvas, "sRGB")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    return mat


def make_glass_material(name: str = "MAT_GLASS_ODF", tint: tuple[float, float, float] = (0.62, 0.78, 0.88)) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*tint, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.06
    bsdf.inputs["Roughness"].default_value = 0.12
    bsdf.inputs["Alpha"].default_value = 0.18
    if hasattr(mat, "blend_method"):
        try:
            mat.blend_method = "BLEND"
        except Exception:
            pass
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    return mat


def add_beveled_bm_obj(
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material,
    parent: bpy.types.Object | None,
    bevel: float = 0.002,
    uv_scale: float = 2.0,
) -> bpy.types.Object:
    return C._finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=1,
                              weighted_normal=False, uv_scale=uv_scale)


def add_louvers_bm(
    bm: bmesh.types.BMesh,
    cx: float, cy: float, cz: float,
    w: float, h: float, d: float,
    slats: int,
    tilt_deg: float = 24.0,
) -> None:
    """Append real 3D angled ventilation louvers inside a recessed frame."""
    step = h / max(slats, 1)
    slat_d = max(0.012, d * 0.85)
    slat_t = max(0.0035, step * 0.16)
    for i in range(slats):
        ly = cy - h * 0.5 + (i + 0.5) * step
        pos = C.bl_pos(cx, ly, cz)
        mat = (
            Matrix.Translation(pos)
            @ Matrix.Rotation(math.radians(tilt_deg), 4, "X")
            @ Matrix.Diagonal((w, slat_d, slat_t, 1.0))
        )
        bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def add_compact_fan(
    name_prefix: str,
    gx: float, gy: float, gz: float,
    radius: float,
    mat_blade: bpy.types.Material,
    mat_guard: bpy.types.Material,
    parent: bpy.types.Object,
    blades: int = 7,
) -> bpy.types.Object:
    """Low-poly authentic axial fan with ROT_FAN_* pivot + hub + octagonal wire guard."""
    rot_empty = bpy.data.objects.new(name_prefix, None)
    rot_empty.empty_display_type = "ARROWS"
    rot_empty.empty_display_size = radius * 0.4
    rot_empty.parent = parent
    rot_empty.location = C.bl_pos(gx, gy, gz)
    bpy.context.scene.collection.objects.link(rot_empty)

    bm = bmesh.new()
    for i in range(blades):
        ang = i * math.tau / blades
        bmat = (
            Matrix.Rotation(ang, 4, "Z")
            @ Matrix.Translation((radius * 0.54, 0.0, 0.0))
            @ Matrix.Rotation(math.radians(26), 4, "X")
            @ Matrix.Diagonal((radius * 0.72, radius * 0.28, max(0.002, radius * 0.03), 1.0))
        )
        bmesh.ops.create_cube(bm, size=1.0, matrix=bmat)
    bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=12,
                          radius1=radius * 0.24, radius2=radius * 0.20, depth=max(0.010, radius * 0.16))
    bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    add_beveled_bm_obj(f"GEO_{name_prefix}_ROTOR", bm, mat_blade, rot_empty, bevel=0.0, uv_scale=6.0)

    # Lightweight 2-ring + crosshair guard
    bm_g = bmesh.new()
    for rfrac in (0.55, 0.96):
        r = radius * rfrac
        segs = 10
        thick = max(0.002, radius * 0.025)
        for k in range(segs):
            a0 = k * math.tau / segs
            a1 = (k + 1) * math.tau / segs
            mx, my = math.cos((a0 + a1) * 0.5) * r, math.sin((a0 + a1) * 0.5) * r
            seg_len = 2.0 * r * math.sin(math.pi / segs)
            sm = (
                Matrix.Translation((mx, my, -max(0.010, radius * 0.14)))
                @ Matrix.Rotation((a0 + a1) * 0.5 + math.pi * 0.5, 4, "Z")
                @ Matrix.Diagonal((seg_len, thick, thick, 1.0))
            )
            bmesh.ops.create_cube(bm_g, size=1.0, matrix=sm)
    for ang in (0.0, math.pi * 0.5):
        cm = (
            Matrix.Translation((0.0, 0.0, -max(0.011, radius * 0.15)))
            @ Matrix.Rotation(ang, 4, "Z")
            @ Matrix.Diagonal((radius * 2.0, max(0.0025, radius * 0.03), max(0.0025, radius * 0.03), 1.0))
        )
        bmesh.ops.create_cube(bm_g, size=1.0, matrix=cm)
    bmesh.ops.rotate(bm_g, verts=bm_g.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    g_obj = add_beveled_bm_obj(f"GEO_{name_prefix}_GUARD", bm_g, mat_guard, parent, bevel=0.0, uv_scale=6.0)
    g_obj.location = C.bl_pos(gx, gy, gz)
    return rot_empty


def add_hinge_door(
    name: str,
    hinge_gx: float, hinge_gy: float, hinge_gz: float,
    parent: bpy.types.Object,
) -> bpy.types.Object:
    hinge = bpy.data.objects.new(name, None)
    hinge.empty_display_type = "ARROWS"
    hinge.empty_display_size = 0.06
    hinge.parent = parent
    hinge.location = C.bl_pos(hinge_gx, hinge_gy, hinge_gz)
    bpy.context.scene.collection.objects.link(hinge)
    return hinge


def _local_box_bm(bm: bmesh.types.BMesh, w: float, h: float, d: float,
                  lx: float, ly: float, lz: float) -> None:
    """Append a box in glTF local coordinates relative to a parent Empty."""
    pos = C.bl_pos(lx, ly, lz)
    bx, by, bz = C.bl_box_dims(w, h, d)
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation(pos) @ Matrix.Diagonal((bx, by, bz, 1.0)))


def _add_local_quad(
    name: str, w: float, h: float, lx: float, ly: float, lz: float,
    mat: bpy.types.Material, parent: bpy.types.Object,
) -> bpy.types.Object:
    return C.add_quad_label(name, w, h, lx, ly, lz, mat, parent=parent, facing="+Z")


def export_compact_glb(rel_name: str, quality: int = WEBP_QUALITY) -> tuple[list[Path], list[float], list[float], list[float]]:
    """Export uncompressed glTF 2.0 binary (.glb) with WebP quality=74 to both build/glb and public/assets/3d."""
    root = bpy.data.objects["NEXORA_ASSET_ROOT"]
    C.batch_apply_all_modifiers_and_transforms(root)
    mn, mx, exact_dims = C.compute_gltf_bbox(root)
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


def export_lod_proxy(
    asset_key: str,
    tier: str,
    dims: tuple[float, float, float],
    center: tuple[float, float, float],
    shell_rgb: tuple[float, float, float],
    accent_rgb: tuple[float, float, float],
    base_extras: dict[str, Any],
) -> None:
    """Export exact-bbox LOD1 (<=2 mats, <=3000 tris) and LOD2 (1 mat, <=300 tris)."""
    C.clear_scene()
    root = C.create_root()
    w, h, d = dims
    cx, cy, cz = center
    mat_shell = C.make_solid_pbr(f"MAT_{tier}_SHELL", _srgb_to_lin(shell_rgb), metallic=0.25, roughness=0.45)
    bm = bmesh.new()
    C.add_box_to_bm(bm, w, h, d, cx, cy, cz)
    add_beveled_bm_obj(f"GEO_{tier}_SHELL", bm, mat_shell, root, bevel=0.0, uv_scale=1.5)

    if tier == "LOD1":
        # Add subtle recessed accent header + bottom plinth band in 2nd mat (still inside exact bbox!)
        mat_acc = C.make_solid_pbr(f"MAT_{tier}_ACC", _srgb_to_lin(accent_rgb), metallic=0.22, roughness=0.38)
        bm_a = bmesh.new()
        C.add_box_to_bm(bm_a, w * 0.92, h * 0.06, 0.004, cx, cy + h * 0.42, cz + d * 0.5 - 0.002)
        C.add_box_to_bm(bm_a, w * 0.96, h * 0.05, 0.004, cx, cy - h * 0.46, cz + d * 0.5 - 0.002)
        add_beveled_bm_obj(f"GEO_{tier}_ACCENT", bm_a, mat_acc, root, bevel=0.0, uv_scale=2.0)

    extras = dict(base_extras)
    extras["lodTier"] = tier
    extras["dimensionsM"] = list(dims)
    C.set_scene_extras(extras)
    sub = "lod1" if tier == "LOD1" else "lod2"
    export_compact_glb(f"{sub}/{asset_key}.glb", quality=72)


def render_thumbnails_webp(asset_key: str, center_gltf: tuple[float, float, float], dims_m: tuple[float, float, float]) -> None:
    """Render Cycles CPU _front.webp, _rear.webp, and 512x512 _thumb.webp directly to public/assets/3d/thumbnails/."""
    C.THUMB_DIR.mkdir(parents=True, exist_ok=True)
    w, h, d = dims_m
    cx, cy, cz = center_gltf
    span = max(w, h, d)

    def _configure_webp(width: int, height: int, transparent: bool, samples: int = 8) -> None:
        C.setup_studio_render(width, height, samples=samples, transparent=transparent,
                              bg_rgb=(0.14, 0.17, 0.21))
        scene = bpy.context.scene
        scene.view_settings.exposure = 0.20
        scene.render.image_settings.file_format = "WEBP"
        scene.render.image_settings.quality = WEBP_QUALITY
        scene.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
        C.add_three_point_lights(center_gltf, max(0.85, span * 1.1))

    # Front & rear orthographic transparent views (compact proportional size)
    aspect = h / max(w, 0.25)
    if aspect > 2.2:
        fw, fh = 256, 512
    else:
        fw, fh = 420, max(320, min(512, int(420 * aspect)))
    ortho_s = max(h * 1.12, w * 1.12 * (fh / fw))
    _configure_webp(fw, fh, transparent=True, samples=8)
    C.render_view(C.THUMB_DIR / f"{asset_key}_front.webp", (cx, cy, cz + d * 1.6 + 1.8), center_gltf, ortho_scale=ortho_s)
    C.render_view(C.THUMB_DIR / f"{asset_key}_rear.webp", (cx, cy, cz - d * 1.6 - 1.8), center_gltf, ortho_scale=ortho_s)

    # 512x512 45-deg hero thumbnail
    _configure_webp(512, 512, transparent=False, samples=16)
    dist = max(2.2, span * 2.05)
    C.render_view(
        C.THUMB_DIR / f"{asset_key}_thumb.webp",
        (cx + dist * 0.56, cy + dist * 0.22, cz + dist * 0.80),
        (cx, cy - h * 0.02, cz),
        lens=46.0,
    )


# ---------------------------------------------------------------------------
# 1. Perimeter CRAC Builder (5 distinct vendor styles)
# ---------------------------------------------------------------------------

CRAC_PERIMETER_SPECS: list[dict[str, Any]] = [
    {
        "asset_key": "room_crac_perimeter_vertiv",
        "vendor": "vertiv",
        "family": "Liebert PEX",
        "brand_label": "VERTIV",
        "dims": (1.75, 2.02, 0.89),
        "body_rgb": (0.24, 0.27, 0.31),
        "dark_rgb": (0.14, 0.16, 0.19),
        "accent_rgb": (0.86, 0.36, 0.07),
        "badge_bg": (0.15, 0.17, 0.20),
        "badge_fg": (0.94, 0.96, 0.98),
        "dim_status": "pending_verification",
        "style": "vertiv",
    },
    {
        "asset_key": "room_crac_perimeter_huawei",
        "vendor": "huawei",
        "family": "NetCol8000-A",
        "brand_label": "HUAWEI",
        "dims": (1.50, 2.05, 0.85),
        "body_rgb": (0.72, 0.75, 0.79),
        "dark_rgb": (0.18, 0.21, 0.25),
        "accent_rgb": (0.74, 0.11, 0.16),
        "badge_bg": (0.17, 0.19, 0.23),
        "badge_fg": (0.95, 0.96, 0.98),
        "dim_status": "pending_verification",
        "style": "huawei",
    },
    {
        "asset_key": "room_crac_perimeter_schneider",
        "vendor": "schneider",
        "family": "Uniflair",
        "brand_label": "SCHNEIDER",
        "dims": (1.65, 2.00, 0.88),
        "body_rgb": (0.29, 0.33, 0.38),
        "dark_rgb": (0.15, 0.18, 0.21),
        "accent_rgb": (0.09, 0.58, 0.29),
        "badge_bg": (0.14, 0.18, 0.16),
        "badge_fg": (0.94, 0.97, 0.95),
        "dim_status": "pending_verification",
        "style": "schneider",
    },
    {
        "asset_key": "room_crac_perimeter_envicool",
        "vendor": "envicool",
        "family": "CyberMate",
        "brand_label": "ENVICOOL",
        "dims": (1.60, 2.00, 0.86),
        "body_rgb": (0.68, 0.72, 0.76),
        "dark_rgb": (0.15, 0.23, 0.34),
        "accent_rgb": (0.12, 0.42, 0.74),
        "badge_bg": (0.12, 0.26, 0.46),
        "badge_fg": (0.94, 0.97, 1.00),
        "dim_status": "pending_verification",
        "style": "envicool",
    },
    {
        "asset_key": "room_crac_perimeter_generic",
        "vendor": "generic",
        "family": "CRAC Perimeter",
        "brand_label": "CRAC UNIT",
        "dims": (1.60, 2.00, 0.85),
        "body_rgb": (0.42, 0.46, 0.50),
        "dark_rgb": (0.18, 0.21, 0.24),
        "accent_rgb": (0.26, 0.34, 0.42),
        "badge_bg": (0.20, 0.23, 0.27),
        "badge_fg": (0.86, 0.89, 0.92),
        "dim_status": "generic_standard",
        "style": "generic",
    },
]


def build_crac_perimeter(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    C.clear_scene()
    root = C.create_root()
    key = spec["asset_key"]
    w, h, d = spec["dims"]
    style = spec["style"]
    hz = d * 0.5
    plinth_h = 0.085
    door_t = 0.026
    body_d = d - door_t

    mat_body = make_powdercoat_pbr(f"MAT_{key}_BODY", spec["body_rgb"], metallic=0.22, roughness=0.44)
    mat_dark = C.make_solid_pbr(f"MAT_{key}_DARK", _srgb_to_lin(spec["dark_rgb"]), metallic=0.32, roughness=0.42)
    mat_acc = C.make_solid_pbr(f"MAT_{key}_ACC", _srgb_to_lin(spec["accent_rgb"]), metallic=0.28, roughness=0.36)
    mat_grille = make_perf_grille_pbr(f"MAT_{key}_GRILLE", spec["dark_rgb"], (0.04, 0.05, 0.07), cols=18, rows=12)
    mat_hmi = make_hmi_material(f"MAT_{key}_HMI", spec["brand_label"], spec["accent_rgb"], portrait=False)
    mat_badge = make_badge_material(f"MAT_{key}_BADGE", spec["brand_label"], spec["badge_bg"], spec["badge_fg"], spec["accent_rgb"])
    mat_led = C.make_solid_pbr("MAT_LED_STATUS_OFF", _srgb_to_lin((0.15, 0.22, 0.28)), metallic=0.10, roughness=0.24)

    # 1. Static cabinet shell (recessed behind double doors, floor-aligned at Y=0.000m)
    bm_body = bmesh.new()
    # Main cabinet box pushed back slightly so front doors sit flush at +hz
    C.add_box_to_bm(bm_body, w, h - plinth_h, body_d, 0.0, plinth_h + (h - plinth_h) * 0.5, -door_t * 0.5)
    # Top return air duct flange collar (subtle architectural cap inside overall height)
    if style == "huawei":
        C.add_box_to_bm(bm_body, w * 0.98, 0.04, body_d * 0.96, 0.0, h - 0.02, -door_t * 0.5)
    add_beveled_bm_obj("GEO_CABINET_SHELL", bm_body, mat_body, root, bevel=0.004, uv_scale=1.2)

    # 2. Structural dark plinth, top louver plenum fascia, internal fan divider, rear service panels
    bm_dark = bmesh.new()
    C.add_box_to_bm(bm_dark, w - 0.02, plinth_h, d - 0.02, 0.0, plinth_h * 0.5, 0.0)
    # Side intake/exhaust service vents (rear)
    for sx in (-1, 1):
        C.add_box_to_bm(bm_dark, w * 0.40, h * 0.28, 0.012, sx * w * 0.24, h * 0.72, -hz + 0.005)
        C.add_box_to_bm(bm_dark, w * 0.40, h * 0.24, 0.012, sx * w * 0.24, h * 0.24, -hz + 0.005)
    # Upper recessed front plenum surround (behind louvers)
    C.add_box_to_bm(bm_dark, w - 0.08, 0.34, 0.018, 0.0, h - 0.23, hz - door_t - 0.008)
    # Center vertical mullion between double doors
    C.add_box_to_bm(bm_dark, 0.028, h - plinth_h - 0.04, 0.022, 0.0, plinth_h + (h - plinth_h) * 0.5, hz - door_t)
    # Rear chilled-water/refrigerant pipe stub collars (bottom-left rear)
    for i in range(2):
        C.add_box_to_bm(bm_dark, 0.055, 0.16, 0.055, -w * 0.34 + i * 0.11, plinth_h + 0.14, -hz + 0.02)
    add_beveled_bm_obj("GEO_CABINET_TRIM_DARK", bm_dark, mat_dark, root, bevel=0.002, uv_scale=2.0)

    # 3. Vendor-distinct accent trim & header fascia
    bm_acc = bmesh.new()
    if style == "vertiv":
        # Bold vertical center seam bar + orange corner caps
        C.add_box_to_bm(bm_acc, 0.022, h - plinth_h - 0.08, 0.012, 0.0, plinth_h + (h - plinth_h) * 0.5, hz - 0.004)
        for sx in (-1, 1):
            C.add_box_to_bm(bm_acc, 0.024, 0.22, 0.016, sx * (w * 0.5 - 0.012), h - 0.16, hz - 0.008)
    elif style == "huawei":
        # Full-width horizontal red header stripe + side wing tick
        C.add_box_to_bm(bm_acc, w - 0.04, 0.024, 0.014, 0.0, h - 0.055, hz - 0.004)
        C.add_box_to_bm(bm_acc, 0.14, 0.014, 0.014, -w * 0.34, h - 0.09, hz - 0.004)
    elif style == "schneider":
        # Full-height emerald edge pinstripe + top crown bar
        for sx in (-1, 1):
            C.add_box_to_bm(bm_acc, 0.018, h - plinth_h - 0.06, 0.010, sx * (w * 0.5 - 0.022), plinth_h + (h - plinth_h) * 0.5, hz - 0.003)
        C.add_box_to_bm(bm_acc, w * 0.38, 0.022, 0.012, w * 0.24, h - 0.06, hz - 0.003)
    elif style == "envicool":
        # Blue framed upper return band + mid horizontal divider bar
        C.add_box_to_bm(bm_acc, w - 0.06, 0.028, 0.012, 0.0, h - 0.42, hz - 0.003)
        C.add_box_to_bm(bm_acc, w - 0.06, 0.022, 0.012, 0.0, h - 0.045, hz - 0.003)
    else:
        # Generic restrained dark-slate center trim strip
        C.add_box_to_bm(bm_acc, w - 0.12, 0.016, 0.008, 0.0, h - 0.05, hz - 0.003)
    add_beveled_bm_obj("GEO_VENDOR_ACCENT", bm_acc, mat_acc, root, bevel=0.001, uv_scale=2.0)

    # 4. Double Hinged Front Doors (HINGE_DOOR_L / HINGE_DOOR_R at real outer hinges!)
    door_w = (w - 0.048) * 0.5
    door_h = h - plinth_h - 0.06
    door_cy = plinth_h + 0.03 + door_h * 0.5
    hinge_l = add_hinge_door("HINGE_DOOR_L", -w * 0.5 + 0.014, door_cy, hz - door_t * 0.5, root)
    hinge_r = add_hinge_door("HINGE_DOOR_R", +w * 0.5 - 0.014, door_cy, hz - door_t * 0.5, root)

    for side, hinge in (("L", hinge_l), ("R", hinge_r)):
        sgn = 1.0 if side == "L" else -1.0
        lx_center = sgn * (door_w * 0.5 + 0.004)
        bm_d = bmesh.new()
        _local_box_bm(bm_d, door_w, door_h, door_t - 0.004, lx_center, 0.0, 0.0)
        add_beveled_bm_obj(f"GEO_DOOR_{side}_PANEL", bm_d, mat_body, hinge, bevel=0.003, uv_scale=1.2)

        # Louver banks & tubular handle on door
        bm_lv = bmesh.new()
        louver_w = door_w * 0.78
        if style == "huawei":
            # 3 horizontal louver tiers
            for ly_off, slats in ((0.44, 5), (-0.18, 4), (-0.56, 4)):
                add_louvers_bm(bm_lv, lx_center, ly_off, door_t * 0.15, louver_w, 0.24, 0.016, slats, 22.0)
        elif style == "schneider":
            # Stacked vertical-offset filter door louvers
            add_louvers_bm(bm_lv, lx_center, 0.52, door_t * 0.15, louver_w, 0.30, 0.016, 6, 26.0)
            if side == "L":
                add_louvers_bm(bm_lv, lx_center, -0.34, door_t * 0.15, louver_w, 0.56, 0.016, 10, 22.0)
            else:
                add_louvers_bm(bm_lv, lx_center, -0.46, door_t * 0.15, louver_w, 0.30, 0.016, 6, 22.0)
        elif style == "envicool":
            add_louvers_bm(bm_lv, lx_center, 0.54, door_t * 0.15, louver_w, 0.28, 0.016, 6, 24.0)
            add_louvers_bm(bm_lv, lx_center, -0.42, door_t * 0.15, louver_w, 0.42, 0.016, 8, 24.0)
        else:
            # Vertiv / Generic upper return + lower supply banks
            add_louvers_bm(bm_lv, lx_center, 0.50, door_t * 0.15, louver_w, 0.32, 0.016, 6, 25.0)
            add_louvers_bm(bm_lv, lx_center, -0.48, door_t * 0.15, louver_w, 0.36, 0.016, 7, 25.0)
        # Flush vertical door latch handle near inner edge
        handle_x = sgn * (door_w - 0.055)
        _local_box_bm(bm_lv, 0.022, 0.14, 0.012, handle_x, 0.02, door_t * 0.5 - 0.002)
        add_beveled_bm_obj(f"GEO_DOOR_{side}_LOUVERS", bm_lv, mat_dark, hinge, bevel=0.001, uv_scale=2.0)

        # Perforated backing behind louver face for realism
        bm_gr = bmesh.new()
        _local_box_bm(bm_gr, louver_w + 0.01, 0.30, 0.006, lx_center, 0.50, door_t * 0.08)
        _local_box_bm(bm_gr, louver_w + 0.01, 0.32, 0.006, lx_center, -0.48, door_t * 0.08)
        add_beveled_bm_obj(f"GEO_DOOR_{side}_GRILLE", bm_gr, mat_grille, hinge, bevel=0.0, uv_scale=3.0)

    # 5. HMI Screen & Brand Badge mounted on right door (or left for Envicool)
    hmi_hinge = hinge_l if style == "envicool" else hinge_r
    hmi_lx = (door_w * 0.5 + 0.004) if style == "envicool" else -(door_w * 0.5 + 0.004)
    _add_local_quad("HMI_SCREEN_MAIN", 0.25, 0.155, hmi_lx, 0.14, door_t * 0.5 + 0.001, mat_hmi, hmi_hinge)
    badge_hinge = hinge_r if style == "envicool" else hinge_l
    badge_lx = -(door_w * 0.5 + 0.004) if style == "envicool" else (door_w * 0.5 + 0.004)
    _add_local_quad("BADGE_PLATE_BRAND", 0.28, 0.070, badge_lx, 0.78, door_t * 0.5 + 0.001, mat_badge, badge_hinge)

    # 6. Internal FAN_MOD_01..02_ANCHOR + visible rotating axial fan rotors (upper plenum)
    fan_r = min(0.24, w * 0.16)
    for idx, fx in enumerate((-w * 0.23, +w * 0.23), start=1):
        slot_id = f"FAN_MOD_0{idx}"
        C.add_anchor(
            f"{slot_id}_ANCHOR", fx, h - 0.32, hz - 0.14, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": slot_id,
                "slot_number": idx,
                "slot_kind": "fan",
                "orientation": "horizontal",
                "connection_face": "front",
                "slot_dims_m": [round(fan_r * 2.2, 3), round(fan_r * 2.2, 3), 0.24],
                "accepted_fru_types": ["crac_fan_mod"],
            },
            facing="+Z",
        )
        add_compact_fan(f"ROT_FAN_0{idx}", fx, h - 0.32, hz - 0.12, fan_r, mat_dark, mat_acc, root, blades=7)

    # 7. System status LED
    C.add_led(
        "STATUS_LED_SYS",
        (w * 0.5 - 0.11), h - 0.10, hz + 0.001,
        0.022, 0.009, 0.004,
        mat_led, root,
        extras={"component_type": "status_led", "led_channel": "system", "connection_face": "front"},
    )

    base_extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": key,
        "assetVersion": ASSET_VERSION,
        "vendor": spec["vendor"],
        "family": spec["family"],
        "category": "room_crac_perimeter",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "facility",
        "dimensionsM": list(spec["dims"]),
        "mountReference": "floor",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "downflow",
        "dimensionStatus": spec["dim_status"],
    }
    C.set_scene_extras(base_extras)
    C.save_blend(f"room_facilities/{key}.blend")
    paths, mn, mx, exact_dims = export_compact_glb(f"{key}.glb")
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
    if not skip_thumbs:
        render_thumbnails_webp(key, center, tuple(exact_dims))
    export_lod_proxy(key, "LOD1", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    export_lod_proxy(key, "LOD2", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    return {"key": key, "dims": exact_dims, "glb": paths[1]}


# ---------------------------------------------------------------------------
# 2. InRow Cooling Builder (5 distinct narrow 300mm styles)
# ---------------------------------------------------------------------------

CRAC_INROW_SPECS: list[dict[str, Any]] = [
    {
        "asset_key": "room_crac_inrow_vertiv",
        "vendor": "vertiv",
        "family": "Liebert CRV",
        "brand_label": "VERTIV",
        "dims": (0.30, 2.00, 1.10),
        "body_rgb": (0.20, 0.24, 0.28),
        "grille_rgb": (0.16, 0.19, 0.23),
        "accent_rgb": (0.86, 0.36, 0.07),
        "badge_bg": (0.15, 0.17, 0.20),
        "badge_fg": (0.94, 0.96, 0.98),
        "dim_status": "pending_verification",
        "style": "vertiv",
    },
    {
        "asset_key": "room_crac_inrow_huawei",
        "vendor": "huawei",
        "family": "NetCol5000-A/C",
        "brand_label": "HUAWEI",
        "dims": (0.30, 2.00, 1.10),
        "body_rgb": (0.72, 0.75, 0.79),
        "grille_rgb": (0.18, 0.22, 0.27),
        "accent_rgb": (0.74, 0.11, 0.16),
        "badge_bg": (0.17, 0.19, 0.23),
        "badge_fg": (0.95, 0.96, 0.98),
        "dim_status": "pending_verification",
        "style": "huawei",
    },
    {
        "asset_key": "room_crac_inrow_schneider",
        "vendor": "schneider",
        "family": "InRow",
        "brand_label": "APC",
        "dims": (0.30, 2.00, 1.07),
        "body_rgb": (0.24, 0.28, 0.33),
        "grille_rgb": (0.15, 0.18, 0.22),
        "accent_rgb": (0.09, 0.58, 0.29),
        "badge_bg": (0.14, 0.18, 0.16),
        "badge_fg": (0.94, 0.97, 0.95),
        "dim_status": "pending_verification",
        "style": "schneider",
    },
    {
        "asset_key": "room_crac_inrow_envicool",
        "vendor": "envicool",
        "family": "InRow Cool",
        "brand_label": "ENVICOOL",
        "dims": (0.30, 2.00, 1.10),
        "body_rgb": (0.67, 0.71, 0.75),
        "grille_rgb": (0.16, 0.22, 0.30),
        "accent_rgb": (0.12, 0.42, 0.74),
        "badge_bg": (0.12, 0.26, 0.46),
        "badge_fg": (0.94, 0.97, 1.00),
        "dim_status": "pending_verification",
        "style": "envicool",
    },
    {
        "asset_key": "room_crac_inrow_generic",
        "vendor": "generic",
        "family": "InRow Cooling",
        "brand_label": "INROW",
        "dims": (0.30, 2.00, 1.00),
        "body_rgb": (0.40, 0.44, 0.49),
        "grille_rgb": (0.18, 0.21, 0.25),
        "accent_rgb": (0.25, 0.32, 0.40),
        "badge_bg": (0.20, 0.23, 0.27),
        "badge_fg": (0.86, 0.89, 0.92),
        "dim_status": "generic_standard",
        "style": "generic",
    },
]


def build_crac_inrow(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    C.clear_scene()
    root = C.create_root()
    key = spec["asset_key"]
    w, h, d = spec["dims"]
    style = spec["style"]
    hz = d * 0.5
    plinth_h = 0.065

    mat_body = make_powdercoat_pbr(f"MAT_{key}_BODY", spec["body_rgb"], metallic=0.25, roughness=0.42)
    mat_dark = C.make_solid_pbr(f"MAT_{key}_DARK", _srgb_to_lin((0.15, 0.18, 0.22)), metallic=0.35, roughness=0.44)
    mat_acc = C.make_solid_pbr(f"MAT_{key}_ACC", _srgb_to_lin(spec["accent_rgb"]), metallic=0.28, roughness=0.36)
    mat_grille = make_perf_grille_pbr(f"MAT_{key}_GRILLE", spec["grille_rgb"], (0.04, 0.05, 0.07), cols=10, rows=32)
    mat_hmi = make_hmi_material(f"MAT_{key}_HMI", spec["brand_label"], spec["accent_rgb"], portrait=True)
    mat_badge = make_badge_material(f"MAT_{key}_BADGE", spec["brand_label"], spec["badge_bg"], spec["badge_fg"], spec["accent_rgb"])
    mat_led = C.make_solid_pbr("MAT_LED_STATUS_OFF", _srgb_to_lin((0.15, 0.22, 0.28)), metallic=0.10, roughness=0.24)

    # 1. Narrow 300mm deep chassis with thick outer frame rails
    bm_body = bmesh.new()
    # Left & right side walls
    side_t = 0.024
    for sx in (-1, 1):
        C.add_box_to_bm(bm_body, side_t, h - plinth_h, d - 0.016, sx * (w * 0.5 - side_t * 0.5), plinth_h + (h - plinth_h) * 0.5, 0.0)
    # Top & bottom structural plates
    C.add_box_to_bm(bm_body, w, 0.06, d - 0.01, 0.0, h - 0.03, 0.0)
    C.add_box_to_bm(bm_body, w, 0.04, d - 0.01, 0.0, plinth_h + 0.02, 0.0)
    # Solid recessed core section slightly behind front fan bays (leaves cavity for fans)
    C.add_box_to_bm(bm_body, w - side_t * 2, h - plinth_h - 0.12, d - 0.34, 0.0, plinth_h + (h - plinth_h) * 0.5, -0.10)
    add_beveled_bm_obj("GEO_INROW_BODY", bm_body, mat_body, root, bevel=0.003, uv_scale=1.5)

    # 2. Front & rear perforated airflow doors + divider bars + caster plinth
    bm_gr = bmesh.new()
    door_w = w - 0.038
    door_h = h - plinth_h - 0.14
    door_cy = plinth_h + 0.06 + door_h * 0.5
    C.add_box_to_bm(bm_gr, door_w, door_h, 0.016, 0.0, door_cy, hz - 0.008)
    C.add_box_to_bm(bm_gr, door_w, door_h, 0.016, 0.0, door_cy, -hz + 0.008)
    add_beveled_bm_obj("GEO_INROW_PERFORATED_DOORS", bm_gr, mat_grille, root, bevel=0.0, uv_scale=2.2)

    bm_dark = bmesh.new()
    # Base plinth / leveling feet recess
    C.add_box_to_bm(bm_dark, w - 0.014, plinth_h, d - 0.02, 0.0, plinth_h * 0.5, 0.0)
    # Top pipe/cable entry gland plate
    C.add_box_to_bm(bm_dark, w * 0.72, 0.016, d * 0.32, 0.0, h - 0.008, -d * 0.20)
    # Horizontal fan module divider ribs on front face
    for ry in (0.58, 1.06, 1.54):
        C.add_box_to_bm(bm_dark, w - 0.018, 0.022, 0.024, 0.0, ry, hz - 0.012)
    # Recessed HMI bezel pod housing
    C.add_box_to_bm(bm_dark, 0.145, 0.215, 0.014, 0.0, 1.66, hz - 0.005)
    # Front slim vertical pull handle on right stile
    C.add_box_to_bm(bm_dark, 0.014, 0.12, 0.014, w * 0.38, 1.08, hz - 0.003)
    add_beveled_bm_obj("GEO_INROW_TRIM_DARK", bm_dark, mat_dark, root, bevel=0.0015, uv_scale=2.0)

    # 3. Vendor-distinct accent trim
    bm_acc = bmesh.new()
    if style == "vertiv":
        # Orange crown cap & vertical side indicator strips
        C.add_box_to_bm(bm_acc, w - 0.02, 0.036, 0.020, 0.0, h - 0.038, hz - 0.006)
        for sx in (-1, 1):
            C.add_box_to_bm(bm_acc, 0.012, 0.32, 0.012, sx * (w * 0.5 - 0.010), 1.66, hz - 0.005)
    elif style == "huawei":
        # Crisp red top bar + modular horizontal tick marks
        C.add_box_to_bm(bm_acc, w - 0.016, 0.024, 0.016, 0.0, h - 0.042, hz - 0.005)
        for ry in (0.58, 1.06):
            C.add_box_to_bm(bm_acc, 0.08, 0.010, 0.014, 0.0, ry + 0.012, hz - 0.004)
    elif style == "schneider":
        # Full-height emerald side edge stripes
        for sx in (-1, 1):
            C.add_box_to_bm(bm_acc, 0.012, h - plinth_h - 0.08, 0.012, sx * (w * 0.5 - 0.012), door_cy, hz - 0.004)
    elif style == "envicool":
        # Cobalt blue door perimeter frame rails
        for sx in (-1, 1):
            C.add_box_to_bm(bm_acc, 0.016, door_h, 0.014, sx * (w * 0.5 - 0.014), door_cy, hz - 0.005)
        C.add_box_to_bm(bm_acc, w - 0.016, 0.022, 0.014, 0.0, h - 0.085, hz - 0.005)
    else:
        C.add_box_to_bm(bm_acc, w - 0.04, 0.018, 0.010, 0.0, h - 0.045, hz - 0.004)
    add_beveled_bm_obj("GEO_VENDOR_ACCENT", bm_acc, mat_acc, root, bevel=0.001, uv_scale=2.0)

    # 4. Narrow portrait HMI screen & Brand badge
    C.add_quad_label("HMI_SCREEN_MAIN", 0.118, 0.180, 0.0, 1.66, hz + 0.003, mat_hmi, parent=root, facing="+Z")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.220, 0.052, 0.0, 1.88, hz + 0.003, mat_badge, parent=root, facing="+Z")

    # 5. Three vertically stacked FAN_MOD_01..03_ANCHOR + ROT_FAN_01..03 behind front grille
    fan_ys = (0.36, 0.82, 1.28)
    for idx, fy in enumerate(fan_ys, start=1):
        slot_id = f"FAN_MOD_0{idx}"
        C.add_anchor(
            f"{slot_id}_ANCHOR", 0.0, fy, hz - 0.14, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": slot_id,
                "slot_number": idx,
                "slot_kind": "fan",
                "orientation": "horizontal",
                "connection_face": "front",
                "slot_dims_m": [0.24, 0.24, 0.22],
                "accepted_fru_types": ["inrow_fan_mod"],
            },
            facing="+Z",
        )
        add_compact_fan(f"ROT_FAN_0{idx}", 0.0, fy, hz - 0.09, 0.105, mat_dark, mat_acc, root, blades=7)

    C.add_led(
        "STATUS_LED_SYS", 0.085, 1.82, hz + 0.001, 0.018, 0.008, 0.004, mat_led, root,
        extras={"component_type": "status_led", "led_channel": "system", "connection_face": "front"},
    )

    base_extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": key,
        "assetVersion": ASSET_VERSION,
        "vendor": spec["vendor"],
        "family": spec["family"],
        "category": "room_crac_inrow",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "facility",
        "dimensionsM": list(spec["dims"]),
        "mountReference": "floor",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": spec["dim_status"],
    }
    C.set_scene_extras(base_extras)
    C.save_blend(f"room_facilities/{key}.blend")
    paths, mn, mx, exact_dims = export_compact_glb(f"{key}.glb")
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
    if not skip_thumbs:
        render_thumbnails_webp(key, center, tuple(exact_dims))
    export_lod_proxy(key, "LOD1", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    export_lod_proxy(key, "LOD2", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    return {"key": key, "dims": exact_dims, "glb": paths[1]}


# ---------------------------------------------------------------------------
# 3. Modular ODF Fiber Cabinet Builder (4 distinct vendor styles)
# ---------------------------------------------------------------------------

ODF_SPECS: list[dict[str, Any]] = [
    {
        "asset_key": "room_odf_huawei",
        "vendor": "huawei",
        "family": "Huawei ODF",
        "brand_label": "HUAWEI ODF",
        "dims": (0.80, 2.00, 0.30),
        "body_rgb": (0.71, 0.74, 0.78),
        "dark_rgb": (0.18, 0.21, 0.25),
        "accent_rgb": (0.74, 0.11, 0.16),
        "ring_rgb": (0.86, 0.88, 0.90),
        "badge_bg": (0.17, 0.19, 0.23),
        "badge_fg": (0.95, 0.96, 0.98),
        "dim_status": "pending_verification",
        "style": "huawei",
    },
    {
        "asset_key": "room_odf_fiberhome",
        "vendor": "fiberhome",
        "family": "FiberHome ODF",
        "brand_label": "FIBERHOME",
        "dims": (0.80, 2.00, 0.32),
        "body_rgb": (0.66, 0.70, 0.74),
        "dark_rgb": (0.16, 0.22, 0.29),
        "accent_rgb": (0.10, 0.35, 0.65),
        "ring_rgb": (0.84, 0.44, 0.08),
        "badge_bg": (0.10, 0.28, 0.52),
        "badge_fg": (0.94, 0.97, 1.00),
        "dim_status": "pending_verification",
        "style": "fiberhome",
    },
    {
        "asset_key": "room_odf_commscope",
        "vendor": "commscope",
        "family": "CommScope ODF",
        "brand_label": "COMMSCOPE",
        "dims": (0.90, 2.00, 0.35),
        "body_rgb": (0.23, 0.27, 0.32),
        "dark_rgb": (0.14, 0.17, 0.21),
        "accent_rgb": (0.04, 0.49, 0.71),
        "ring_rgb": (0.06, 0.49, 0.71),
        "badge_bg": (0.13, 0.18, 0.24),
        "badge_fg": (0.92, 0.96, 0.99),
        "dim_status": "pending_verification",
        "style": "commscope",
    },
    {
        "asset_key": "room_odf_generic",
        "vendor": "generic",
        "family": "Modular ODF",
        "brand_label": "ODF CABINET",
        "dims": (0.80, 2.00, 0.30),
        "body_rgb": (0.38, 0.42, 0.47),
        "dark_rgb": (0.17, 0.20, 0.24),
        "accent_rgb": (0.25, 0.31, 0.38),
        "ring_rgb": (0.22, 0.25, 0.29),
        "badge_bg": (0.20, 0.23, 0.27),
        "badge_fg": (0.88, 0.90, 0.93),
        "dim_status": "generic_standard",
        "style": "generic",
    },
]


def build_odf_cabinet(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    C.clear_scene()
    root = C.create_root()
    key = spec["asset_key"]
    w, h, d = spec["dims"]
    style = spec["style"]
    hz = d * 0.5
    plinth_h = 0.08
    wall_t = 0.025
    door_t = 0.022
    tray_w = w - 0.22  # Leaves left/right bend-radius fiber ducts!
    tray_h = 0.095
    tray_d = d - 0.09

    mat_body = make_powdercoat_pbr(f"MAT_{key}_BODY", spec["body_rgb"], metallic=0.22, roughness=0.44)
    mat_dark = C.make_solid_pbr(f"MAT_{key}_DARK", _srgb_to_lin(spec["dark_rgb"]), metallic=0.32, roughness=0.44)
    mat_acc = C.make_solid_pbr(f"MAT_{key}_ACC", _srgb_to_lin(spec["accent_rgb"]), metallic=0.28, roughness=0.36)
    mat_ring = C.make_solid_pbr(f"MAT_{key}_RINGS", _srgb_to_lin(spec["ring_rgb"]), metallic=0.14, roughness=0.40)
    mat_glass = make_glass_material(f"MAT_{key}_GLASS")
    mat_badge = make_badge_material(f"MAT_{key}_BADGE", spec["brand_label"], spec["badge_bg"], spec["badge_fg"], spec["accent_rgb"])
    mat_led = C.make_solid_pbr("MAT_LED_STATUS_OFF", _srgb_to_lin((0.15, 0.22, 0.28)), metallic=0.10, roughness=0.24)

    # 1. Open-front structural cabinet shell (rear wall, sides, top, bottom plinth)
    bm_body = bmesh.new()
    # Rear panel
    C.add_box_to_bm(bm_body, w, h - plinth_h, wall_t, 0.0, plinth_h + (h - plinth_h) * 0.5, -hz + wall_t * 0.5)
    # Left & right walls
    for sx in (-1, 1):
        C.add_box_to_bm(bm_body, wall_t, h - plinth_h, d - door_t, sx * (w * 0.5 - wall_t * 0.5), plinth_h + (h - plinth_h) * 0.5, -door_t * 0.5)
    # Top cap & bottom shelf
    C.add_box_to_bm(bm_body, w, 0.06, d - door_t, 0.0, h - 0.03, -door_t * 0.5)
    C.add_box_to_bm(bm_body, w, 0.04, d - door_t, 0.0, plinth_h + 0.02, -door_t * 0.5)
    add_beveled_bm_obj("GEO_ODF_SHELL", bm_body, mat_body, root, bevel=0.003, uv_scale=1.2)

    # 2. Plinth, top fiber entry waterfall ducts, internal vertical tray rails
    bm_dark = bmesh.new()
    C.add_box_to_bm(bm_dark, w - 0.02, plinth_h, d - 0.02, 0.0, plinth_h * 0.5, 0.0)
    # Internal vertical rack posts flanking tray stack
    for sx in (-1, 1):
        C.add_box_to_bm(bm_dark, 0.022, h - plinth_h - 0.12, 0.035, sx * (tray_w * 0.5 + 0.014), plinth_h + (h - plinth_h) * 0.5, -0.02)
    # Top cable entry grommets
    for gx in (-w * 0.30, w * 0.30):
        C.add_box_to_bm(bm_dark, 0.11, 0.022, 0.10, gx, h - 0.011, -0.03)
    add_beveled_bm_obj("GEO_ODF_INTERIOR", bm_dark, mat_dark, root, bevel=0.0015, uv_scale=2.0)

    # 3. Side fiber bend-radius rings (both left & right cable management bays)
    bm_rings = bmesh.new()
    ring_y_positions = [0.28 + i * 0.24 for i in range(7)]
    for sx in (-1, 1):
        rx = sx * (w * 0.5 - 0.068)
        for ry in ring_y_positions:
            # C-shaped rounded slack-management drum bracket
            C.add_box_to_bm(bm_rings, 0.014, 0.052, 0.075, rx - sx * 0.022, ry, 0.02)
            C.add_box_to_bm(bm_rings, 0.056, 0.052, 0.012, rx, ry, 0.056)
            C.add_box_to_bm(bm_rings, 0.056, 0.012, 0.065, rx, ry - 0.024, 0.02)
    add_beveled_bm_obj("GEO_FIBER_BEND_RINGS", bm_rings, mat_ring, root, bevel=0.002, uv_scale=4.0)

    # 4. Twelve ODF_TRAY_01..12_ANCHOR + DRAWER_ODF_TRAY_01..12 pull-out splice/patch drawers
    tray_y0 = plinth_h + 0.14
    tray_pitch = 0.138
    for idx in range(1, 13):
        ty = tray_y0 + (idx - 1) * tray_pitch
        slot_id = f"ODF_TRAY_{idx:02d}"
        C.add_anchor(
            f"{slot_id}_ANCHOR", 0.0, ty, hz - 0.045, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": slot_id,
                "slot_number": idx,
                "slot_kind": "odf_tray",
                "orientation": "horizontal",
                "connection_face": "front",
                "slot_dims_m": [round(tray_w, 3), tray_h, round(tray_d, 3)],
                "accepted_fru_types": ["odf_tray_12f", "odf_tray_24f", "odf_tray_48f", "odf_tray_blank"],
            },
            facing="+Z",
        )
        drawer = bpy.data.objects.new(f"DRAWER_{slot_id}", None)
        drawer.empty_display_type = "ARROWS"
        drawer.empty_display_size = 0.03
        drawer.parent = root
        drawer.location = C.bl_pos(0.0, ty, hz - 0.045)
        drawer["maxPullM"] = 0.28
        bpy.context.scene.collection.objects.link(drawer)

        bm_tr = bmesh.new()
        # Tray body tucked behind lock plane
        _local_box_bm(bm_tr, tray_w - 0.012, tray_h - 0.016, tray_d, 0.0, 0.0, -tray_d * 0.5)
        # Front bezel plate & pull handles
        _local_box_bm(bm_tr, tray_w, tray_h, 0.012, 0.0, 0.0, 0.004)
        for sx in (-1, 1):
            _local_box_bm(bm_tr, 0.012, 0.048, 0.018, sx * (tray_w * 0.44), 0.0, 0.016)
        add_beveled_bm_obj(f"GEO_TRAY_{idx:02d}_BODY", bm_tr, mat_dark, drawer, bevel=0.001, uv_scale=2.5)

        # Vendor-coded LC coupler strip across tray front
        bm_cp = bmesh.new()
        for c_idx in range(6):
            cx = -tray_w * 0.34 + c_idx * (tray_w * 0.68 / 5.0)
            _local_box_bm(bm_cp, 0.042, 0.022, 0.008, cx, 0.0, 0.012)
        add_beveled_bm_obj(f"GEO_TRAY_{idx:02d}_COUPLERS", bm_cp, mat_acc, drawer, bevel=0.0, uv_scale=4.0)

    # 5. Tempered Glass Front Door (HINGE_DOOR_FRONT at real left outer hinge axis!)
    door_w = w - 0.026
    door_h = h - plinth_h - 0.05
    door_cy = plinth_h + 0.025 + door_h * 0.5
    hinge = add_hinge_door("HINGE_DOOR_FRONT", -w * 0.5 + 0.013, door_cy, hz - door_t * 0.5, root)

    bm_df = bmesh.new()
    frame_st = 0.055 if style != "commscope" else 0.068
    cx_d = door_w * 0.5
    # Top, bottom, left, right frame rails
    _local_box_bm(bm_df, door_w, frame_st, door_t, cx_d, door_h * 0.5 - frame_st * 0.5, 0.0)
    _local_box_bm(bm_df, door_w, frame_st, door_t, cx_d, -door_h * 0.5 + frame_st * 0.5, 0.0)
    _local_box_bm(bm_df, frame_st, door_h - frame_st * 2, door_t, frame_st * 0.5, 0.0, 0.0)
    _local_box_bm(bm_df, frame_st, door_h - frame_st * 2, door_t, door_w - frame_st * 0.5, 0.0, 0.0)
    # Handle & cam lock on right stile (flush profile keeping floor footprint centered)
    _local_box_bm(bm_df, 0.022, 0.14, 0.012, door_w - frame_st * 0.5, 0.0, door_t * 0.5 - 0.002)
    add_beveled_bm_obj("GEO_DOOR_FRAME", bm_df, mat_dark, hinge, bevel=0.002, uv_scale=1.5)

    bm_gl = bmesh.new()
    _local_box_bm(bm_gl, door_w - frame_st * 2 + 0.006, door_h - frame_st * 2 + 0.006, 0.006, cx_d, 0.0, 0.0)
    add_beveled_bm_obj("GEO_DOOR_GLASS", bm_gl, mat_glass, hinge, bevel=0.0, uv_scale=1.0)

    # Vendor accent stripe on glass door frame
    bm_da = bmesh.new()
    if style == "huawei":
        _local_box_bm(bm_da, door_w - 0.02, 0.020, 0.006, cx_d, door_h * 0.5 - 0.014, door_t * 0.5 - 0.001)
    elif style == "fiberhome":
        _local_box_bm(bm_da, 0.016, door_h - 0.04, 0.006, 0.014, 0.0, door_t * 0.5 - 0.001)
        _local_box_bm(bm_da, 0.016, door_h - 0.04, 0.006, door_w - 0.014, 0.0, door_t * 0.5 - 0.001)
    elif style == "commscope":
        _local_box_bm(bm_da, door_w - 0.04, 0.024, 0.006, cx_d, -door_h * 0.5 + 0.022, door_t * 0.5 - 0.001)
    else:
        _local_box_bm(bm_da, door_w - 0.12, 0.014, 0.006, cx_d, door_h * 0.5 - 0.018, door_t * 0.5 - 0.001)
    add_beveled_bm_obj("GEO_DOOR_ACCENT", bm_da, mat_acc, hinge, bevel=0.0, uv_scale=2.0)

    # Brand badge & LED
    _add_local_quad("BADGE_PLATE_BRAND", 0.28, 0.046, cx_d, door_h * 0.5 - frame_st * 0.5, door_t * 0.5 + 0.002, mat_badge, hinge)
    C.add_led(
        "STATUS_LED_SYS", w * 0.5 - 0.08, h - 0.055, hz + 0.001, 0.020, 0.008, 0.004, mat_led, root,
        extras={"component_type": "status_led", "led_channel": "system", "connection_face": "front"},
    )

    base_extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": key,
        "assetVersion": ASSET_VERSION,
        "vendor": spec["vendor"],
        "family": spec["family"],
        "category": "room_odf",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "facility",
        "dimensionsM": list(spec["dims"]),
        "mountReference": "floor",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": spec["dim_status"],
    }
    C.set_scene_extras(base_extras)
    C.save_blend(f"room_facilities/{key}.blend")
    paths, mn, mx, exact_dims = export_compact_glb(f"{key}.glb")
    center = ((mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5)
    if not skip_thumbs:
        render_thumbnails_webp(key, center, tuple(exact_dims))
    export_lod_proxy(key, "LOD1", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    export_lod_proxy(key, "LOD2", tuple(exact_dims), center, spec["body_rgb"], spec["accent_rgb"], base_extras)
    return {"key": key, "dims": exact_dims, "glb": paths[1]}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--assets", nargs="*", default=None, help="Optional subset of asset_keys to build")
    parser.add_argument("--skip-thumbs", action="store_true", help="Skip Cycles CPU thumbnail rendering")
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    args = parser.parse_args(argv)
    wanted = set(args.assets) if args.assets else None

    built: list[dict[str, Any]] = []
    for spec in CRAC_PERIMETER_SPECS:
        if wanted is None or spec["asset_key"] in wanted:
            res = build_crac_perimeter(spec, skip_thumbs=args.skip_thumbs)
            built.append(res)
            print(f"[BUILT] {res['key']} dims={res['dims']} size={res['glb'].stat().st_size / 1024:.1f} KiB")
    for spec in CRAC_INROW_SPECS:
        if wanted is None or spec["asset_key"] in wanted:
            res = build_crac_inrow(spec, skip_thumbs=args.skip_thumbs)
            built.append(res)
            print(f"[BUILT] {res['key']} dims={res['dims']} size={res['glb'].stat().st_size / 1024:.1f} KiB")
    for spec in ODF_SPECS:
        if wanted is None or spec["asset_key"] in wanted:
            res = build_odf_cabinet(spec, skip_thumbs=args.skip_thumbs)
            built.append(res)
            print(f"[BUILT] {res['key']} dims={res['dims']} size={res['glb'].stat().st_size / 1024:.1f} KiB")
    print(f"Done: built {len(built)} Phase 4 room cooling/ODF assets.")


if __name__ == "__main__":
    main()
