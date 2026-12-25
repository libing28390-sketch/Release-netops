"""Build Phase 4 room-level power facility assets (21 distinct v3.1 models).

Covers docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §9.1, §2.2, §4.4, §11, §13:
  Tower Modular UPS (6):
    room_ups_kebos, room_ups_vertiv, room_ups_schneider,
    room_ups_huawei, room_ups_eaton, room_ups_generic
  Battery Cabinets (6):
    room_battery_kebos, room_battery_vertiv, room_battery_schneider,
    room_battery_huawei, room_battery_eaton, room_battery_generic
  Power Distribution Frames / 列头柜 (5):
    room_pdf_kebos, room_pdf_schneider, room_pdf_vertiv,
    room_pdf_huawei, room_pdf_generic
  Room PDU / 配电柜 (4):
    room_pdu_schneider, room_pdu_vertiv, room_pdu_huawei, room_pdu_generic

Design & budget notes:
  - Self-contained: generates compact 512px powder-coat / brushed-metal PBR textures
    using Blender's bundled numpy (zero Pillow/venv dependency, never touches common.py
    or assets/source/textures/v3/).
  - Compact output: target <= 6.5 MB total for all 21 LOD0 + 21 LOD1 + 21 LOD2 GLBs
    and 63 Cycles CPU WebP thumbnails (q=74 GLB textures, q=75-80 thumbs).
  - Never calls read_factory_settings().
  - Every asset: mountReference="floor", floorOffsetY=0.0, bottom Y=0.000m,
    +Y up, +Z front, <= 6 static mats, <= 2 dynamic LED mats, <= 8,000 tris LOD0.
  - Vendor models: dimensionStatus="pending_verification" (§13).
  - Generic models: dimensionStatus="generic_standard".

Usage:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background \
      --python scripts/blender/build_room_power.py -- [--only key1,key2] [--skip-thumbs] [--validate-blend]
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

TEX_CACHE_DIR = C.SRC_BLEND_DIR / "_room_power_tex"
BLEND_OUT_DIR = C.SRC_BLEND_DIR / "room_facilities"

# ---------------------------------------------------------------------------
# Color palette helpers (sRGB 0..255 -> linear RGBA, strictly inside [#1B222C, #DCE2E8])
# ---------------------------------------------------------------------------

def _srgb_to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb(r: int, g: int, b: int) -> tuple[float, float, float, float]:
    return (_srgb_to_lin(r / 255.0), _srgb_to_lin(g / 255.0), _srgb_to_lin(b / 255.0), 1.0)


# ---------------------------------------------------------------------------
# Compact procedural 512px PBR textures via numpy + Blender Image
# ---------------------------------------------------------------------------

_RP_IMG_CACHE: dict[str, bpy.types.Image] = {}


def _save_np_image(name: str, arr_rgba: np.ndarray, colorspace: str = "sRGB", out_path: Path | None = None) -> bpy.types.Image:
    h, w, _ = arr_rgba.shape
    img = bpy.data.images.new(name, width=w, height=h, alpha=False, float_buffer=False)
    img.colorspace_settings.name = colorspace
    # Blender expects flat bottom-to-top float array in 0..1
    flat = np.flipud(arr_rgba).astype(np.float32).ravel()
    img.pixels.foreach_set(flat)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.filepath_raw = str(out_path)
        img.file_format = "PNG"
        img.save()
    img.pack()
    return img


def _ensure_powder_textures(prefix: str, rgb255: tuple[int, int, int], roughness: float, metallic: float,
                            size: int = 512, seed: int = 1, brushed: bool = False) -> tuple[bpy.types.Image, bpy.types.Image, bpy.types.Image]:
    """Generate compact 512px powder-coat or brushed-metal albedo/ORM/flat-normal images."""
    TEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p_alb = TEX_CACHE_DIR / f"{prefix}_albedo.png"
    p_orm = TEX_CACHE_DIR / f"{prefix}_orm.png"
    p_nrm = TEX_CACHE_DIR / f"{prefix}_normal.png"

    cached_alb = _RP_IMG_CACHE.get(f"{prefix}_alb")
    cached_orm = _RP_IMG_CACHE.get(f"{prefix}_orm")
    cached_nrm = _RP_IMG_CACHE.get(f"{prefix}_nrm")
    if cached_alb and cached_orm and cached_nrm:
        if cached_alb.name in bpy.data.images and cached_orm.name in bpy.data.images and cached_nrm.name in bpy.data.images:
            return cached_alb, cached_orm, cached_nrm

    if p_alb.exists() and p_orm.exists() and p_nrm.exists():
        img_a = bpy.data.images.load(str(p_alb), check_existing=False)
        img_a.colorspace_settings.name = "sRGB"
        img_a.pack()
        img_o = bpy.data.images.load(str(p_orm), check_existing=False)
        img_o.colorspace_settings.name = "Non-Color"
        img_o.pack()
        img_n = bpy.data.images.load(str(p_nrm), check_existing=False)
        img_n.colorspace_settings.name = "Non-Color"
        img_n.pack()
    else:
        rng = np.random.default_rng(seed)
        if brushed:
            row_noise = rng.normal(0.0, 0.018, size=(size, 1))
            fine = rng.normal(0.0, 0.008, size=(size, size))
            n = np.clip(row_noise + fine, -0.05, 0.05)
        else:
            # Subtle low-amplitude industrial powder coat (compresses super small in WebP)
            n = np.clip(rng.normal(0.0, 0.012, size=(size, size)), -0.04, 0.04)

        base = np.array(rgb255, dtype=np.float32) / 255.0
        alb = np.ones((size, size, 4), dtype=np.float32)
        for ch in range(3):
            alb[:, :, ch] = np.clip(base[ch] * (1.0 + n), 28 / 255.0, 224 / 255.0)
        img_a = _save_np_image(f"IMG_{prefix}_ALB", alb, "sRGB", p_alb)

        # ORM: R=AO (gentle corner/panel modulation ~0.96), G=Roughness, B=Metallic
        orm = np.ones((size, size, 4), dtype=np.float32)
        orm[:, :, 0] = np.clip(0.96 + n * 0.4, 0.88, 1.0)
        orm[:, :, 1] = np.clip(roughness - n * 0.5, 0.24, 0.88)
        orm[:, :, 2] = np.clip(metallic, 0.0, 1.0)
        img_o = _save_np_image(f"IMG_{prefix}_ORM", orm, "Non-Color", p_orm)

        nrm = np.empty((size // 4, size // 4, 4), dtype=np.float32)
        nrm[:, :, 0] = 0.5
        nrm[:, :, 1] = 0.5
        nrm[:, :, 2] = 1.0
        nrm[:, :, 3] = 1.0
        img_n = _save_np_image(f"IMG_{prefix}_NRM", nrm, "Non-Color", p_nrm)

    _RP_IMG_CACHE[f"{prefix}_alb"] = img_a
    _RP_IMG_CACHE[f"{prefix}_orm"] = img_o
    _RP_IMG_CACHE[f"{prefix}_nrm"] = img_n
    return img_a, img_o, img_n


def make_rp_textured_mat(name: str, prefix: str, rgb255: tuple[int, int, int],
                         roughness: float = 0.46, metallic: float = 0.35,
                         seed: int = 1, brushed: bool = False) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    img_a, img_o, img_n = _ensure_powder_textures(prefix, rgb255, roughness, metallic, seed=seed, brushed=brushed)

    tex_a = nt.nodes.new("ShaderNodeTexImage")
    tex_a.image = img_a
    nt.links.new(tex_a.outputs["Color"], bsdf.inputs["Base Color"])

    tex_o = nt.nodes.new("ShaderNodeTexImage")
    tex_o.image = img_o
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.mode = "RGB"
    nt.links.new(tex_o.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    try:
        ng = bpy.data.node_groups.get("glTF Material Output")
        if ng is None:
            ng = bpy.data.node_groups.new("glTF Material Output", "ShaderNodeTree")
            ng.interface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
        gltf_ao = nt.nodes.new("ShaderNodeGroup")
        gltf_ao.node_tree = ng
        nt.links.new(sep.outputs["Red"], gltf_ao.inputs["Occlusion"])
    except Exception:
        pass

    tex_n = nt.nodes.new("ShaderNodeTexImage")
    tex_n.image = img_n
    nrm_node = nt.nodes.new("ShaderNodeNormalMap")
    nrm_node.inputs["Strength"].default_value = 0.12
    nt.links.new(tex_n.outputs["Color"], nrm_node.inputs["Color"])
    nt.links.new(nrm_node.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def clear_rp_scene() -> None:
    _RP_IMG_CACHE.clear()
    C.clear_scene()


# ---------------------------------------------------------------------------
# Compact geometry helpers (all coords in glTF +Y up, +Z front, floor Y=0)
# ---------------------------------------------------------------------------

def _bm_box(bm: bmesh.types.BMesh, gw: float, gh: float, gd: float, gx: float, gy: float, gz: float) -> None:
    C.add_box_to_bm(bm, gw, gh, gd, gx, gy, gz)


def _bm_cyl(bm: bmesh.types.BMesh, radius: float, length: float, gx: float, gy: float, gz: float,
            axis: str = "Z", segs: int = 12) -> None:
    p = C.bl_pos(gx, gy, gz)
    mat = Matrix.Translation(p)
    if axis == "Z":
        mat = mat @ Matrix.Rotation(math.pi / 2, 4, "X")
    elif axis == "X":
        mat = mat @ Matrix.Rotation(math.pi / 2, 4, "Y")
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segs,
        radius1=radius, radius2=radius, depth=length, matrix=mat,
    )


def _finish_bm(name: str, bm: bmesh.types.BMesh, mat: bpy.types.Material,
               parent: bpy.types.Object, bevel: float = 0.0, bevel_segs: int = 1,
               uv_scale: float = 1.6) -> bpy.types.Object | None:
    if len(bm.verts) == 0:
        bm.free()
        return None
    obj = C._finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=bevel_segs,
                             weighted_normal=(bevel_segs >= 2), uv_scale=uv_scale)
    return obj


def _add_louver_bank(bm_metal: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                     cx: float, cy: float, cz_front: float, w: float, h: float,
                     rows: int = 6, slat_depth: float = 0.012) -> None:
    """Recessed horizontal louver grille (dark throat + angled slats)."""
    _bm_box(bm_dark, w, h, 0.008, cx, cy, cz_front - 0.004)
    step = h / max(rows, 1)
    for i in range(rows):
        sy = cy - h * 0.5 + step * (i + 0.5)
        _bm_box(bm_metal, w - 0.006, step * 0.42, slat_depth, cx, sy, cz_front + slat_depth * 0.2)


def _add_vertical_slits(bm_dark: bmesh.types.BMesh, cx: float, cy: float, cz_front: float,
                        w: float, h: float, cols: int = 8) -> None:
    step = w / max(cols, 1)
    for i in range(cols):
        sx = cx - w * 0.5 + step * (i + 0.5)
        _bm_box(bm_dark, step * 0.42, h, 0.006, sx, cy, cz_front - 0.001)


def _add_handle(bm_dark: bmesh.types.BMesh, bm_accent: bmesh.types.BMesh | None,
                gx: float, gy: float, gz_front: float, style: str = "t_handle") -> None:
    if style == "cam_latch":
        _bm_box(bm_dark, 0.032, 0.11, 0.018, gx, gy, gz_front + 0.007)
        if bm_accent is not None:
            _bm_box(bm_accent, 0.014, 0.055, 0.012, gx, gy + 0.01, gz_front + 0.018)
    elif style == "bar":
        _bm_box(bm_dark, 0.022, 0.20, 0.028, gx, gy, gz_front + 0.014)
        _bm_box(bm_dark, 0.026, 0.024, 0.018, gx, gy + 0.088, gz_front + 0.008)
        _bm_box(bm_dark, 0.026, 0.024, 0.018, gx, gy - 0.088, gz_front + 0.008)
    elif style == "flush":
        _bm_box(bm_dark, 0.026, 0.12, 0.010, gx, gy, gz_front + 0.003)
        if bm_accent is not None:
            _bm_box(bm_accent, 0.016, 0.018, 0.012, gx, gy + 0.038, gz_front + 0.006)
    else:  # t_handle
        _bm_box(bm_dark, 0.034, 0.095, 0.012, gx, gy, gz_front + 0.005)
        _bm_box(bm_dark, 0.016, 0.072, 0.018, gx, gy, gz_front + 0.016)
        _bm_box(bm_dark, 0.044, 0.018, 0.010, gx, gy + 0.026, gz_front + 0.024)


def _add_hinge_pivot(name: str, hx: float, hy: float, hz: float, parent: bpy.types.Object) -> bpy.types.Object:
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "ARROWS"
    empty.empty_display_size = 0.04
    empty.parent = parent
    empty.location = C.bl_pos(hx, hy, hz)
    bpy.context.scene.collection.objects.link(empty)
    return empty


def _add_door_box(bm: bmesh.types.BMesh, pivot_gx: float, pivot_gy: float, pivot_gz: float,
                  gw: float, gh: float, gd: float, gx: float, gy: float, gz: float) -> None:
    """Add box in door-pivot local coordinates (relative to hinge pivot)."""
    _bm_box(bm, gw, gh, gd, gx - pivot_gx, gy - pivot_gy, gz - pivot_gz)


def _add_door_louver(bm_metal: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                     pivot_gx: float, pivot_gy: float, pivot_gz: float,
                     cx: float, cy: float, cz_front: float, w: float, h: float, rows: int = 6) -> None:
    _add_louver_bank(bm_metal, bm_dark, cx - pivot_gx, cy - pivot_gy, cz_front - pivot_gz, w, h, rows=rows)


def _add_estop(bm_dark: bmesh.types.BMesh, bm_red: bmesh.types.BMesh, bm_yellow: bmesh.types.BMesh,
               gx: float, gy: float, gz_front: float) -> None:
    """Industrial mushroom E-stop button with yellow protective shroud collar."""
    _bm_box(bm_yellow, 0.068, 0.068, 0.016, gx, gy, gz_front + 0.008)
    _bm_cyl(bm_dark, 0.016, 0.022, gx, gy, gz_front + 0.018, axis="Z", segs=12)
    _bm_cyl(bm_red, 0.023, 0.016, gx, gy, gz_front + 0.030, axis="Z", segs=14)


def _add_mccb_handle(bm_dark: bmesh.types.BMesh, bm_accent: bmesh.types.BMesh,
                     gx: float, gy: float, gz_front: float, w: float = 0.055, h: float = 0.095) -> None:
    _bm_box(bm_dark, w, h, 0.016, gx, gy, gz_front + 0.008)
    _bm_box(bm_dark, w * 0.48, h * 0.50, 0.020, gx, gy + h * 0.08, gz_front + 0.020)
    _bm_box(bm_accent, w * 0.36, h * 0.14, 0.014, gx, gy + h * 0.24, gz_front + 0.028)


def _add_hmi_unit(name: str, cx: float, cy: float, gz_front: float, w: float, h: float,
                  bm_bezel: bmesh.types.BMesh, mat_screen: bpy.types.Material,
                  parent: bpy.types.Object, tilt_top_bevel: bool = False) -> bpy.types.Object:
    """Raised dark bezel frame + flush [0,1] UV HMI_SCREEN_* quad facing +Z."""
    bezel_d = 0.018 if tilt_top_bevel else 0.014
    _bm_box(bm_bezel, w + 0.024, h + 0.024, bezel_d, cx, cy, gz_front + bezel_d * 0.5 - 0.002)
    return C.add_quad_label(name, w, h, cx, cy, gz_front + bezel_d - 0.0012, mat_screen, parent=parent, facing="+Z")


def _add_badge_plate(cx: float, cy: float, gz_front: float, w: float, h: float,
                     mat_badge: bpy.types.Material, parent: bpy.types.Object) -> bpy.types.Object:
    return C.add_quad_label("BADGE_PLATE_BRAND", w, h, cx, cy, gz_front + 0.0015, mat_badge, parent=parent, facing="+Z")


def _add_plinth_and_top(bm_body: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                        w: float, h: float, d: float, plinth_h: float = 0.10,
                        hood_h: float = 0.0, hood_scale: float = 0.72) -> tuple[float, float]:
    """Build grounded plinth (bottom EXACT Y=0.0) and optional top cable chimney hood.
    Returns (cabinet_body_bottom_y, cabinet_body_top_y).
    """
    # Recessed industrial plinth base strictly touching Y=0.000
    _bm_box(bm_dark, w - 0.016, plinth_h, d - 0.030, 0.0, plinth_h * 0.5, 0.0)
    # Four corner foot pads to widen footprint subtly and anchor visually at Y=0.0
    for sx in (-1, 1):
        for sz in (-1, 1):
            _bm_box(bm_dark, 0.075, 0.014, 0.075, sx * (w * 0.5 - 0.042), 0.007, sz * (d * 0.5 - 0.042))
    top_y = h - hood_h
    if hood_h > 0.0:
        _bm_box(bm_body, w * hood_scale, hood_h, d * 0.58, 0.0, top_y + hood_h * 0.5, -d * 0.08)
        # Front cable gland plate cap
        _bm_box(bm_dark, w * hood_scale - 0.02, 0.014, d * 0.56, 0.0, h - 0.007, -d * 0.08)
    return plinth_h, top_y


def _finalize_and_export(
    asset_key: str,
    root: bpy.types.Object,
    extras_base: dict[str, Any],
    lod1_color: tuple[float, float, float, float],
    lod1_accent: tuple[float, float, float, float],
    skip_thumbs: bool = False,
    save_blend_file: bool = True,
) -> dict[str, Any]:
    """Save .blend, export LOD0/LOD1/LOD2 GLBs to build & public dirs, render WebP thumbs."""
    scene_extras = dict(extras_base)
    scene_extras.update({
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "facility",
        "mountReference": "floor",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
    })
    C.set_scene_extras(scene_extras)

    # Sync bbox before applying modifiers
    bpy.context.view_layer.update()
    mn, mx, exact_dims = C.compute_gltf_bbox(root)
    bpy.context.scene["dimensionsM"] = exact_dims

    # Export LOD0 with compact WebP quality 74 to keep total <= 6.5 MB
    C.batch_apply_all_modifiers_and_transforms(root)
    bpy.context.view_layer.update()
    mn, mx, exact_dims = C.compute_gltf_bbox(root)
    bpy.context.scene["dimensionsM"] = exact_dims

    # Verify floor grounding strictly Y_min == 0.000
    assert abs(mn[1]) < 0.001, f"{asset_key}: floor minY={mn[1]} != 0.0"

    # Center X/Z footprint strictly at (0.0000, 0.0000) so front bezels/E-stops never trip +-5mm rule
    cx_off = (mn[0] + mx[0]) * 0.5
    cz_off = (mn[2] + mx[2]) * 0.5
    if abs(cx_off) > 0.0005 or abs(cz_off) > 0.0005:
        shift_bl = Vector((-cx_off, cz_off, 0.0))
        for child in root.children:
            child.location += shift_bl
        bpy.context.view_layer.update()
        mn, mx, exact_dims = C.compute_gltf_bbox(root)

    bpy.context.scene["dimensionsM"] = exact_dims
    scene_extras["dimensionsM"] = exact_dims

    # Save .blend AFTER centering & syncing exact dimensionsM
    if save_blend_file:
        C.save_blend(f"room_facilities/{asset_key}.blend")

    paths_lod0: list[Path] = []
    first: Path | None = None
    for d in (C.BUILD_GLB_DIR, C.PUBLIC_GLB_DIR):
        p = d / f"{asset_key}.glb"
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
                export_image_quality=74,
                export_draco_mesh_compression_enable=False,
                use_selection=False,
            )
            first = p
        else:
            p.write_bytes(first.read_bytes())
        paths_lod0.append(p)

    # Count tris & bytes
    tri_count = sum(len(o.data.polygons) * 2 if any(len(p.vertices) == 4 for p in o.data.polygons) else sum(max(1, len(p.vertices) - 2) for p in o.data.polygons)
                    for o in bpy.data.objects if o.type == "MESH")
    size_lod0 = paths_lod0[1].stat().st_size

    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5
    dims_t = (exact_dims[0], exact_dims[1], exact_dims[2])

    # Render Cycles CPU WebP thumbnails directly from LOD0 scene BEFORE clearing for LOD1/2
    thumb_bytes = 0
    if not skip_thumbs:
        C.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        w, h, d = dims_t
        span = max(w, h, d)
        ortho_h = 512
        ortho_w = max(256, int(ortho_h * min(1.0, max(0.35, w / max(h, 0.01)))))

        # Front ortho (transparent WebP)
        C.setup_studio_render(ortho_w, ortho_h, samples=8, transparent=True)
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 80
        C.add_three_point_lights((cx, cy, cz), max(0.8, span))
        pf = C.render_view(C.THUMB_DIR / f"{asset_key}_front.webp", (cx, cy, cz + d * 1.9 + 1.0), (cx, cy, cz), ortho_scale=h * 1.08)
        pr = C.render_view(C.THUMB_DIR / f"{asset_key}_rear.webp", (cx, cy, cz - d * 1.9 - 1.0), (cx, cy, cz), ortho_scale=h * 1.08)

        # 45-degree hero thumb (512x512 exact, WebP q=76)
        C.setup_studio_render(512, 512, samples=10, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 76
        C.add_three_point_lights((cx, cy, cz), max(0.8, span))
        dist = max(2.2, span * 2.05)
        pt = C.render_view(C.THUMB_DIR / f"{asset_key}_thumb.webp",
                           (cx + dist * 0.56, cy + dist * 0.24, cz + dist * 0.80), (cx, cy, cz), lens=48.0)
        thumb_bytes = pf.stat().st_size + pr.stat().st_size + pt.stat().st_size

    # Export LOD1 (shell + accent strip/door detail, 2 solid mats, exact bbox)
    sub_boxes = [
        ((dims_t[0] * 0.78, 0.045, 0.012), (cx, dims_t[1] * 0.88, mx[2] - 0.006), lod1_accent),
        ((dims_t[0] * 0.56, dims_t[1] * 0.14, 0.010), (cx, dims_t[1] * 0.64, mx[2] - 0.005), (0.04, 0.12, 0.18, 1.0)),
    ]
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD1", dims_t, (cx, cy, cz), lod1_color, scene_extras, sub_boxes=sub_boxes)
    # Export LOD2 (single box, 1 solid mat, exact bbox)
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD2", dims_t, (cx, cy, cz), lod1_color, scene_extras)

    size_lod1 = (C.PUBLIC_GLB_DIR / "lod1" / f"{asset_key}.glb").stat().st_size
    size_lod2 = (C.PUBLIC_GLB_DIR / "lod2" / f"{asset_key}.glb").stat().st_size
    return {
        "key": asset_key,
        "dims": dims_t,
        "lod0_kb": round(size_lod0 / 1024, 1),
        "lod1_kb": round(size_lod1 / 1024, 1),
        "lod2_kb": round(size_lod2 / 1024, 1),
        "thumb_kb": round(thumb_bytes / 1024, 1),
        "total_kb": round((size_lod0 + size_lod1 + size_lod2 + thumb_bytes) / 1024, 1),
    }


def _shared_mats(prefix: str, body_rgb: tuple[int, int, int], door_rgb: tuple[int, int, int],
                 accent_rgb: tuple[int, int, int], body_metal: float = 0.40,
                 body_rough: float = 0.46, door_brushed: bool = False,
                 seed: int = 1) -> dict[str, bpy.types.Material]:
    """Build strictly <= 6 static materials + 1 dynamic LED material."""
    return {
        "body": make_rp_textured_mat(f"MAT_{prefix}_BODY", f"rp_{prefix}_body", body_rgb,
                                     roughness=body_rough, metallic=body_metal, seed=seed),
        "door": C.make_solid_pbr(f"MAT_{prefix}_DOOR", _rgb(*door_rgb), metallic=0.35 if door_brushed else 0.25,
                                 roughness=0.38 if door_brushed else 0.44),
        "dark": C.make_solid_pbr(f"MAT_{prefix}_DARK", _rgb(36, 42, 52), metallic=0.30, roughness=0.58),
        "accent": C.make_solid_pbr(f"MAT_{prefix}_ACCENT", _rgb(*accent_rgb), metallic=0.22, roughness=0.36),
        "screen": C.make_solid_pbr("MAT_HMI_SCREEN_DARK", _rgb(20, 42, 60), metallic=0.12, roughness=0.24,
                                   emissive=(0.05, 0.28, 0.42), emissive_strength=0.55),
        "led": C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(32, 46, 58), metallic=0.10, roughness=0.28),
    }


# ---------------------------------------------------------------------------
# 1. Tower Modular UPS (6 distinct vendor models)
# ---------------------------------------------------------------------------

UPS_SPECS: list[dict[str, Any]] = [
    {
        "key": "room_ups_kebos", "vendor": "kebos", "family": "KEBOS Modular UPS",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 0.90, "pwr_mods": 4,
        "body_rgb": (62, 68, 78), "door_rgb": (176, 181, 186), "accent_rgb": (218, 118, 22),
        "style": "kebos", "hood_h": 0.08, "handle": "t_handle", "hinge_side": "left",
    },
    {
        "key": "room_ups_vertiv", "vendor": "vertiv", "family": "Vertiv Liebert APM/EXM",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 1.00, "pwr_mods": 5,
        "body_rgb": (48, 52, 60), "door_rgb": (58, 64, 74), "accent_rgb": (222, 102, 26),
        "style": "vertiv", "hood_h": 0.0, "handle": "bar", "hinge_side": "left",
    },
    {
        "key": "room_ups_schneider", "vendor": "schneider", "family": "Schneider Galaxy/Symmetra",
        "dim_status": "pending_verification", "w": 0.70, "h": 2.05, "d": 0.95, "pwr_mods": 6,
        "body_rgb": (64, 70, 78), "door_rgb": (198, 203, 206), "accent_rgb": (36, 168, 76),
        "style": "schneider", "hood_h": 0.09, "handle": "flush", "hinge_side": "right",
    },
    {
        "key": "room_ups_huawei", "vendor": "huawei", "family": "Huawei UPS5000-E/H",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 0.95, "pwr_mods": 5,
        "body_rgb": (176, 182, 188), "door_rgb": (64, 70, 78), "accent_rgb": (196, 36, 46),
        "style": "huawei", "hood_h": 0.06, "handle": "flush", "hinge_side": "left",
    },
    {
        "key": "room_ups_eaton", "vendor": "eaton", "family": "Eaton 93PM",
        "dim_status": "pending_verification", "w": 0.60, "h": 1.98, "d": 0.98, "pwr_mods": 4,
        "body_rgb": (54, 62, 74), "door_rgb": (78, 86, 98), "accent_rgb": (24, 118, 202),
        "style": "eaton", "hood_h": 0.07, "handle": "cam_latch", "hinge_side": "left",
    },
    {
        "key": "room_ups_generic", "vendor": "generic", "family": "Generic Tower UPS",
        "dim_status": "generic_standard", "w": 0.60, "h": 2.00, "d": 0.90, "pwr_mods": 4,
        "body_rgb": (72, 78, 88), "door_rgb": (96, 104, 114), "accent_rgb": (58, 128, 178),
        "style": "generic", "hood_h": 0.0, "handle": "t_handle", "hinge_side": "left",
    },
]


def build_ups(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    clear_rp_scene()
    root = C.create_root()
    w, h, d = spec["w"], spec["h"], spec["d"]
    style = spec["style"]
    mats = _shared_mats(style, spec["body_rgb"], spec["door_rgb"], spec["accent_rgb"], seed=hash(spec["key"]) % 97)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_int_door = bmesh.new()
    bm_int_acc = bmesh.new()
    bm_door = bmesh.new()
    bm_door_dark = bmesh.new()
    bm_acc = bmesh.new()

    plinth_h, top_y = _add_plinth_and_top(bm_body, bm_dark, w, h, d, plinth_h=0.10, hood_h=spec["hood_h"])
    body_h = top_y - plinth_h
    body_cy = plinth_h + body_h * 0.5
    front_z = d * 0.5
    rear_z = -d * 0.5

    # Core cabinet shell (recessed slightly at front for door clearance so overall maxZ stays == d/2)
    door_t = 0.028
    shell_d = d - door_t - 0.012
    shell_cz = -0.020
    _bm_box(bm_body, w, body_h, shell_d, 0.0, body_cy, shell_cz)

    # Side ventilation louvers & rear exhaust louvers
    _add_louver_bank(bm_body, bm_dark, 0.0, plinth_h + body_h * 0.28, rear_z, w * 0.72, 0.42, rows=6)
    _add_louver_bank(bm_body, bm_dark, 0.0, plinth_h + body_h * 0.68, rear_z, w * 0.72, 0.36, rows=5)

    # Top cable entry plates on main roof
    _bm_box(bm_dark, w * 0.54, 0.010, 0.18, 0.0, top_y + 0.004, rear_z + 0.18)

    # Interior modular bays (recessed behind front door)
    bay_w = w - 0.09
    bay_top = top_y - 0.26
    bay_bot = plinth_h + 0.18
    n_mods = spec["pwr_mods"]
    total_slots = n_mods + 2  # power modules + bypass + ctrl
    slot_h = (bay_top - bay_bot) / total_slots
    mod_face_z = front_z - door_t - 0.010

    # Recessed interior frame reveal
    _bm_box(bm_dark, bay_w + 0.016, bay_top - bay_bot + 0.02, 0.016, 0.0, (bay_top + bay_bot) * 0.5, mod_face_z - 0.008)

    # Bypass slot (top)
    by_y = bay_top - slot_h * 0.5
    _bm_box(bm_int_door, bay_w - 0.01, slot_h - 0.014, 0.018, 0.0, by_y, mod_face_z)
    C.add_anchor("BYPASS_MOD_ANCHOR", 0.0, by_y, mod_face_z + 0.010, root, {
        "component_type": "slot_anchor", "slot_id": "BYPASS_MOD", "slot_kind": "ups_bypass",
        "orientation": "horizontal", "connection_face": "front",
        "slot_dims_m": [round(bay_w, 4), round(slot_h - 0.01, 4), 0.55],
        "accepted_fru_types": ["std_ups_bypass_module"],
        "default_fru_key": "fru_std_ups_bypass_module",
    })

    # Ctrl slot (2nd from top)
    ct_y = bay_top - slot_h * 1.5
    _bm_box(bm_int_door, bay_w - 0.01, slot_h - 0.014, 0.018, 0.0, ct_y, mod_face_z)
    C.add_anchor("CTRL_MOD_ANCHOR", 0.0, ct_y, mod_face_z + 0.010, root, {
        "component_type": "slot_anchor", "slot_id": "CTRL_MOD", "slot_kind": "ups_ctrl",
        "orientation": "horizontal", "connection_face": "front",
        "slot_dims_m": [round(bay_w, 4), round(slot_h - 0.01, 4), 0.45],
        "accepted_fru_types": ["std_ups_ctrl_module"],
        "default_fru_key": "fru_std_ups_ctrl_module",
    })

    # Power module slots PWR_MOD_01..N
    for i in range(n_mods):
        my = bay_top - slot_h * (2.5 + i)
        _bm_box(bm_body, bay_w - 0.012, slot_h - 0.014, 0.018, 0.0, my, mod_face_z)
        _bm_box(bm_dark, bay_w * 0.62, slot_h * 0.34, 0.008, -bay_w * 0.08, my, mod_face_z + 0.010)
        _bm_box(bm_int_acc, 0.018, slot_h * 0.48, 0.012, bay_w * 0.41, my, mod_face_z + 0.012)
        slot_name = f"PWR_MOD_{i + 1:02d}"
        C.add_anchor(f"{slot_name}_ANCHOR", 0.0, my, mod_face_z + 0.010, root, {
            "component_type": "slot_anchor", "slot_id": slot_name, "slot_kind": "ups_power_mod",
            "orientation": "horizontal", "connection_face": "front",
            "slot_dims_m": [round(bay_w, 4), round(slot_h - 0.01, 4), 0.62],
            "accepted_fru_types": ["std_ups_power_module", "std_ups_blank_module"],
            "default_fru_key": "fru_std_ups_power_module",
        })

    # Hinged front door (pivot strictly at left or right hinge axis)
    hx = -w * 0.5 + 0.012 if spec["hinge_side"] == "left" else w * 0.5 - 0.012
    hy = body_cy
    hz = front_z - door_t * 0.5
    door_pivot = _add_hinge_pivot("HINGE_DOOR_FRONT", hx, hy, hz, root)
    door_w = w - 0.024
    door_h = body_h - 0.028

    # Distinct industrial front door styling per vendor (handles & louvers move with door_pivot)
    if style == "kebos":
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, hy, hz, 0.032, door_h - 0.04, 0.012, w * 0.5 - 0.055, body_cy, front_z - 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, -0.02, plinth_h + 0.34, front_z + 0.001, door_w * 0.72, 0.44, rows=6)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, -0.02, plinth_h + 1.02, front_z + 0.001, door_w * 0.72, 0.56, rows=7)
        hmi_x, hmi_y, hmi_w, hmi_h = -0.04, top_y - 0.22, 0.21, 0.13
        _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.095 - hx, body_cy - 0.08 - hy, front_z - 0.004 - hz, style="t_handle")
    elif style == "vertiv":
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_door_dark, hx, hy, hz, 0.085, door_h, 0.016, -w * 0.5 + 0.068, body_cy, front_z + 0.002)
        _add_door_box(bm_acc, hx, hy, hz, 0.016, door_h * 0.78, 0.014, -w * 0.5 + 0.095, body_cy, front_z + 0.007)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.055, body_cy - 0.26, front_z + 0.001, door_w * 0.66, 0.88, rows=10)
        _add_door_box(bm_acc, hx, hy, hz, door_w * 0.62, 0.022, 0.010, 0.055, top_y - 0.09, front_z + 0.002)
        hmi_x, hmi_y, hmi_w, hmi_h = 0.055, top_y - 0.34, 0.22, 0.15
        _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.068 - hx, body_cy - hy, front_z - 0.002 - hz, style="bar")
    elif style == "schneider":
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_door_dark, hx, hy, hz, door_w * 0.60, door_h - 0.26, 0.010, 0.0, body_cy - 0.08, front_z - 0.002)
        _add_door_box(bm_acc, hx, hy, hz, door_w - 0.06, 0.026, 0.012, 0.0, top_y - 0.075, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.0, plinth_h + 0.48, front_z + 0.002, door_w * 0.52, 0.62, rows=8)
        _add_door_box(bm_door_dark, hx, hy, hz, 0.30, 0.026, 0.036, 0.0, top_y - 0.16, front_z + 0.008)
        hmi_x, hmi_y, hmi_w, hmi_h = 0.0, top_y - 0.28, 0.24, 0.14
        _add_handle(bm_door_dark, bm_acc, -w * 0.5 + 0.075 - hx, body_cy - 0.05 - hy, front_z - 0.001 - hz, style="flush")
    elif style == "huawei":
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_door_dark, hx, hy, hz, door_w * 0.72, door_h - 0.12, 0.010, 0.0, body_cy - 0.01, front_z - 0.002)
        _add_door_box(bm_acc, hx, hy, hz, door_w * 0.72, 0.016, 0.010, 0.0, top_y - 0.15, front_z + 0.003)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.0, plinth_h + 0.46, front_z + 0.002, door_w * 0.62, 0.68, rows=9)
        hmi_x, hmi_y, hmi_w, hmi_h = 0.0, top_y - 0.29, 0.25, 0.14
        _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.068 - hx, body_cy - hy, front_z - 0.002 - hz, style="flush")
    elif style == "eaton":
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, hy, hz, 0.042, door_h - 0.08, 0.018, -w * 0.5 + 0.048, body_cy, front_z + 0.003)
        _add_door_box(bm_door_dark, hx, hy, hz, door_w * 0.80, 0.34, 0.020, 0.03, top_y - 0.24, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.03, plinth_h + 0.56, front_z + 0.002, door_w * 0.72, 0.82, rows=9)
        hmi_x, hmi_y, hmi_w, hmi_h = 0.03, top_y - 0.24, 0.26, 0.16
        _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.065 - hx, body_cy - 0.12 - hy, front_z - 0.001 - hz, style="cam_latch")
    else:  # generic
        _add_door_box(bm_door, hx, hy, hz, door_w, door_h, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, hy, hz, door_w - 0.08, 0.020, 0.010, 0.0, top_y - 0.09, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.0, plinth_h + 0.42, front_z + 0.001, door_w * 0.72, 0.58, rows=7)
        _add_door_louver(bm_door, bm_door_dark, hx, hy, hz, 0.0, plinth_h + 1.08, front_z + 0.001, door_w * 0.72, 0.44, rows=5)
        hmi_x, hmi_y, hmi_w, hmi_h = 0.0, top_y - 0.28, 0.20, 0.13
        _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.070 - hx, body_cy - 0.06 - hy, front_z - 0.002 - hz, style="t_handle")

    _finish_bm("GEO_CABINET_BODY", bm_body, mats["body"], root, bevel=0.004, bevel_segs=1)
    _finish_bm("GEO_CABINET_TRIM", bm_dark, mats["dark"], root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_INTERIOR_MODULES", bm_int_door, mats["door"], root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_INTERIOR_ACCENT", bm_int_acc, mats["accent"], root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_DOOR_PANEL", bm_door, mats["door"], door_pivot, bevel=0.003, bevel_segs=1)
    _finish_bm("GEO_DOOR_TRIM", bm_door_dark, mats["dark"], door_pivot, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_DOOR_ACCENT", bm_acc, mats["accent"], door_pivot, bevel=0.001, bevel_segs=1)

    # HMI screen + brand badge + status LEDs
    bm_bezel = bmesh.new()
    _add_hmi_unit("HMI_SCREEN_MAIN", hmi_x, hmi_y, front_z + 0.004, hmi_w, hmi_h, bm_bezel, mats["screen"], root)
    _finish_bm("GEO_HMI_BEZEL", bm_bezel, mats["dark"], root, bevel=0.002, bevel_segs=1)
    _add_badge_plate(hmi_x, top_y - 0.115, front_z + 0.004, 0.16, 0.032, mats["accent"], root)

    C.add_led("STATUS_LED_PWR_SYS", hmi_x - hmi_w * 0.35, hmi_y - hmi_h * 0.5 - 0.028, front_z + 0.008,
              0.020, 0.009, 0.008, mats["led"], root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_ALARM", hmi_x - hmi_w * 0.12, hmi_y - hmi_h * 0.5 - 0.028, front_z + 0.008,
              0.020, 0.009, 0.008, mats["led"], root,
              {"component_type": "status_led", "led_channel": "alarm", "module_id": "SYS", "connection_face": "front"})

    # Keep door origin cleanly inside front face
    door_pivot.location = C.bl_pos(hx, hy, hz)

    return _finalize_and_export(
        spec["key"], root,
        {
            "vendor": spec["vendor"],
            "family": spec["family"],
            "category": "facility_ups",
            "airflowDirection": "front_to_back",
            "dimensionStatus": spec["dim_status"],
        },
        _rgb(*spec["body_rgb"]), _rgb(*spec["accent_rgb"]), skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# 2. Battery Cabinets (6 distinct vendor models)
# ---------------------------------------------------------------------------

BATTERY_SPECS: list[dict[str, Any]] = [
    {
        "key": "room_battery_kebos", "vendor": "kebos", "family": "KEBOS Battery Cabinet",
        "dim_status": "pending_verification", "w": 0.80, "h": 2.00, "d": 0.85,
        "body_rgb": (62, 68, 78), "door_rgb": (176, 181, 186), "accent_rgb": (218, 118, 22),
        "style": "kebos", "handle": "t_handle",
    },
    {
        "key": "room_battery_vertiv", "vendor": "vertiv", "family": "Vertiv Battery Cabinet",
        "dim_status": "pending_verification", "w": 0.80, "h": 2.00, "d": 0.90,
        "body_rgb": (48, 52, 60), "door_rgb": (58, 64, 74), "accent_rgb": (222, 102, 26),
        "style": "vertiv", "handle": "bar",
    },
    {
        "key": "room_battery_schneider", "vendor": "schneider", "family": "Schneider Battery Cabinet",
        "dim_status": "pending_verification", "w": 0.85, "h": 2.05, "d": 0.90,
        "body_rgb": (64, 70, 78), "door_rgb": (198, 203, 206), "accent_rgb": (36, 168, 76),
        "style": "schneider", "handle": "flush",
    },
    {
        "key": "room_battery_huawei", "vendor": "huawei", "family": "Huawei Battery Cabinet",
        "dim_status": "pending_verification", "w": 0.80, "h": 2.00, "d": 0.85,
        "body_rgb": (176, 182, 188), "door_rgb": (64, 70, 78), "accent_rgb": (196, 36, 46),
        "style": "huawei", "handle": "flush",
    },
    {
        "key": "room_battery_eaton", "vendor": "eaton", "family": "Eaton Battery Cabinet",
        "dim_status": "pending_verification", "w": 0.78, "h": 1.98, "d": 0.88,
        "body_rgb": (54, 62, 74), "door_rgb": (78, 86, 98), "accent_rgb": (24, 118, 202),
        "style": "eaton", "handle": "cam_latch",
    },
    {
        "key": "room_battery_generic", "vendor": "generic", "family": "Generic Battery Cabinet",
        "dim_status": "generic_standard", "w": 0.80, "h": 2.00, "d": 0.85,
        "body_rgb": (72, 78, 88), "door_rgb": (96, 104, 114), "accent_rgb": (58, 128, 178),
        "style": "generic", "handle": "t_handle",
    },
]


def build_battery(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    clear_rp_scene()
    root = C.create_root()
    w, h, d = spec["w"], spec["h"], spec["d"]
    style = spec["style"]
    mats = _shared_mats(f"b_{style}", spec["body_rgb"], spec["door_rgb"], spec["accent_rgb"], seed=hash(spec["key"]) % 97)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_int_door = bmesh.new()
    bm_int_acc = bmesh.new()
    bm_door = bmesh.new()
    bm_door_dark = bmesh.new()
    bm_acc = bmesh.new()

    plinth_h, top_y = _add_plinth_and_top(bm_body, bm_dark, w, h, d, plinth_h=0.10, hood_h=0.0)
    body_h = top_y - plinth_h
    body_cy = plinth_h + body_h * 0.5
    front_z = d * 0.5
    door_t = 0.026
    shell_d = d - door_t - 0.012
    _bm_box(bm_body, w, body_h, shell_d, 0.0, body_cy, -0.020)

    # Interior 4 battery shelves + DC breaker panel
    shelf_top = top_y - 0.34
    shelf_bot = plinth_h + 0.12
    shelf_h = (shelf_top - shelf_bot) / 4.0
    in_z = front_z - door_t - 0.016
    for i in range(4):
        sy = shelf_bot + shelf_h * (i + 0.5)
        # Steel shelf lip
        _bm_box(bm_dark, w - 0.08, 0.024, 0.04, 0.0, sy - shelf_h * 0.42, in_z)
        # Row of 4 battery blocks behind door
        bw = (w - 0.14) / 4.0
        for b in range(4):
            bx = -w * 0.5 + 0.07 + bw * (b + 0.5)
            _bm_box(bm_dark, bw - 0.018, shelf_h * 0.62, 0.14, bx, sy - shelf_h * 0.06, in_z - 0.08)
        # Copper/accent busbar strap across shelf (parented to root, NOT door_pivot)
        _bm_box(bm_int_acc, w - 0.18, 0.012, 0.008, 0.0, sy + shelf_h * 0.24, in_z - 0.01)
        slot_id = f"BATT_SHELF_{i + 1:02d}"
        C.add_anchor(f"{slot_id}_ANCHOR", 0.0, sy, in_z, root, {
            "component_type": "slot_anchor", "slot_id": slot_id, "slot_kind": "battery_shelf",
            "orientation": "horizontal", "connection_face": "front",
            "slot_dims_m": [round(w - 0.10, 4), round(shelf_h - 0.04, 4), round(d - 0.16, 4)],
            "accepted_fru_types": ["std_battery_shelf"],
            "default_fru_key": "fru_std_battery_shelf",
        })

    # Upper DC MCCB breaker panel (inside top bay)
    _bm_box(bm_dark, w * 0.44, 0.22, 0.024, -w * 0.16, top_y - 0.18, in_z)
    _add_mccb_handle(bm_dark, bm_int_acc, -w * 0.16, top_y - 0.18, in_z + 0.012, w=0.065, h=0.11)

    # Hinged front door
    hx = -w * 0.5 + 0.012
    hz = front_z - door_t * 0.5
    door_pivot = _add_hinge_pivot("HINGE_DOOR_FRONT", hx, body_cy, hz, root)
    dw, dh = w - 0.024, body_h - 0.026

    if style == "kebos":
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, body_cy, hz, 0.032, dh - 0.04, 0.012, w * 0.5 - 0.06, body_cy, front_z - 0.002)
        _add_door_box(bm_door_dark, hx, body_cy, hz, 0.22, 0.24, 0.016, -w * 0.16, top_y - 0.20, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, body_cy, hz, 0.0, plinth_h + 0.28, front_z + 0.001, dw * 0.72, 0.34, rows=5)
    elif style == "vertiv":
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_door_dark, hx, body_cy, hz, 0.09, dh, 0.016, -w * 0.5 + 0.072, body_cy, front_z + 0.002)
        _add_door_box(bm_acc, hx, body_cy, hz, 0.016, dh * 0.76, 0.014, -w * 0.5 + 0.10, body_cy, front_z + 0.006)
        _add_door_box(bm_acc, hx, body_cy, hz, dw * 0.62, 0.022, 0.010, 0.05, top_y - 0.09, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, body_cy, hz, 0.06, body_cy, front_z + 0.001, dw * 0.64, 0.72, rows=8)
    elif style == "schneider":
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, body_cy, hz, dw - 0.06, 0.026, 0.012, 0.0, top_y - 0.08, front_z + 0.002)
        _add_door_box(bm_door_dark, hx, body_cy, hz, dw * 0.58, dh * 0.62, 0.010, 0.0, body_cy - 0.12, front_z - 0.002)
        _add_mccb_handle(bm_door_dark, bm_acc, 0.0 - hx, top_y - 0.24 - body_cy, front_z + 0.001 - hz, w=0.075, h=0.12)
    elif style == "huawei":
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_door_dark, hx, body_cy, hz, dw * 0.74, dh - 0.10, 0.010, 0.0, body_cy, front_z - 0.002)
        _add_door_box(bm_acc, hx, body_cy, hz, dw * 0.74, 0.016, 0.010, 0.0, top_y - 0.14, front_z + 0.003)
        _add_door_louver(bm_door, bm_door_dark, hx, body_cy, hz, 0.0, plinth_h + 0.34, front_z + 0.002, dw * 0.62, 0.42, rows=6)
    elif style == "eaton":
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, body_cy, hz, 0.042, dh - 0.08, 0.016, -w * 0.5 + 0.048, body_cy, front_z + 0.003)
        _add_door_box(bm_door_dark, hx, body_cy, hz, dw * 0.76, 0.24, 0.018, 0.03, top_y - 0.21, front_z + 0.002)
        _add_door_louver(bm_door, bm_door_dark, hx, body_cy, hz, 0.03, plinth_h + 0.38, front_z + 0.001, dw * 0.70, 0.46, rows=6)
    else:
        _add_door_box(bm_door, hx, body_cy, hz, dw, dh, door_t, 0.0, body_cy, hz)
        _add_door_box(bm_acc, hx, body_cy, hz, dw - 0.08, 0.018, 0.010, 0.0, top_y - 0.09, front_z + 0.002)
        _add_door_box(bm_door_dark, hx, body_cy, hz, 0.24, 0.22, 0.014, 0.0, top_y - 0.28, front_z + 0.001)
        _add_door_louver(bm_door, bm_door_dark, hx, body_cy, hz, 0.0, plinth_h + 0.32, front_z + 0.001, dw * 0.72, 0.40, rows=5)

    _add_handle(bm_door_dark, bm_acc, w * 0.5 - 0.075 - hx, body_cy - 0.06 - body_cy, front_z - 0.002 - hz, style=spec["handle"])

    _finish_bm("GEO_CABINET_BODY", bm_body, mats["body"], root, bevel=0.004, bevel_segs=1)
    _finish_bm("GEO_CABINET_TRIM", bm_dark, mats["dark"], root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_INTERIOR_MODULES", bm_int_door, mats["door"], root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_INTERIOR_ACCENT", bm_int_acc, mats["accent"], root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_DOOR_PANEL", bm_door, mats["door"], door_pivot, bevel=0.003, bevel_segs=1)
    _finish_bm("GEO_DOOR_TRIM", bm_door_dark, mats["dark"], door_pivot, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_DOOR_ACCENT", bm_acc, mats["accent"], door_pivot, bevel=0.001, bevel_segs=1)

    _add_badge_plate(0.0, top_y - 0.10, front_z + 0.004, 0.18, 0.032, mats["accent"], root)
    C.add_led("STATUS_LED_PWR_BATT", w * 0.26, top_y - 0.10, front_z + 0.006,
              0.020, 0.009, 0.008, mats["led"], root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "BATT", "connection_face": "front"})

    return _finalize_and_export(
        spec["key"], root,
        {
            "vendor": spec["vendor"],
            "family": spec["family"],
            "category": "facility_battery",
            "airflowDirection": "none",
            "dimensionStatus": spec["dim_status"],
        },
        _rgb(*spec["body_rgb"]), _rgb(*spec["accent_rgb"]), skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# 3. Power Distribution Frames / 列头柜 (5 distinct vendor models)
# ---------------------------------------------------------------------------

PDF_SPECS: list[dict[str, Any]] = [
    {
        "key": "room_pdf_kebos", "vendor": "kebos", "family": "KEBOS Column PDF",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 0.80,
        "body_rgb": (64, 70, 80), "accent_rgb": (218, 118, 22), "style": "kebos", "hood_h": 0.09,
    },
    {
        "key": "room_pdf_schneider", "vendor": "schneider", "family": "Schneider Column PDF",
        "dim_status": "pending_verification", "w": 0.70, "h": 2.05, "d": 0.85,
        "body_rgb": (192, 198, 202), "accent_rgb": (36, 168, 76), "style": "schneider", "hood_h": 0.11,
    },
    {
        "key": "room_pdf_vertiv", "vendor": "vertiv", "family": "Vertiv Column PDF",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 0.90,
        "body_rgb": (50, 56, 64), "accent_rgb": (222, 102, 26), "style": "vertiv", "hood_h": 0.08,
    },
    {
        "key": "room_pdf_huawei", "vendor": "huawei", "family": "Huawei Column PDF",
        "dim_status": "pending_verification", "w": 0.60, "h": 2.00, "d": 0.85,
        "body_rgb": (176, 182, 188), "accent_rgb": (196, 36, 46), "style": "huawei", "hood_h": 0.07,
    },
    {
        "key": "room_pdf_generic", "vendor": "generic", "family": "Generic Column PDF",
        "dim_status": "generic_standard", "w": 0.60, "h": 2.00, "d": 0.80,
        "body_rgb": (74, 80, 90), "accent_rgb": (58, 128, 178), "style": "generic", "hood_h": 0.06,
    },
]


def build_pdf(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    clear_rp_scene()
    root = C.create_root()
    w, h, d = spec["w"], spec["h"], spec["d"]
    style = spec["style"]
    # Strictly 6 static mats: body, dark, red(A), blue(B), screen, accent(brand header) -> LEDs share screen/dark? No, keep 6 static + 1 LED!
    mat_body = make_rp_textured_mat(f"MAT_PDF_{style}_BODY", f"rp_pdf_{style}_body", spec["body_rgb"],
                                    roughness=0.45, metallic=0.38, seed=hash(spec["key"]) % 97)
    mat_dark = C.make_solid_pbr(f"MAT_PDF_{style}_DARK", _rgb(36, 42, 52), metallic=0.30, roughness=0.56)
    mat_a = C.make_solid_pbr("MAT_BUS_A_RED", _rgb(186, 42, 42), metallic=0.18, roughness=0.38)
    mat_b = C.make_solid_pbr("MAT_BUS_B_BLUE", _rgb(32, 92, 192), metallic=0.18, roughness=0.38)
    mat_scr = C.make_solid_pbr("MAT_HMI_SCREEN_DARK", _rgb(20, 42, 60), metallic=0.12, roughness=0.24,
                               emissive=(0.05, 0.28, 0.42), emissive_strength=0.55)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(32, 46, 58), metallic=0.10, roughness=0.28)
    mat_acc = C.make_solid_pbr(f"MAT_PDF_{style}_ACC", _rgb(*spec["accent_rgb"]), metallic=0.22, roughness=0.36)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_a = bmesh.new()
    bm_b = bmesh.new()
    bm_acc = bmesh.new()

    plinth_h, top_y = _add_plinth_and_top(bm_body, bm_dark, w, h, d, plinth_h=0.10, hood_h=spec["hood_h"], hood_scale=0.68)
    body_h = top_y - plinth_h
    body_cy = plinth_h + body_h * 0.5
    front_z = d * 0.5
    _bm_box(bm_body, w, body_h, d - 0.016, 0.0, body_cy, -0.008)

    # Dual A/B colored vertical zone fascias (left = A Red, right = B Blue)
    zone_w = w * 0.40
    zone_h = body_h * 0.68
    zone_cy = plinth_h + body_h * 0.42
    ax, bx = -w * 0.23, w * 0.23

    _bm_box(bm_dark, zone_w, zone_h, 0.016, ax, zone_cy, front_z - 0.004)
    _bm_box(bm_dark, zone_w, zone_h, 0.016, bx, zone_cy, front_z - 0.004)
    # Distinct A (red) / B (blue) zone border bars
    _bm_box(bm_a, zone_w, 0.032, 0.018, ax, zone_cy + zone_h * 0.5 - 0.016, front_z + 0.001)
    _bm_box(bm_a, 0.018, zone_h, 0.018, ax - zone_w * 0.5 + 0.009, zone_cy, front_z + 0.001)
    _bm_b = bm_b
    _bm_box(_bm_b, zone_w, 0.032, 0.018, bx, zone_cy + zone_h * 0.5 - 0.016, front_z + 0.001)
    _bm_box(_bm_b, 0.018, zone_h, 0.018, bx + zone_w * 0.5 - 0.009, zone_cy, front_z + 0.001)

    # Brand header trim + MCCB handles inside A/B zones
    _bm_box(bm_acc, w - 0.06, 0.026, 0.014, 0.0, top_y - 0.065, front_z + 0.001)
    _add_mccb_handle(bm_dark, bm_a, ax, zone_cy + zone_h * 0.22, front_z + 0.003, w=0.064, h=0.115)
    _add_mccb_handle(bm_dark, bm_b, bx, zone_cy + zone_h * 0.22, front_z + 0.003, w=0.064, h=0.115)

    # MCB banks (recessed miniature breaker rows) + slot anchors
    for bank_idx, (zx, bm_zone) in enumerate(((ax, bm_a), (bx, bm_b)), start=1):
        bank_y = zone_cy - zone_h * 0.16
        for row in range(3):
            ry = bank_y + (row - 1) * 0.145
            _bm_box(bm_body, zone_w * 0.78, 0.095, 0.012, zx, ry, front_z + 0.002)
            for col in range(4):
                cx_t = zx - zone_w * 0.26 + col * (zone_w * 0.173)
                _bm_box(bm_zone, 0.016, 0.036, 0.016, cx_t, ry, front_z + 0.008)
        slot_id = f"MCB_BANK_{bank_idx:02d}"
        C.add_anchor(f"{slot_id}_ANCHOR", zx, bank_y, front_z + 0.012, root, {
            "component_type": "slot_anchor", "slot_id": slot_id, "slot_kind": "mccb_bay",
            "orientation": "vertical", "connection_face": "front",
            "slot_dims_m": [round(zone_w * 0.80, 4), 0.44, 0.18],
            "accepted_fru_types": [],
        })

    # Distinct upper HMI meter geometry per vendor
    if style == "vertiv":
        _add_hmi_unit("HMI_SCREEN_A", 0.0, top_y - 0.19, front_z, 0.19, 0.095, bm_dark, mat_scr, root)
        _add_hmi_unit("HMI_SCREEN_B", 0.0, top_y - 0.34, front_z, 0.19, 0.095, bm_dark, mat_scr, root)
    else:
        _add_hmi_unit("HMI_SCREEN_A", ax, top_y - 0.24, front_z, 0.16, 0.105, bm_dark, mat_scr, root)
        _add_hmi_unit("HMI_SCREEN_B", bx, top_y - 0.24, front_z, 0.16, 0.105, bm_dark, mat_scr, root)

    _add_badge_plate(0.0, top_y - 0.11, front_z + 0.004, 0.16, 0.028, mat_acc, root)
    C.add_led("STATUS_LED_PWR_A", ax, top_y - 0.145, front_z + 0.006, 0.018, 0.008, 0.008, mat_led, root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "BUS_A", "connection_face": "front"})
    C.add_led("STATUS_LED_PWR_B", bx, top_y - 0.145, front_z + 0.006, 0.018, 0.008, 0.008, mat_led, root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "BUS_B", "connection_face": "front"})

    # Keep total static mats <= 6: merge brand accent into body or keep 6 static (body, dark, red, blue, screen, acc)
    _finish_bm("GEO_CABINET_BODY", bm_body, mat_body, root, bevel=0.004, bevel_segs=1)
    _finish_bm("GEO_CABINET_TRIM", bm_dark, mat_dark, root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_ZONE_A_RED", bm_a, mat_a, root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_ZONE_B_BLUE", bm_b, mat_b, root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_BRAND_ACCENT", bm_acc, mat_acc, root, bevel=0.001, bevel_segs=1)

    return _finalize_and_export(
        spec["key"], root,
        {
            "vendor": spec["vendor"],
            "family": spec["family"],
            "category": "facility_pdf",
            "airflowDirection": "none",
            "dimensionStatus": spec["dim_status"],
        },
        _rgb(*spec["body_rgb"]), _rgb(*spec["accent_rgb"]), skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# 4. Room PDU / 配电柜 (4 distinct heavy transformer switchgear models)
# ---------------------------------------------------------------------------

PDU_SPECS: list[dict[str, Any]] = [
    {
        "key": "room_pdu_schneider", "vendor": "schneider", "family": "Schneider Room PDU",
        "dim_status": "pending_verification", "w": 1.00, "h": 2.05, "d": 0.95,
        "body_rgb": (190, 196, 200), "door_rgb": (176, 182, 188), "accent_rgb": (36, 168, 76),
        "style": "schneider", "hood_h": 0.12,
    },
    {
        "key": "room_pdu_vertiv", "vendor": "vertiv", "family": "Vertiv Room PDU",
        "dim_status": "pending_verification", "w": 0.95, "h": 2.00, "d": 1.00,
        "body_rgb": (48, 54, 62), "door_rgb": (60, 66, 76), "accent_rgb": (222, 102, 26),
        "style": "vertiv", "hood_h": 0.10,
    },
    {
        "key": "room_pdu_huawei", "vendor": "huawei", "family": "Huawei Room PDU",
        "dim_status": "pending_verification", "w": 0.95, "h": 2.00, "d": 0.95,
        "body_rgb": (174, 180, 186), "door_rgb": (66, 72, 82), "accent_rgb": (196, 36, 46),
        "style": "huawei", "hood_h": 0.08,
    },
    {
        "key": "room_pdu_generic", "vendor": "generic", "family": "Generic Room PDU",
        "dim_status": "generic_standard", "w": 0.90, "h": 2.00, "d": 0.90,
        "body_rgb": (70, 76, 86), "door_rgb": (92, 100, 110), "accent_rgb": (218, 174, 34),
        "style": "generic", "hood_h": 0.08,
    },
]


def build_pdu(spec: dict[str, Any], skip_thumbs: bool = False) -> dict[str, Any]:
    clear_rp_scene()
    root = C.create_root()
    w, h, d = spec["w"], spec["h"], spec["d"]
    style = spec["style"]
    mat_body = make_rp_textured_mat(f"MAT_PDU_{style}_BODY", f"rp_pdu_{style}_body", spec["body_rgb"],
                                    roughness=0.46, metallic=0.40, seed=hash(spec["key"]) % 97)
    mat_dark = C.make_solid_pbr(f"MAT_PDU_{style}_DARK", _rgb(36, 42, 52), metallic=0.30, roughness=0.56)
    mat_door = C.make_solid_pbr(f"MAT_PDU_{style}_DOOR", _rgb(*spec["door_rgb"]), metallic=0.32, roughness=0.44)
    mat_red = C.make_solid_pbr("MAT_ESTOP_RED", _rgb(202, 34, 34), metallic=0.14, roughness=0.36)
    mat_yel = C.make_solid_pbr("MAT_ESTOP_YELLOW", _rgb(218, 178, 32), metallic=0.14, roughness=0.40)
    mat_scr = C.make_solid_pbr("MAT_HMI_SCREEN_DARK", _rgb(20, 42, 60), metallic=0.12, roughness=0.24,
                               emissive=(0.05, 0.28, 0.42), emissive_strength=0.55)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(32, 46, 58), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_door_l = bmesh.new()
    bm_door_r = bmesh.new()
    bm_door_l_dark = bmesh.new()
    bm_door_r_dark = bmesh.new()
    bm_red = bmesh.new()
    bm_yel = bmesh.new()

    plinth_h, top_y = _add_plinth_and_top(bm_body, bm_dark, w, h, d, plinth_h=0.12, hood_h=spec["hood_h"], hood_scale=0.76)
    body_h = top_y - plinth_h
    body_cy = plinth_h + body_h * 0.5
    front_z = d * 0.5
    rear_z = -d * 0.5
    door_t = 0.028
    _bm_box(bm_body, w, body_h, d - door_t - 0.012, 0.0, body_cy, -0.020)

    # Rear transformer cooling louver banks
    _add_louver_bank(bm_body, bm_dark, 0.0, plinth_h + body_h * 0.30, rear_z, w * 0.78, 0.48, rows=7)
    _add_louver_bank(bm_body, bm_dark, 0.0, plinth_h + body_h * 0.72, rear_z, w * 0.78, 0.42, rows=6)

    # Dual hinged doors HINGE_DOOR_L / HINGE_DOOR_R pivoting at outer left/right edges
    hx_l = -w * 0.5 + 0.012
    hx_r = w * 0.5 - 0.012
    hz = front_z - door_t * 0.5
    piv_l = _add_hinge_pivot("HINGE_DOOR_L", hx_l, body_cy, hz, root)
    piv_r = _add_hinge_pivot("HINGE_DOOR_R", hx_r, body_cy, hz, root)

    leaf_w = (w - 0.036) * 0.5
    leaf_h = body_h - 0.028
    cx_l = -leaf_w * 0.5 - 0.004
    cx_r = leaf_w * 0.5 + 0.004

    _add_door_box(bm_door_l, hx_l, body_cy, hz, leaf_w, leaf_h, door_t, cx_l, body_cy, hz)
    _add_door_box(bm_door_r, hx_r, body_cy, hz, leaf_w, leaf_h, door_t, cx_r, body_cy, hz)

    # Lower heavy louver vents on both doors (parented to respective door pivots)
    _add_door_louver(bm_door_l, bm_door_l_dark, hx_l, body_cy, hz, cx_l, plinth_h + 0.38, front_z + 0.001, leaf_w * 0.74, 0.44, rows=6)
    _add_door_louver(bm_door_r, bm_door_r_dark, hx_r, body_cy, hz, cx_r, plinth_h + 0.38, front_z + 0.001, leaf_w * 0.74, 0.44, rows=6)

    # Center latch handles (cam-latch on Vertiv, flush on Huawei, T-handle on Schneider/Generic)
    h_style = "cam_latch" if style == "vertiv" else ("flush" if style == "huawei" else "t_handle")
    _add_handle(bm_door_l_dark, None, -0.055 - hx_l, -0.08, front_z - 0.002 - hz, style=h_style)
    _add_handle(bm_door_r_dark, None, 0.055 - hx_r, -0.08, front_z - 0.002 - hz, style=h_style)

    # Prominent E-stop button with yellow protective collar
    if style == "vertiv":
        estop_x, estop_y = cx_r + 0.04, top_y - 0.42
        hmi_x, hmi_y = cx_r - 0.02, top_y - 0.24
    elif style == "huawei":
        estop_x, estop_y = 0.0, top_y - 0.44
        hmi_x, hmi_y = 0.0, top_y - 0.25
    else:
        estop_x, estop_y = cx_r, top_y - 0.28
        hmi_x, hmi_y = cx_l, top_y - 0.28

    _add_estop(bm_dark, bm_red, bm_yel, estop_x, estop_y, front_z + 0.002)
    _add_hmi_unit("HMI_SCREEN_MAIN", hmi_x, hmi_y, front_z + 0.004, 0.22, 0.14, bm_dark, mat_scr, root)
    _add_badge_plate(0.0, top_y - 0.09, front_z + 0.004, 0.22, 0.036, mat_yel, root)

    C.add_led("STATUS_LED_PWR_MAIN", hmi_x - 0.08, hmi_y - 0.10, front_z + 0.008, 0.022, 0.010, 0.008, mat_led, root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "MAIN", "connection_face": "front"})
    C.add_led("STATUS_LED_ALARM", hmi_x - 0.03, hmi_y - 0.10, front_z + 0.008, 0.022, 0.010, 0.008, mat_led, root,
              {"component_type": "status_led", "led_channel": "alarm", "module_id": "MAIN", "connection_face": "front"})

    _finish_bm("GEO_CABINET_BODY", bm_body, mat_body, root, bevel=0.004, bevel_segs=1)
    _finish_bm("GEO_CABINET_TRIM", bm_dark, mat_dark, root, bevel=0.002, bevel_segs=1)
    _finish_bm("GEO_DOOR_LEFT", bm_door_l, mat_door, piv_l, bevel=0.003, bevel_segs=1)
    _finish_bm("GEO_DOOR_LEFT_TRIM", bm_door_l_dark, mat_dark, piv_l, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_DOOR_RIGHT", bm_door_r, mat_door, piv_r, bevel=0.003, bevel_segs=1)
    _finish_bm("GEO_DOOR_RIGHT_TRIM", bm_door_r_dark, mat_dark, piv_r, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_ESTOP_RED", bm_red, mat_red, root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_ESTOP_COLLAR", bm_yel, mat_yel, root, bevel=0.001, bevel_segs=1)

    return _finalize_and_export(
        spec["key"], root,
        {
            "vendor": spec["vendor"],
            "family": spec["family"],
            "category": "facility_pdu",
            "airflowDirection": "front_to_back",
            "dimensionStatus": spec["dim_status"],
        },
        _rgb(*spec["body_rgb"]), _rgb(*spec["accent_rgb"]), skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# .blend gate validator for our 21 generated assets
# ---------------------------------------------------------------------------

def validate_generated_blends(keys: list[str]) -> int:
    errors: list[str] = []
    for key in keys:
        path = BLEND_OUT_DIR / f"{key}.blend"
        if not path.exists():
            errors.append(f"{key}: missing {path}")
            continue
        bpy.ops.wm.open_mainfile(filepath=str(path))
        scene = bpy.context.scene
        if scene.unit_settings.system != "METRIC" or abs(scene.unit_settings.scale_length - 1.0) > 1e-6:
            errors.append(f"{key}: unit_settings must be METRIC 1.0")
        roots = [o for o in bpy.data.objects if o.parent is None]
        if len(roots) != 1 or roots[0].name != "NEXORA_ASSET_ROOT":
            errors.append(f"{key}: expected single root NEXORA_ASSET_ROOT, got {[r.name for r in roots]}")
        seen: set[str] = set()
        for o in bpy.data.objects:
            if o.name in seen:
                errors.append(f"{key}: duplicate object name {o.name}")
            seen.add(o.name)
            if len(o.name) > 4 and o.name[-4] == "." and o.name[-3:].isdigit():
                errors.append(f"{key}: Blender numeric suffix on {o.name}")
            if any(abs(s - 1.0) > 1e-4 for s in o.scale):
                errors.append(f"{key}: unapplied scale on {o.name}: {tuple(o.scale)}")
            if o.type == "MESH":
                if len(o.data.uv_layers) == 0:
                    errors.append(f"{key}: mesh {o.name} missing TEXCOORD_0")
                if len(o.data.materials) == 0:
                    errors.append(f"{key}: mesh {o.name} missing material")
    if errors:
        for e in errors:
            print("BLEND ERR", e)
        return 1
    print(f"Validated {len(keys)} room-power .blend files: PASS")
    return 0


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="", help="Comma-separated asset keys to build")
    p.add_argument("--skip-thumbs", action="store_true")
    p.add_argument("--validate-blend", action="store_true")
    return p.parse_args(argv)


def main() -> None:
    args = parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}

    tasks = []
    for s in UPS_SPECS:
        tasks.append((s["key"], build_ups, s))
    for s in BATTERY_SPECS:
        tasks.append((s["key"], build_battery, s))
    for s in PDF_SPECS:
        tasks.append((s["key"], build_pdf, s))
    for s in PDU_SPECS:
        tasks.append((s["key"], build_pdu, s))

    if only:
        tasks = [t for t in tasks if t[0] in only]

    results = []
    for key, fn, spec in tasks:
        print(f"[build_room_power] Building {key}...")
        res = fn(spec, skip_thumbs=args.skip_thumbs)
        results.append(res)
        print(
            f"  OK {key}: dims={res['dims']} "
            f"LOD0={res['lod0_kb']}KB LOD1={res['lod1_kb']}KB LOD2={res['lod2_kb']}KB "
            f"thumbs={res['thumb_kb']}KB total={res['total_kb']}KB"
        )

    tot_kb = sum(r["total_kb"] for r in results)
    print(f"\nBuilt {len(results)} assets. Total added (GLB + LOD1/2 + WebP thumbs): {tot_kb / 1024:.2f} MB")

    if args.validate_blend:
        rc = validate_generated_blends([r["key"] for r in results])
        if rc != 0:
            sys.exit(rc)


if __name__ == "__main__":
    main()
