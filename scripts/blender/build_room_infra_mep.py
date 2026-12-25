"""Build Phase 4 modular cable trays, cold aisle containment, room structure/ops,
MEP fire props, and v3.1 building exterior upgrades (25 assets total).

Specs: docs/plans/rackvision_3d_blender_asset_and_slot_spec.md (§2.2, §4.4, §9.2, §11)

Usage:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background \
      --python scripts/blender/build_room_infra_mep.py -- [--no-thumbs] [--only key1,key2]

IMPORTANT:
  - NEVER call bpy.ops.wm.read_factory_settings().
  - Self-contained: generates compact 256px WebP-exported procedural PBR textures in memory via numpy.
  - Uses Cycles CPU for direct WebP thumbnail & ortho front/rear renders.
  - Keeps total output compact (target <= 5.5 MB including LOD1/LOD2 & WebP thumbnails).
  - Exports to both assets/build/glb/ and public/assets/3d/ with exact byte parity.
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

ASSET_VERSION = "3.1.0"
THUMB_DIR = C.THUMB_DIR
BLEND_DIR = C.SRC_BLEND_DIR

# ---------------------------------------------------------------------------
# Compact procedural numpy textures (256x256, packed into GLB as WebP q=75)
# ---------------------------------------------------------------------------
_PROC_IMG_CACHE: dict[str, bpy.types.Image] = {}


def _reset_local_cache() -> None:
    _PROC_IMG_CACHE.clear()


def _np_to_image(name: str, arr_rgba: np.ndarray, colorspace: str = "sRGB") -> bpy.types.Image:
    """Create a packed Blender Image from a (H, W, 4) float32 array in [0, 1]."""
    key = f"{name}|{colorspace}"
    cached = _PROC_IMG_CACHE.get(key)
    if cached is not None and cached.name in bpy.data.images:
        return cached
    h, w, _ = arr_rgba.shape
    img = bpy.data.images.new(name=name, width=w, height=h, alpha=True, float_buffer=False)
    img.colorspace_settings.name = colorspace
    # Blender expects flat bottom-to-top RGBA floats
    img.pixels.foreach_set(np.clip(arr_rgba, 0.0, 1.0).astype(np.float32).ravel())
    img.pack()
    _PROC_IMG_CACHE[key] = img
    return img


def _make_brushed_rgba(base_rgb: tuple[float, float, float], grain: float = 0.04,
                       size: int = 256, seed: int = 7, vertical: bool = False) -> np.ndarray:
    rng = np.random.default_rng(seed)
    row = rng.normal(0.0, grain, (size, 1))
    fine = rng.normal(0.0, grain * 0.28, (size, size))
    noise = row + fine
    if vertical:
        noise = noise.T
    out = np.ones((size, size, 4), dtype=np.float32)
    for c in range(3):
        out[..., c] = np.clip(base_rgb[c] * (1.0 + noise), 0.05, 0.88)
    return out


def _make_orm_rgba(ao: float, rough_base: float, metal: float,
                   size: int = 256, seed: int = 11) -> np.ndarray:
    rng = np.random.default_rng(seed)
    r_var = rng.normal(0.0, 0.025, (size, 1)) + rng.normal(0.0, 0.01, (size, size))
    out = np.ones((size, size, 4), dtype=np.float32)
    out[..., 0] = ao
    out[..., 1] = np.clip(rough_base + r_var, 0.26, 0.92)
    out[..., 2] = metal
    return out


def make_compact_textured_pbr(
    name: str,
    base_rgb: tuple[float, float, float],
    metallic: float = 0.5,
    roughness: float = 0.42,
    grain: float = 0.035,
    seed: int = 7,
    size: int = 128,
    alpha: float = 1.0,
) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # Base color WebP-friendly 128px brushed map (tiny, sharp, zero KHR_texture_transform)
    col_img = _np_to_image(f"TEX_{name}_col", _make_brushed_rgba(base_rgb, grain, size, seed), "sRGB")
    t_col = nt.nodes.new("ShaderNodeTexImage")
    t_col.image = col_img
    nt.links.new(t_col.outputs["Color"], bsdf.inputs["Base Color"])

    orm_img = _np_to_image(f"TEX_{name}_orm", _make_orm_rgba(0.95, roughness, metallic, size, seed + 19), "Non-Color")
    t_orm = nt.nodes.new("ShaderNodeTexImage")
    t_orm.image = orm_img
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.mode = "RGB"
    nt.links.new(t_orm.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    if alpha < 1.0:
        bsdf.inputs["Alpha"].default_value = alpha
        if hasattr(mat, "blend_method"):
            try:
                mat.blend_method = "BLEND"
            except Exception:
                pass
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"
    return mat


def _draw_rect(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int, rgb: tuple[float, float, float]) -> None:
    h, w, _ = buf.shape
    cx0, cx1 = max(0, x0), min(w, x1)
    cy0, cy1 = max(0, y0), min(h, y1)
    buf[cy0:cy1, cx0:cx1, 0] = rgb[0]
    buf[cy0:cy1, cx0:cx1, 1] = rgb[1]
    buf[cy0:cy1, cx0:cx1, 2] = rgb[2]


def make_sign_material(name: str, kind: str, emissive_strength: float = 0.0) -> bpy.types.Material:
    """Create crisp 256x128 procedural signage / HMI graphic texture."""
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    w, h = 256, 128
    buf = np.ones((h, w, 4), dtype=np.float32)

    if kind == "exit":
        buf[..., 0], buf[..., 1], buf[..., 2] = 0.05, 0.42, 0.20
        # Border
        _draw_rect(buf, 6, 6, w - 6, 12, (0.86, 0.90, 0.88))
        _draw_rect(buf, 6, h - 12, w - 6, h - 6, (0.86, 0.90, 0.88))
        _draw_rect(buf, 6, 6, 12, h - 6, (0.86, 0.90, 0.88))
        _draw_rect(buf, w - 12, 6, w - 6, h - 6, (0.86, 0.90, 0.88))
        # Running man icon (left)
        _draw_rect(buf, 34, 24, 52, 98, (0.90, 0.94, 0.90))
        _draw_rect(buf, 54, 42, 72, 54, (0.90, 0.94, 0.90))
        _draw_rect(buf, 56, 56, 76, 86, (0.90, 0.94, 0.90))
        _draw_rect(buf, 58, 86, 72, 102, (0.90, 0.94, 0.90))
        # Bold block "EXIT" glyphs
        col = (0.92, 0.96, 0.92)
        # E
        _draw_rect(buf, 96, 30, 106, 98, col)
        _draw_rect(buf, 96, 86, 128, 98, col)
        _draw_rect(buf, 96, 58, 122, 69, col)
        _draw_rect(buf, 96, 30, 128, 42, col)
        # X
        for t in range(32):
            _draw_rect(buf, 136 + t, 30 + t * 2, 145 + t, 40 + t * 2, col)
            _draw_rect(buf, 166 - t, 30 + t * 2, 175 - t, 40 + t * 2, col)
        # I
        _draw_rect(buf, 184, 30, 195, 98, col)
        # T
        _draw_rect(buf, 204, 86, 238, 98, col)
        _draw_rect(buf, 215, 30, 227, 98, col)
    elif kind == "gas_warning":
        buf[..., 0], buf[..., 1], buf[..., 2] = 0.72, 0.12, 0.10
        # Yellow stripe top/bottom
        for i in range(0, w, 24):
            _draw_rect(buf, i, 0, i + 12, 14, (0.88, 0.72, 0.10))
            _draw_rect(buf, i, h - 14, i + 12, h, (0.88, 0.72, 0.10))
        # Inner bright warning band
        _draw_rect(buf, 16, 24, w - 16, h - 24, (0.86, 0.18, 0.14))
        # White center blocks representing "FM-200" warning text
        for x0 in (28, 60, 92, 130, 162, 194):
            _draw_rect(buf, x0, 54, x0 + 22, 76, (0.94, 0.94, 0.92))
        _draw_rect(buf, 28, 34, 224, 44, (0.94, 0.88, 0.30))
    elif kind == "hmi_ops":
        buf[..., 0], buf[..., 1], buf[..., 2] = 0.04, 0.09, 0.14
        # Top status bar
        _draw_rect(buf, 0, h - 18, w, h, (0.06, 0.24, 0.36))
        # Chart bars / telemetry tiles
        _draw_rect(buf, 12, 54, 118, h - 26, (0.06, 0.16, 0.24))
        for i, bh in enumerate((22, 34, 28, 42, 30, 38)):
            _draw_rect(buf, 18 + i * 16, 58, 29 + i * 16, 58 + bh, (0.10, 0.68, 0.82))
        # Right metrics panel
        _draw_rect(buf, 130, 54, w - 12, h - 26, (0.06, 0.16, 0.24))
        _draw_rect(buf, 140, 86, 200, 96, (0.16, 0.82, 0.46))
        _draw_rect(buf, 140, 68, 224, 78, (0.20, 0.66, 0.90))
        # Bottom log strip
        _draw_rect(buf, 12, 12, w - 12, 44, (0.05, 0.13, 0.19))
        for row in (18, 28, 36):
            _draw_rect(buf, 18, row, 180 + (row % 3) * 20, row + 4, (0.48, 0.64, 0.72))
    else:  # leak / meb panel label
        buf[..., 0], buf[..., 1], buf[..., 2] = 0.14, 0.18, 0.24
        _draw_rect(buf, 8, 8, w - 8, h - 8, (0.20, 0.25, 0.32))
        _draw_rect(buf, 18, h - 34, w - 18, h - 18, (0.85, 0.62, 0.10) if kind == "leak" else (0.16, 0.68, 0.36))
        _draw_rect(buf, 22, 36, 112, 76, (0.06, 0.14, 0.20))
        _draw_rect(buf, 30, 48, 98, 62, (0.22, 0.78, 0.86) if kind == "leak" else (0.30, 0.86, 0.46))
        for i in range(3):
            _draw_rect(buf, 140 + i * 32, 46, 158 + i * 32, 64, (0.26, 0.82, 0.44) if i == 0 else (0.34, 0.40, 0.46))

    img = _np_to_image(f"TEX_SIGN_{name}", buf, "sRGB")
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.38
    bsdf.inputs["Metallic"].default_value = 0.12
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    if emissive_strength > 0.0:
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = emissive_strength
    return mat


def _build_palette() -> dict[str, bpy.types.Material]:
    return {
        "yellow_tray": C.make_solid_pbr("MAT_FIBER_YELLOW", (0.82, 0.60, 0.05, 1.0), metallic=0.10, roughness=0.40),
        "galv": C.make_solid_pbr("MAT_GALV_TRAY", (0.56, 0.59, 0.63, 1.0), metallic=0.78, roughness=0.38),
        "power_red": C.make_solid_pbr("MAT_BUS_RED", (0.68, 0.10, 0.10, 1.0), metallic=0.22, roughness=0.38),
        "power_blue": C.make_solid_pbr("MAT_BUS_BLUE", (0.08, 0.30, 0.72, 1.0), metallic=0.22, roughness=0.38),
        "dark_steel": C.make_solid_pbr("MAT_DARK_STEEL", (0.14, 0.17, 0.21, 1.0), metallic=0.60, roughness=0.40),
        "frame_grey": C.make_solid_pbr("MAT_FRAME_GREY", (0.28, 0.31, 0.36, 1.0), metallic=0.55, roughness=0.42),
        "light_grey": C.make_solid_pbr("MAT_LIGHT_GREY", (0.58, 0.62, 0.67, 1.0), metallic=0.35, roughness=0.44),
        "concrete": C.make_solid_pbr("MAT_CONCRETE", (0.48, 0.50, 0.53, 1.0), metallic=0.04, roughness=0.78),
        "fire_red": C.make_solid_pbr("MAT_FIRE_RED", (0.66, 0.07, 0.07, 1.0), metallic=0.26, roughness=0.34),
        "brass": C.make_solid_pbr("MAT_BRASS", (0.76, 0.58, 0.20, 1.0), metallic=0.88, roughness=0.28),
        "copper": C.make_solid_pbr("MAT_COPPER", (0.72, 0.36, 0.18, 1.0), metallic=0.86, roughness=0.30),
        "glass": C.make_solid_pbr("MAT_CLEAR_GLASS", (0.58, 0.74, 0.82, 1.0), metallic=0.10, roughness=0.22, alpha=0.42),
        "white_enamel": C.make_solid_pbr("MAT_WHITE_ENAMEL", (0.64, 0.67, 0.70, 1.0), metallic=0.06, roughness=0.38),
        "rubber": C.make_solid_pbr("MAT_RUBBER_DARK", (0.09, 0.10, 0.12, 1.0), metallic=0.05, roughness=0.68),
        "desk_top": C.make_solid_pbr("MAT_DESK_TOP", (0.20, 0.23, 0.27, 1.0), metallic=0.08, roughness=0.48),
        "led_off": C.make_solid_pbr("MAT_STATUS_LED_OFF", (0.06, 0.11, 0.15, 1.0), metallic=0.10, roughness=0.24),
        "led_green": C.make_solid_pbr("MAT_LED_GREEN", (0.10, 0.72, 0.30, 1.0), metallic=0.10, roughness=0.26,
                                      emissive=(0.12, 0.82, 0.34), emissive_strength=0.6),
        "led_amber": C.make_solid_pbr("MAT_LED_AMBER", (0.88, 0.56, 0.08, 1.0), metallic=0.10, roughness=0.26,
                                      emissive=(0.90, 0.58, 0.08), emissive_strength=0.6),
        "tex_panel_dark": make_compact_textured_pbr("MAT_TEX_PANEL_DARK", (0.18, 0.21, 0.26), metallic=0.60, roughness=0.42, seed=1),
        "tex_panel_light": make_compact_textured_pbr("MAT_TEX_PANEL_LIGHT", (0.58, 0.61, 0.65), metallic=0.45, roughness=0.44, seed=2),
        "tex_concrete": make_compact_textured_pbr("MAT_TEX_CONCRETE", (0.48, 0.50, 0.53), metallic=0.04, roughness=0.78, grain=0.06, seed=3),
        "tex_hvac": make_compact_textured_pbr("MAT_TEX_HVAC", (0.54, 0.58, 0.62), metallic=0.55, roughness=0.40, seed=4),
        "tex_canopy": make_compact_textured_pbr("MAT_TEX_CANOPY", (0.22, 0.26, 0.32), metallic=0.62, roughness=0.38, seed=5),
        "tex_riser": make_compact_textured_pbr("MAT_TEX_RISER", (0.38, 0.42, 0.47), metallic=0.50, roughness=0.44, seed=6),
        "sign_exit": make_sign_material("MAT_SIGN_EXIT", "exit", emissive_strength=1.1),
        "sign_gas": make_sign_material("MAT_SIGN_GAS", "gas_warning", emissive_strength=0.0),
        "sign_leak": make_sign_material("MAT_SIGN_LEAK", "leak", emissive_strength=0.0),
        "sign_meb": make_sign_material("MAT_SIGN_MEB", "meb", emissive_strength=0.0),
        "hmi_ops": make_sign_material("MAT_HMI_OPS", "hmi_ops", emissive_strength=0.65),
    }


def _make_extras(
    asset_key: str,
    category: str,
    mount_reference: str,
    dimensions_m: tuple[float, float, float] = (1.0, 1.0, 1.0),
    vendor: str = "generic",
    family: str = "Infrastructure",
    airflow: str = "none",
    dim_status: str = "generic_standard",
    width_class: str = "facility",
) -> dict:
    return {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": ASSET_VERSION,
        "vendor": vendor,
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": width_class,
        "dimensionsM": [round(x, 5) for x in dimensions_m],
        "mountReference": mount_reference,
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": dim_status,
    }


def _merge_boxes_mesh(
    name: str,
    boxes: list[tuple[float, float, float, float, float, float]],
    mat: bpy.types.Material,
    parent: bpy.types.Object,
    bevel: float = 0.0,
    uv_scale: float = 2.0,
) -> bpy.types.Object:
    """Create one merged mesh from boxes (w, h, d, gx, gy, gz) in glTF coords."""
    bm = bmesh.new()
    for w, h, d, gx, gy, gz in boxes:
        C.add_box_to_bm(bm, w, h, d, gx, gy, gz)
    return C._finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=1 if bevel > 0 else 0,
                              weighted_normal=False, uv_scale=uv_scale)


def _merge_cylinders_mesh(
    name: str,
    cyls: list[tuple[float, float, float, float, float, str, int]],
    mat: bpy.types.Material,
    parent: bpy.types.Object,
    uv_scale: float = 4.0,
) -> bpy.types.Object:
    """Create one merged mesh from cylinders (radius, length, gx, gy, gz, axis, segs)."""
    bm = bmesh.new()
    for r, length, gx, gy, gz, axis, segs in cyls:
        tmp = bmesh.new()
        bmesh.ops.create_cone(tmp, cap_ends=True, cap_tris=False, segments=segs, radius1=r, radius2=r, depth=length)
        if axis == "Z":
            bmesh.ops.rotate(tmp, verts=tmp.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
        elif axis == "X":
            bmesh.ops.rotate(tmp, verts=tmp.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "Y"))
        p = C.bl_pos(gx, gy, gz)
        bmesh.ops.translate(tmp, verts=tmp.verts, vec=p)
        vmap = {v: bm.verts.new(v.co) for v in tmp.verts}
        for f in tmp.faces:
            bm.faces.new([vmap[v] for v in f.verts])
        tmp.free()
    return C._finalize_bm_obj(name, bm, mat, parent, bevel_w=0.0, weighted_normal=False, uv_scale=uv_scale)


def _align_root_children(root: bpy.types.Object, mount_reference: str) -> tuple[list[float], list[float], list[float]]:
    """Shift top-level children of root so bbox strictly obeys mount_reference rules."""
    mn, mx, dm = C.compute_gltf_bbox(root)
    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5
    if mount_reference == "floor":
        shift_gltf = (-cx, -mn[1], -cz)
    elif mount_reference == "wall":
        shift_gltf = (-cx, -cy, -mn[2])
    elif mount_reference == "anchor_origin":
        # Center X/Y on origin, seat maxZ flush at Z=0 so body extends along -Z
        shift_gltf = (-cx, -cy, -mx[2])
    else:
        return mn, mx, dm

    shift_bl = C.bl_pos(*shift_gltf)
    for obj in root.children:
        obj.location = obj.location + shift_bl
    bpy.context.view_layer.update()
    return C.compute_gltf_bbox(root)


def _export_glb_compact(rel_name: str, quality: int = 74) -> tuple[list[Path], list[float], list[float], list[float]]:
    """Export GLB to both BUILD_GLB_DIR and PUBLIC_GLB_DIR with compact WebP quality."""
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


def _export_lod_compact(rel_name: str, tier: str, mn: list[float], mx: list[float],
                        main_rgba: tuple[float, float, float, float],
                        accent_rgba: tuple[float, float, float, float] | None,
                        scene_extras: dict) -> None:
    """Export ultra-light LOD1 (<=2 mats, <=300 tris) or LOD2 (1 mat, 12 tris) matching exact LOD0 bbox."""
    C.clear_scene()
    _reset_local_cache()
    root = C.create_root()
    w, h, d = mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]
    cx, cy, cz = (mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5
    mat = C.make_solid_pbr(f"MAT_{tier}_MAIN", main_rgba, metallic=0.45, roughness=0.44)
    if tier == "LOD1" and accent_rgba is not None:
        # Split body slightly inside exact outer bbox so bbox matches LOD0 exactly while showing silhouette detail
        _merge_boxes_mesh(f"GEO_{tier}_BODY", [(w, h, d, cx, cy, cz)], mat, root, uv_scale=2.0)
        mat_a = C.make_solid_pbr(f"MAT_{tier}_ACC", accent_rgba, metallic=0.35, roughness=0.38)
        _merge_boxes_mesh(
            f"GEO_{tier}_TRIM",
            [(w * 0.82, max(0.02, h * 0.14), max(0.008, d * 0.04), cx, cy + h * 0.28, cz + d * 0.48)],
            mat_a, root, uv_scale=2.0,
        )
    else:
        _merge_boxes_mesh(f"GEO_{tier}_SHELL", [(w, h, d, cx, cy, cz)], mat, root, uv_scale=2.0)

    lod_extras = dict(scene_extras)
    lod_extras["lodTier"] = tier
    lod_extras["dimensionsM"] = [round(w, 5), round(h, 5), round(d, 5)]
    C.set_scene_extras(lod_extras)
    sub = "lod1" if tier == "LOD1" else "lod2"
    _export_glb_compact(f"{sub}/{rel_name}", quality=72)


def _render_webp_thumbs(asset_key: str, mn: list[float], mx: list[float],
                        include_ortho: bool = False) -> None:
    """Render Cycles CPU thumbnails directly as WebP into public/assets/3d/thumbnails/."""
    cx, cy, cz = (mn[0] + mx[0]) * 0.5, (mn[1] + mx[1]) * 0.5, (mn[2] + mx[2]) * 0.5
    w, h, d = mx[0] - mn[0], mx[1] - mn[1], mx[2] - mn[2]
    center = (cx, cy, cz)
    span = max(w, h, d, 0.25)

    def _set_webp(q: int) -> None:
        scene = bpy.context.scene
        scene.render.image_settings.file_format = "WEBP"
        scene.render.image_settings.quality = q

    if include_ortho:
        oh = max(256, int(512 * min(1.4, max(0.35, h / max(w, 0.05)))))
        C.setup_studio_render(512, oh, samples=8, transparent=True)
        _set_webp(76)
        C.add_three_point_lights(center, max(0.45, span))
        ortho_s = max(w * 1.15, h * 1.15, 0.2)
        C.render_view(THUMB_DIR / f"{asset_key}_front.webp", (cx, cy, cz + d * 1.8 + 0.6), center, ortho_scale=ortho_s)
        C.render_view(THUMB_DIR / f"{asset_key}_rear.webp", (cx, cy, cz - d * 1.8 - 0.6), center, ortho_scale=ortho_s)

    C.setup_studio_render(512, 512, samples=8, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
    _set_webp(76)
    C.add_three_point_lights(center, max(0.45, span))
    dist = max(0.38, span * 1.95)
    C.render_view(THUMB_DIR / f"{asset_key}_thumb.webp",
                  (cx + dist * 0.64, cy + dist * 0.42, cz + dist * 0.78), center, lens=48.0)


# ===========================================================================
# 1. Modular Cable Trays (7) — anchor_origin, category="cable_tray_prop" (<=3 mats)
# ===========================================================================
def _u_coupler_z(cx: float, cz: float, tw: float = 0.20, th: float = 0.075, length: float = 0.04) -> list[tuple[float, float, float, float, float, float]]:
    t = 0.008
    return [
        (tw + t * 2, t, length, cx, -th * 0.5 - t * 0.5, cz),
        (t, th + t, length, cx - tw * 0.5 - t * 0.5, 0.0, cz),
        (t, th + t, length, cx + tw * 0.5 + t * 0.5, 0.0, cz),
    ]


def _u_coupler_x(cx: float, cz: float, tw: float = 0.20, th: float = 0.075, length: float = 0.04) -> list[tuple[float, float, float, float, float, float]]:
    t = 0.008
    return [
        (length, t, tw + t * 2, cx, -th * 0.5 - t * 0.5, cz),
        (length, th + t, t, cx, 0.0, cz - tw * 0.5 - t * 0.5),
        (length, th + t, t, cx, 0.0, cz + tw * 0.5 + t * 0.5),
    ]


def build_tray_straight(length: float, key: str, root: bpy.types.Object, pal: dict) -> None:
    tw, th, wall = 0.20, 0.075, 0.008
    # Yellow fiber raceway channel (U-profile) + external side reinforcing ribs
    boxes = [
        (tw, wall, length, 0.0, -th * 0.5 + wall * 0.5, 0.0),               # floor
        (wall, th, length, -tw * 0.5 + wall * 0.5, 0.0, 0.0),               # left wall
        (wall, th, length, tw * 0.5 - wall * 0.5, 0.0, 0.0),                # right wall
        (0.016, 0.008, length, -tw * 0.5 + 0.004, th * 0.5 - 0.004, 0.0),   # top lip L
        (0.016, 0.008, length, tw * 0.5 - 0.004, th * 0.5 - 0.004, 0.0),    # top lip R
    ]
    n_ribs = max(2, int(length / 0.5))
    for i in range(n_ribs):
        rz = -length * 0.5 + (i + 0.5) * (length / n_ribs)
        boxes.append((tw + 0.014, 0.010, 0.022, 0.0, -th * 0.5 - 0.003, rz))
    _merge_boxes_mesh("GEO_RACEWAY_BODY", boxes, pal["yellow_tray"], root, bevel=0.002)

    # Open U-shaped galvanized coupler brackets & lower power basket rails
    brackets: list[tuple[float, float, float, float, float, float]] = []
    for ez in (-length * 0.5 + 0.03, length * 0.5 - 0.03):
        brackets.extend(_u_coupler_z(0.0, ez, tw, th, 0.04))
    brackets.append((0.012, 0.028, length, -tw * 0.42, -th * 0.5 - 0.022, 0.0))
    brackets.append((0.012, 0.028, length, tw * 0.42, -th * 0.5 - 0.022, 0.0))
    _merge_boxes_mesh("GEO_GALV_BRACKET", brackets, pal["galv"], root, bevel=0.001)

    _merge_boxes_mesh("GEO_POWER_BUS_A", [(0.012, 0.010, length, -tw * 0.42, -th * 0.5 - 0.032, 0.0)], pal["power_red"], root)


def build_tray_elbow_90(root: bpy.types.Object, pal: dict) -> None:
    tw, th, wall = 0.20, 0.075, 0.008
    # Non-overlapping L-shaped floor + side walls
    boxes = [
        (tw, wall, 0.34, 0.0, -th * 0.5 + wall * 0.5, -0.07),       # Z-arm floor (includes corner)
        (wall, th, 0.34, -tw * 0.5 + wall * 0.5, 0.0, -0.07),
        (wall, th, 0.14, tw * 0.5 - wall * 0.5, 0.0, -0.17),
        (0.14, wall, tw, 0.17, -th * 0.5 + wall * 0.5, 0.0),        # X-arm floor (no overlap!)
        (0.34, th, wall, 0.07, 0.0, -tw * 0.5 + wall * 0.5),
        (0.14, th, wall, 0.17, 0.0, tw * 0.5 - wall * 0.5),
    ]
    _merge_boxes_mesh("GEO_ELBOW_BODY", boxes, pal["yellow_tray"], root, bevel=0.002)
    brackets = _u_coupler_z(0.0, -0.22, tw, th, 0.04) + _u_coupler_x(0.22, 0.0, tw, th, 0.04)
    _merge_boxes_mesh("GEO_ELBOW_COUPLERS", brackets, pal["galv"], root, bevel=0.001)


def build_tray_tee(root: bpy.types.Object, pal: dict) -> None:
    tw, th, wall = 0.20, 0.075, 0.008
    boxes = [
        # Main run floor along X (0.60m)
        (0.60, wall, tw, 0.0, -th * 0.5 + wall * 0.5, 0.0),
        (0.60, th, wall, 0.0, 0.0, -tw * 0.5 + wall * 0.5),
        (0.20, th, wall, -0.20, 0.0, tw * 0.5 - wall * 0.5),
        (0.20, th, wall, 0.20, 0.0, tw * 0.5 - wall * 0.5),
        # Branch floor starts at z=0.10 (zero Z-fighting overlap!)
        (tw, wall, 0.20, 0.0, -th * 0.5 + wall * 0.5, 0.20),
        (wall, th, 0.20, -tw * 0.5 + wall * 0.5, 0.0, 0.20),
        (wall, th, 0.20, tw * 0.5 - wall * 0.5, 0.0, 0.20),
    ]
    _merge_boxes_mesh("GEO_TEE_BODY", boxes, pal["yellow_tray"], root, bevel=0.002)
    brackets = (
        _u_coupler_x(-0.28, 0.0, tw, th, 0.04)
        + _u_coupler_x(0.28, 0.0, tw, th, 0.04)
        + _u_coupler_z(0.0, 0.28, tw, th, 0.04)
    )
    _merge_boxes_mesh("GEO_TEE_COUPLERS", brackets, pal["galv"], root, bevel=0.001)


def build_tray_cross(root: bpy.types.Object, pal: dict) -> None:
    tw, th, wall = 0.20, 0.075, 0.008
    # Non-overlapping cross floor: center X run + two separate Z branches
    boxes = [
        (0.60, wall, tw, 0.0, -th * 0.5 + wall * 0.5, 0.0),
        (tw, wall, 0.20, 0.0, -th * 0.5 + wall * 0.5, -0.20),
        (tw, wall, 0.20, 0.0, -th * 0.5 + wall * 0.5, 0.20),
    ]
    for sx in (-1, 1):
        for sz in (-1, 1):
            boxes.append((0.20, th, wall, sx * 0.20, 0.0, sz * (tw * 0.5 - wall * 0.5)))
            boxes.append((wall, th, 0.20, sx * (tw * 0.5 - wall * 0.5), 0.0, sz * 0.20))
    _merge_boxes_mesh("GEO_CROSS_BODY", boxes, pal["yellow_tray"], root, bevel=0.002)
    brackets = (
        _u_coupler_x(-0.28, 0.0, tw, th, 0.04)
        + _u_coupler_x(0.28, 0.0, tw, th, 0.04)
        + _u_coupler_z(0.0, -0.28, tw, th, 0.04)
        + _u_coupler_z(0.0, 0.28, tw, th, 0.04)
    )
    _merge_boxes_mesh("GEO_CROSS_COUPLERS", brackets, pal["galv"], root, bevel=0.001)


def build_tray_waterfall_drop(root: bpy.types.Object, pal: dict) -> None:
    # Bend-radius fiber waterfall chute clipped onto tray side wall
    w = 0.16
    boxes = [
        (w, 0.014, 0.04, 0.0, 0.04, 0.0),      # clamp lip
        (0.010, 0.09, 0.05, -w * 0.5, 0.0, 0.02),  # left guide cheek
        (0.010, 0.09, 0.05, w * 0.5, 0.0, 0.02),   # right guide cheek
    ]
    # Stepped curved ramp segments (minimum bend radius ~50mm)
    for i in range(6):
        ang = (i / 5.0) * (math.pi * 0.45)
        ry = 0.03 - math.sin(ang) * 0.085
        rz = 0.01 + (1.0 - math.cos(ang)) * 0.075
        boxes.append((w, 0.012, 0.026, 0.0, ry, rz))
    _merge_boxes_mesh("GEO_WATERFALL_CHUTE", boxes, pal["yellow_tray"], root, bevel=0.0015)
    _merge_boxes_mesh("GEO_WATERFALL_CLAMP", [(w + 0.018, 0.032, 0.018, 0.0, 0.025, -0.018)], pal["galv"], root)


def build_tray_endcap(root: bpy.types.Object, pal: dict) -> None:
    tw, th = 0.20, 0.075
    boxes = [
        (tw + 0.012, th + 0.008, 0.012, 0.0, 0.0, 0.0),
        (tw - 0.016, th - 0.016, 0.035, 0.0, 0.0, -0.022),
    ]
    _merge_boxes_mesh("GEO_ENDCAP_BODY", boxes, pal["yellow_tray"], root, bevel=0.002)
    _merge_boxes_mesh("GEO_ENDCAP_CLIP", [(0.04, 0.018, 0.042, -0.06, -th * 0.5 + 0.006, -0.02),
                                          (0.04, 0.018, 0.042, 0.06, -th * 0.5 + 0.006, -0.02)], pal["galv"], root)


# ===========================================================================
# 2. Cold Aisle Containment (2)
# ===========================================================================
def build_cold_aisle_end_door(root: bpy.types.Object, pal: dict) -> None:
    """Floor-mounted dual sliding glass containment door frame with DRAWER_DOOR_L/R."""
    fw, fh, fd = 1.40, 2.22, 0.14
    # Outer steel header + side jambs + bottom threshold (use textured dark steel so LOD0 has embedded tex!)
    frame_boxes = [
        (fw, 0.14, fd, 0.0, fh - 0.07, 0.0),            # header track box
        (0.08, fh - 0.14, fd, -fw * 0.5 + 0.04, (fh - 0.14) * 0.5, 0.0),
        (0.08, fh - 0.14, fd, fw * 0.5 - 0.04, (fh - 0.14) * 0.5, 0.0),
        (fw, 0.02, fd * 0.8, 0.0, 0.01, 0.0),           # low threshold
    ]
    _merge_boxes_mesh("GEO_DOOR_FRAME", frame_boxes, pal["tex_panel_dark"], root, bevel=0.003)

    # Sliding glass doors (DRAWER_DOOR_L / R with maxPullM > 0)
    for side, sx in (("L", -1), ("R", 1)):
        drawer = bpy.data.objects.new(f"DRAWER_DOOR_{side}", None)
        drawer.empty_display_type = "ARROWS"
        drawer.empty_display_size = 0.08
        drawer.parent = root
        drawer.location = C.bl_pos(sx * 0.305, 1.05, 0.0)
        drawer["maxPullM"] = 0.58
        bpy.context.scene.collection.objects.link(drawer)

        stile_boxes = [
            (0.045, 2.02, 0.036, -0.28, 0.0, 0.0),
            (0.045, 2.02, 0.036, 0.28, 0.0, 0.0),
            (0.56, 0.055, 0.036, 0.0, 0.985, 0.0),
            (0.56, 0.055, 0.036, 0.0, -0.985, 0.0),
        ]
        _merge_boxes_mesh(f"GEO_DOOR_{side}_FRAME", stile_boxes, pal["frame_grey"], drawer, bevel=0.002)
        _merge_boxes_mesh(f"GEO_DOOR_{side}_GLASS", [(0.52, 1.92, 0.010, 0.0, 0.0, 0.0)], pal["glass"], drawer)
        _merge_boxes_mesh(f"GEO_DOOR_{side}_HANDLE", [(0.020, 0.42, 0.032, -sx * 0.24, -0.05, 0.028)], pal["galv"], drawer, bevel=0.002)

    # Overhead access status indicator
    led = C.add_led("STATUS_LED_ACCESS", 0.0, fh - 0.07, fd * 0.5 + 0.006, 0.08, 0.020, 0.010,
                    pal["led_green"], root, {"component_type": "status_led", "led_channel": "access"})
    led.location = C.bl_pos(0.0, fh - 0.07, fd * 0.5 + 0.006)


def build_cold_aisle_skylight(root: bpy.types.Object, pal: dict) -> None:
    """Hinged fire-linked roof skylight panel (anchor_origin, <=3 mats)."""
    pw, pd = 0.60, 1.20
    # Outer fixed aluminum curb frame
    curb = [
        (pw, 0.036, 0.04, 0.0, 0.0, -pd * 0.5 + 0.02),
        (pw, 0.036, 0.04, 0.0, 0.0, pd * 0.5 - 0.02),
        (0.04, 0.036, pd - 0.08, -pw * 0.5 + 0.02, 0.0, 0.0),
        (0.04, 0.036, pd - 0.08, pw * 0.5 - 0.02, 0.0, 0.0),
    ]
    _merge_boxes_mesh("GEO_SKYLIGHT_CURB", curb, pal["frame_grey"], root, bevel=0.002)

    hinge = bpy.data.objects.new("HINGE_SKYLIGHT_PANEL", None)
    hinge.empty_display_type = "ARROWS"
    hinge.empty_display_size = 0.06
    hinge.parent = root
    hinge.location = C.bl_pos(-pw * 0.5 + 0.04, 0.018, 0.0)
    bpy.context.scene.collection.objects.link(hinge)

    # Panel sits offset inside hinge so it rotates around -X hinge edge
    _merge_boxes_mesh("GEO_SKYLIGHT_GLASS", [(pw - 0.09, 0.010, pd - 0.09, (pw - 0.08) * 0.5, 0.0, 0.0)], pal["glass"], hinge)
    _merge_boxes_mesh("GEO_SKYLIGHT_LATCH", [(0.024, 0.028, 0.14, pw - 0.10, -0.012, 0.0)], pal["galv"], hinge)


# ===========================================================================
# 3. Room Structure & Ops (4) — floor, LOD0/1/2 + front/rear/thumb
# ===========================================================================
def build_room_column(root: bpy.types.Object, pal: dict) -> None:
    """Structural concrete column with steel base plinth and yellow/black safety bumper."""
    cw, ch = 0.60, 3.20
    _merge_boxes_mesh("GEO_COL_SHAFT", [(cw, ch - 0.22, cw, 0.0, (ch - 0.22) * 0.5 + 0.16, 0.0)], pal["tex_concrete"], root, bevel=0.008)
    _merge_boxes_mesh("GEO_COL_BASE", [(cw + 0.06, 0.16, cw + 0.06, 0.0, 0.08, 0.0),
                                        (cw + 0.06, 0.06, cw + 0.06, 0.0, ch - 0.03, 0.0)], pal["dark_steel"], root, bevel=0.004)
    # Four safety corner guards
    guards = []
    for sx in (-1, 1):
        for sz in (-1, 1):
            guards.append((0.065, 1.05, 0.065, sx * (cw * 0.5 + 0.006), 0.72, sz * (cw * 0.5 + 0.006)))
    _merge_boxes_mesh("GEO_COL_GUARDS", guards, pal["yellow_tray"], root, bevel=0.003)


def build_room_door(root: bpy.types.Object, pal: dict) -> None:
    """Fire-rated data center door w/ glass vision panel, closer, badge reader, panic bar."""
    dw, dh, dd = 1.08, 2.22, 0.18
    frame = [
        (dw, 0.09, dd, 0.0, dh - 0.045, 0.0),
        (0.08, dh - 0.09, dd, -dw * 0.5 + 0.04, (dh - 0.09) * 0.5, 0.0),
        (0.08, dh - 0.09, dd, dw * 0.5 - 0.04, (dh - 0.09) * 0.5, 0.0),
        (dw, 0.015, dd, 0.0, 0.0075, 0.0),
    ]
    _merge_boxes_mesh("GEO_DOOR_FRAME", frame, pal["dark_steel"], root, bevel=0.003)

    hinge = bpy.data.objects.new("HINGE_FIRE_DOOR", None)
    hinge.empty_display_type = "ARROWS"
    hinge.empty_display_size = 0.08
    hinge.parent = root
    hinge.location = C.bl_pos(-0.46, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(hinge)

    # Door leaf built around hinge pivot
    leaf = [
        (0.92, 0.90, 0.052, 0.46, 0.465, 0.0),      # lower panel
        (0.92, 0.42, 0.052, 0.46, 1.915, 0.0),      # upper panel
        (0.32, 0.79, 0.052, 0.16, 1.31, 0.0),       # left stile
        (0.32, 0.79, 0.052, 0.76, 1.31, 0.0),       # right stile
    ]
    _merge_boxes_mesh("GEO_DOOR_LEAF", leaf, pal["tex_panel_light"], hinge, bevel=0.003)
    _merge_boxes_mesh("GEO_DOOR_VISION", [(0.28, 0.79, 0.012, 0.46, 1.31, 0.0)], pal["glass"], hinge)
    # Panic bar + hydraulic door closer
    hw = [
        (0.68, 0.045, 0.055, 0.46, 1.00, 0.052),    # panic push bar
        (0.055, 0.07, 0.04, 0.15, 1.00, 0.036),
        (0.055, 0.07, 0.04, 0.77, 1.00, 0.036),
        (0.24, 0.055, 0.055, 0.24, 2.04, 0.052),    # closer body
        (0.18, 0.014, 0.014, 0.28, 2.11, 0.058),    # closer arm
    ]
    _merge_boxes_mesh("GEO_DOOR_HARDWARE", hw, pal["galv"], hinge, bevel=0.002)

    # Wall-side badge reader on right jamb
    _merge_boxes_mesh("GEO_BADGE_READER", [(0.052, 0.115, 0.024, dw * 0.5 - 0.04, 1.24, dd * 0.5 + 0.012)], pal["dark_steel"], root, bevel=0.002)
    C.add_led("STATUS_LED_BADGE", dw * 0.5 - 0.04, 1.28, dd * 0.5 + 0.026, 0.030, 0.010, 0.004,
              pal["led_green"], root, {"component_type": "status_led", "led_channel": "access"})


def build_room_fire(root: bpy.types.Object, pal: dict) -> None:
    """FM-200 gas suppression cylinder cabinet (floor, dual cylinders + manifold + gauge)."""
    w, h, d = 0.92, 1.98, 0.52
    # Steel cabinet frame + back/sides + plinth
    cab = [
        (w, 0.08, d, 0.0, 0.04, 0.0),                        # plinth
        (w, 0.06, d, 0.0, h - 0.03, 0.0),                    # roof
        (0.03, h - 0.14, d, -w * 0.5 + 0.015, 0.98, 0.0),    # left wall
        (0.03, h - 0.14, d, w * 0.5 - 0.015, 0.98, 0.0),     # right wall
        (w - 0.06, h - 0.14, 0.03, 0.0, 0.98, -d * 0.5 + 0.015),  # back wall
    ]
    _merge_boxes_mesh("GEO_FIRE_CABINET", cab, pal["tex_panel_dark"], root, bevel=0.003)

    # Dual FM-200 red steel cylinders
    cyls = [
        (0.145, 1.38, -0.19, 0.77, 0.02, "Y", 18),
        (0.145, 1.38, 0.19, 0.77, 0.02, "Y", 18),
    ]
    _merge_cylinders_mesh("GEO_FM200_CYLINDERS", cyls, pal["fire_red"], root)

    # Brass valve assemblies + pressure manifold
    valves = [
        (0.042, 0.14, -0.19, 1.53, 0.02, "Y", 12),
        (0.042, 0.14, 0.19, 1.53, 0.02, "Y", 12),
        (0.024, 0.44, 0.0, 1.66, 0.02, "X", 10),
        (0.028, 0.28, 0.0, 1.80, 0.02, "Y", 10),
    ]
    _merge_cylinders_mesh("GEO_FM200_MANIFOLD", valves, pal["brass"], root)

    # Semi-transparent viewing door strip + warning plate
    _merge_boxes_mesh("GEO_FIRE_GLASS", [(w - 0.18, 1.38, 0.010, 0.0, 1.05, d * 0.5 - 0.012)], pal["glass"], root)
    C.add_quad_label("BADGE_PLATE_FIRE", 0.36, 0.18, 0.0, 1.76, d * 0.5 + 0.002, pal["sign_gas"], root, "+Z")


def build_room_console(root: bpy.types.Object, pal: dict) -> None:
    """Dual/triple-monitor NOC ops console desk w/ HMI_SCREEN_L / HMI_SCREEN_R."""
    dw, dh, dd = 1.84, 0.76, 0.84
    # Desk legs, modesty panel, desktop, monitor riser
    frame = [
        (0.06, dh - 0.04, dd - 0.08, -dw * 0.5 + 0.08, (dh - 0.04) * 0.5, 0.0),
        (0.06, dh - 0.04, dd - 0.08, dw * 0.5 - 0.08, (dh - 0.04) * 0.5, 0.0),
        (dw - 0.16, 0.48, 0.03, 0.0, 0.38, -dd * 0.5 + 0.12),
        (0.32, 0.08, 0.08, -0.56, 0.80, -0.18),   # monitor stand L
        (0.32, 0.08, 0.08, 0.56, 0.80, -0.18),    # monitor stand R
        (0.05, 0.28, 0.05, -0.56, 0.94, -0.20),
        (0.05, 0.28, 0.05, 0.56, 0.94, -0.20),
        (0.56, 0.35, 0.028, -0.56, 1.07, -0.18),  # bezel L
        (0.56, 0.35, 0.028, 0.0, 1.07, -0.21),    # bezel center
        (0.56, 0.35, 0.028, 0.56, 1.07, -0.18),   # bezel R
    ]
    _merge_boxes_mesh("GEO_CONSOLE_FRAME", frame, pal["tex_panel_dark"], root, bevel=0.003)

    # Desktop + keyboard/mouse tray
    _merge_boxes_mesh("GEO_CONSOLE_TOP", [(dw, 0.042, dd, 0.0, dh - 0.021, 0.0)], pal["desk_top"], root, bevel=0.004)
    _merge_boxes_mesh("GEO_KEYBOARD", [(0.44, 0.016, 0.15, 0.0, dh + 0.008, 0.16)], pal["dark_steel"], root, bevel=0.002)

    # UV [0,1] HMI screens
    C.add_quad_label("HMI_SCREEN_L", 0.52, 0.31, -0.56, 1.07, -0.164, pal["hmi_ops"], root, "+Z")
    C.add_quad_label("HMI_SCREEN_C", 0.52, 0.31, 0.0, 1.07, -0.194, pal["hmi_ops"], root, "+Z")
    C.add_quad_label("HMI_SCREEN_R", 0.52, 0.31, 0.56, 1.07, -0.164, pal["hmi_ops"], root, "+Z")


# ===========================================================================
# 4. MEP Fire Props (9) — classified 'connector' (<=2500 tris, <=3 static mats)
# ===========================================================================
def build_mep_fm200_bank(root: bpy.types.Object, pal: dict) -> None:
    """Twin FM-200 gas bottle rack (floor, <=3 static mats)."""
    _merge_boxes_mesh(
        "GEO_BANK_FRAME",
        [
            (0.76, 0.04, 0.38, 0.0, 0.02, 0.0),
            (0.76, 0.04, 0.04, 0.0, 0.96, -0.17),
            (0.04, 1.15, 0.04, -0.36, 0.575, -0.17),
            (0.04, 1.15, 0.04, 0.36, 0.575, -0.17),
            (0.76, 0.04, 0.04, 0.0, 1.13, -0.17),
        ],
        pal["dark_steel"], root, bevel=0.002,
    )
    _merge_cylinders_mesh(
        "GEO_BANK_CYLINDERS",
        [(0.145, 1.32, -0.18, 0.70, 0.01, "Y", 18), (0.145, 1.32, 0.18, 0.70, 0.01, "Y", 18)],
        pal["fire_red"], root,
    )
    _merge_cylinders_mesh(
        "GEO_BANK_VALVES",
        [(0.038, 0.14, -0.18, 1.43, 0.01, "Y", 12), (0.038, 0.14, 0.18, 1.43, 0.01, "Y", 12),
         (0.024, 0.42, 0.0, 1.54, 0.01, "X", 10), (0.026, 0.22, 0.0, 1.65, 0.01, "Y", 10)],
        pal["brass"], root,
    )


def build_mep_nozzle_360(root: bpy.types.Object, pal: dict) -> None:
    """Ceiling 360-degree gas suppression discharge nozzle (anchor_origin)."""
    _merge_cylinders_mesh(
        "GEO_NOZZLE_BODY",
        [(0.042, 0.06, 0.0, 0.0, -0.03, "Z", 16), (0.022, 0.08, 0.0, 0.0, -0.07, "Z", 14)],
        pal["brass"], root,
    )
    _merge_cylinders_mesh("GEO_NOZZLE_PLATE", [(0.075, 0.012, 0.0, 0.0, -0.006, "Z", 18)], pal["galv"], root)


def build_mep_detector_smoke_heat(root: bpy.types.Object, pal: dict) -> None:
    """Ceiling dual optical smoke/heat detector puck (anchor_origin)."""
    _merge_cylinders_mesh(
        "GEO_DETECTOR_BODY",
        [(0.056, 0.020, 0.0, 0.0, -0.010, "Z", 20), (0.046, 0.026, 0.0, 0.0, -0.032, "Z", 20)],
        pal["white_enamel"], root,
    )
    _merge_cylinders_mesh("GEO_DETECTOR_RING", [(0.048, 0.008, 0.0, 0.0, -0.024, "Z", 20)], pal["dark_steel"], root)
    C.add_led("STATUS_LED_DET", 0.030, 0.0, -0.045, 0.008, 0.008, 0.006,
              pal["led_green"], root, {"component_type": "status_led", "led_channel": "alarm"})


def build_mep_relief_damper(root: bpy.types.Object, pal: dict) -> None:
    """Wall-mounted overpressure relief damper w/ louvers (wall)."""
    w, h, d = 0.56, 0.38, 0.12
    frame = [
        (w, 0.035, d, 0.0, h * 0.5 - 0.0175, d * 0.5),
        (w, 0.035, d, 0.0, -h * 0.5 + 0.0175, d * 0.5),
        (0.035, h - 0.07, d, -w * 0.5 + 0.0175, 0.0, d * 0.5),
        (0.035, h - 0.07, d, w * 0.5 - 0.0175, 0.0, d * 0.5),
    ]
    _merge_boxes_mesh("GEO_DAMPER_FRAME", frame, pal["frame_grey"], root, bevel=0.002)
    louvers = [(w - 0.08, 0.018, 0.06, 0.0, -0.11 + i * 0.055, d * 0.55) for i in range(5)]
    _merge_boxes_mesh("GEO_DAMPER_LOUVERS", louvers, pal["galv"], root, bevel=0.001)


def build_mep_exit_sign(root: bpy.types.Object, pal: dict) -> None:
    """Wall-mounted illuminated green EXIT sign (wall)."""
    _merge_boxes_mesh("GEO_EXIT_HOUSING", [(0.36, 0.16, 0.048, 0.0, 0.0, 0.024)], pal["white_enamel"], root, bevel=0.003)
    C.add_quad_label("BADGE_PLATE_EXIT", 0.33, 0.13, 0.0, 0.0, 0.049, pal["sign_exit"], root, "+Z")


def build_mep_gas_warning_sign(root: bpy.types.Object, pal: dict) -> None:
    """Wall-mounted FM-200 gas discharge warning sign (wall)."""
    _merge_boxes_mesh("GEO_WARN_HOUSING", [(0.38, 0.18, 0.032, 0.0, 0.0, 0.016)], pal["dark_steel"], root, bevel=0.002)
    C.add_quad_label("BADGE_PLATE_WARN", 0.36, 0.16, 0.0, 0.0, 0.033, pal["sign_gas"], root, "+Z")


def build_mep_leak_panel(root: bpy.types.Object, pal: dict) -> None:
    """Wall-mounted water leak detection control box (wall)."""
    _merge_boxes_mesh("GEO_LEAK_BOX", [(0.32, 0.24, 0.10, 0.0, 0.0, 0.05)], pal["frame_grey"], root, bevel=0.003)
    C.add_quad_label("HMI_SCREEN_LEAK", 0.26, 0.14, 0.0, 0.02, 0.101, pal["sign_leak"], root, "+Z")
    C.add_led("STATUS_LED_LEAK", 0.09, -0.08, 0.103, 0.016, 0.016, 0.008,
              pal["led_green"], root, {"component_type": "status_led", "led_channel": "leak"})


def build_mep_meb_panel(root: bpy.types.Object, pal: dict) -> None:
    """Wall-mounted Main Earthing Bar (MEB) enclosure with copper busbar (wall)."""
    _merge_boxes_mesh("GEO_MEB_BOX", [(0.42, 0.28, 0.10, 0.0, 0.0, 0.05)], pal["frame_grey"], root, bevel=0.003)
    _merge_boxes_mesh("GEO_MEB_BUSBAR", [(0.32, 0.05, 0.016, 0.0, -0.04, 0.108)], pal["copper"], root, bevel=0.001)
    C.add_quad_label("BADGE_PLATE_MEB", 0.30, 0.11, 0.0, 0.06, 0.101, pal["sign_meb"], root, "+Z")


def build_mep_co2_extinguisher(root: bpy.types.Object, pal: dict) -> None:
    """Portable CO2 fire extinguisher with horn nozzle (floor)."""
    _merge_cylinders_mesh(
        "GEO_EXT_TANK",
        [(0.075, 0.50, 0.0, 0.25, 0.0, "Y", 18), (0.048, 0.06, 0.0, 0.52, 0.0, "Y", 14)],
        pal["fire_red"], root,
    )
    _merge_cylinders_mesh("GEO_EXT_VALVE", [(0.022, 0.07, 0.0, 0.58, 0.0, "Y", 12)], pal["brass"], root)
    _merge_boxes_mesh(
        "GEO_EXT_HORN",
        [
            (0.024, 0.016, 0.10, 0.0, 0.61, 0.03),
            (0.055, 0.055, 0.14, 0.06, 0.42, 0.05),
        ],
        pal["rubber"], root, bevel=0.002,
    )


# ===========================================================================
# 5. Building Exterior v3.1 Upgrades (3) — match legacy dims exactly, LOD0/1/2
# ===========================================================================
def build_building_rooftop_hvac(root: bpy.types.Object, pal: dict) -> None:
    """Rooftop chiller/HVAC unit matching legacy dims [5.40, 1.57, 2.80]."""
    w, h, d = 5.40, 1.57, 2.80
    # Base steel skid frame + main condenser cabinet
    skid = [
        (w, 0.16, 0.20, 0.0, 0.08, -d * 0.5 + 0.10),
        (w, 0.16, 0.20, 0.0, 0.08, d * 0.5 - 0.10),
        (w - 0.10, 1.18, d - 0.16, 0.0, 0.75, 0.0),
    ]
    _merge_boxes_mesh("GEO_HVAC_BODY", skid, pal["tex_hvac"], root, bevel=0.015)

    # Dark louver banks along front & rear faces + fan shrouds
    louvers = []
    for zsign in (-1, 1):
        for i in range(4):
            lx = -1.9 + i * 1.26
            louvers.append((1.04, 0.88, 0.08, lx, 0.76, zsign * (d * 0.5 - 0.04)))
    _merge_boxes_mesh("GEO_HVAC_LOUVERS", louvers, pal["dark_steel"], root, bevel=0.004)

    # 3 top axial fan cowls reaching exact h = 1.57m (center Y = 1.34 + 0.23/2 = 1.455)
    cowls = [
        (0.68, 0.23, -1.65, 1.455, 0.0, "Y", 24),
        (0.68, 0.23, 0.0, 1.455, 0.0, "Y", 24),
        (0.68, 0.23, 1.65, 1.455, 0.0, "Y", 24),
    ]
    _merge_cylinders_mesh("GEO_HVAC_COWLS", cowls, pal["frame_grey"], root)
    blades = [
        (0.56, 0.04, -1.65, 1.42, 0.0, "Y", 12),
        (0.56, 0.04, 0.0, 1.42, 0.0, "Y", 12),
        (0.56, 0.04, 1.65, 1.42, 0.0, "Y", 12),
    ]
    _merge_cylinders_mesh("GEO_HVAC_FANS", blades, pal["dark_steel"], root)


def build_building_entrance_canopy(root: bpy.types.Object, pal: dict) -> None:
    """Building entrance glass & steel canopy matching legacy dims [3.40, 2.333, 1.35]."""
    w, h, d = 3.40, 2.333, 1.35
    # Structural side columns + rear header beam + cantilevered fascia
    steel = [
        (0.14, h - 0.16, 0.14, -w * 0.5 + 0.18, (h - 0.16) * 0.5, d * 0.5 - 0.18),
        (0.14, h - 0.16, 0.14, w * 0.5 - 0.18, (h - 0.16) * 0.5, d * 0.5 - 0.18),
        (w, 0.18, 0.16, 0.0, h - 0.09, -d * 0.5 + 0.08),
        (w, 0.16, 0.14, 0.0, h - 0.08, d * 0.5 - 0.07),
        (0.14, 0.16, d - 0.30, -w * 0.5 + 0.07, h - 0.08, 0.0),
        (0.14, 0.16, d - 0.30, w * 0.5 - 0.07, h - 0.08, 0.0),
        (0.08, 0.10, d - 0.30, -0.78, h - 0.09, 0.0),
        (0.08, 0.10, d - 0.30, 0.78, h - 0.09, 0.0),
    ]
    _merge_boxes_mesh("GEO_CANOPY_FRAME", steel, pal["tex_canopy"], root, bevel=0.008)
    _merge_boxes_mesh("GEO_CANOPY_GLASS", [(w - 0.28, 0.025, d - 0.30, 0.0, h - 0.04, 0.0)], pal["glass"], root)
    # Column base anchor plates
    _merge_boxes_mesh(
        "GEO_CANOPY_BASES",
        [
            (0.24, 0.04, 0.24, -w * 0.5 + 0.18, 0.02, d * 0.5 - 0.18),
            (0.24, 0.04, 0.24, w * 0.5 - 0.18, 0.02, d * 0.5 - 0.18),
        ],
        pal["galv"], root, bevel=0.003,
    )


def build_building_riser_shaft(root: bpy.types.Object, pal: dict) -> None:
    """Exterior MEP/telecom riser shaft module matching legacy dims [0.98, 1.00, 0.98]."""
    w, h, d = 0.98, 1.00, 0.98
    _merge_boxes_mesh(
        "GEO_RISER_CORE",
        [
            (w - 0.04, h - 0.08, d - 0.04, 0.0, h * 0.5, 0.0),
            (w, 0.04, d, 0.0, 0.02, 0.0),
            (w, 0.04, d, 0.0, h - 0.02, 0.0),
        ],
        pal["tex_riser"], root, bevel=0.006,
    )
    # Vertical exterior service door ribs & conduit pipes
    _merge_boxes_mesh(
        "GEO_RISER_TRIM",
        [
            (0.06, h - 0.10, 0.03, -0.34, h * 0.5, d * 0.5 - 0.015),
            (0.06, h - 0.10, 0.03, 0.34, h * 0.5, d * 0.5 - 0.015),
            (0.56, 0.05, 0.03, 0.0, 0.20, d * 0.5 - 0.015),
            (0.56, 0.05, 0.03, 0.0, 0.80, d * 0.5 - 0.015),
        ],
        pal["dark_steel"], root, bevel=0.002,
    )
    _merge_cylinders_mesh(
        "GEO_RISER_CONDUITS",
        [(0.032, h - 0.08, -0.42, h * 0.5, 0.36, "Y", 12), (0.032, h - 0.08, 0.42, h * 0.5, 0.36, "Y", 12)],
        pal["galv"], root,
    )


# ===========================================================================
# Asset Registry (25 assets)
# ===========================================================================
ASSETS = [
    # 1. Cable Trays (7)
    ("tray_straight_1m", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None,
     lambda r, p: build_tray_straight(1.0, "tray_straight_1m", r, p)),
    ("tray_straight_2m", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None,
     lambda r, p: build_tray_straight(2.0, "tray_straight_2m", r, p)),
    ("tray_elbow_90", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None, build_tray_elbow_90),
    ("tray_tee", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None, build_tray_tee),
    ("tray_cross", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None, build_tray_cross),
    ("tray_waterfall_drop", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None, build_tray_waterfall_drop),
    ("tray_endcap", "cable_tray_prop", "anchor_origin", "trays", False, (0.82, 0.60, 0.05, 1.0), None, build_tray_endcap),
    # 2. Cold Aisle Containment (2)
    ("cold_aisle_end_door", "facility", "floor", "cold_aisle", True, (0.18, 0.22, 0.27, 1.0), (0.58, 0.74, 0.82, 1.0), build_cold_aisle_end_door),
    ("cold_aisle_skylight", "cold_aisle_prop", "anchor_origin", "cold_aisle", False, (0.35, 0.42, 0.48, 1.0), None, build_cold_aisle_skylight),
    # 3. Room Structure & Ops (4)
    ("room_column", "facility", "floor", "room_facilities", True, (0.48, 0.50, 0.53, 1.0), (0.82, 0.60, 0.05, 1.0), build_room_column),
    ("room_door", "facility", "floor", "room_facilities", True, (0.58, 0.61, 0.65, 1.0), (0.18, 0.21, 0.26, 1.0), build_room_door),
    ("room_fire", "facility", "floor", "room_facilities", True, (0.18, 0.21, 0.26, 1.0), (0.66, 0.07, 0.07, 1.0), build_room_fire),
    ("room_console", "facility", "floor", "room_facilities", True, (0.18, 0.21, 0.26, 1.0), (0.10, 0.50, 0.68, 1.0), build_room_console),
    # 4. MEP Fire Props (9)
    ("mep_fm200_bank", "mep_prop", "floor", "mep", False, (0.66, 0.07, 0.07, 1.0), None, build_mep_fm200_bank),
    ("mep_nozzle_360", "mep_prop", "anchor_origin", "mep", False, (0.76, 0.58, 0.20, 1.0), None, build_mep_nozzle_360),
    ("mep_detector_smoke_heat", "mep_prop", "anchor_origin", "mep", False, (0.74, 0.76, 0.78, 1.0), None, build_mep_detector_smoke_heat),
    ("mep_relief_damper", "mep_prop", "wall", "mep", False, (0.40, 0.44, 0.48, 1.0), None, build_mep_relief_damper),
    ("mep_exit_sign", "mep_prop", "wall", "mep", False, (0.08, 0.48, 0.22, 1.0), None, build_mep_exit_sign),
    ("mep_gas_warning_sign", "mep_prop", "wall", "mep", False, (0.72, 0.14, 0.12, 1.0), None, build_mep_gas_warning_sign),
    ("mep_leak_panel", "mep_prop", "wall", "mep", False, (0.28, 0.31, 0.36, 1.0), None, build_mep_leak_panel),
    ("mep_meb_panel", "mep_prop", "wall", "mep", False, (0.28, 0.31, 0.36, 1.0), None, build_mep_meb_panel),
    ("mep_co2_extinguisher", "mep_prop", "floor", "mep", False, (0.66, 0.07, 0.07, 1.0), None, build_mep_co2_extinguisher),
    # 5. Building Exterior v3.1 Upgrades (3)
    ("building_rooftop_hvac", "building", "floor", "building", True, (0.54, 0.58, 0.62, 1.0), (0.16, 0.19, 0.23, 1.0), build_building_rooftop_hvac),
    ("building_entrance_canopy", "building", "floor", "building", True, (0.22, 0.26, 0.32, 1.0), (0.58, 0.74, 0.82, 1.0), build_building_entrance_canopy),
    ("building_riser_shaft", "building", "floor", "building", True, (0.38, 0.42, 0.47, 1.0), (0.16, 0.19, 0.23, 1.0), build_building_riser_shaft),
]


def _parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--no-thumbs", action="store_true")
    p.add_argument("--only", type=str, default="")
    return p.parse_args(argv)


def main() -> None:
    args = _parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    total_bytes = 0
    built: list[tuple[str, int, str]] = []

    for key, cat, mount_ref, folder, needs_lod, main_rgba, acc_rgba, builder in ASSETS:
        if only and key not in only:
            continue
        C.clear_scene()
        _reset_local_cache()
        pal = _build_palette()
        root = C.create_root()
        builder(root, pal)
        bpy.context.view_layer.update()
        mn, mx, dm = _align_root_children(root, mount_ref)

        extras = _make_extras(
            asset_key=key,
            category=cat,
            mount_reference=mount_ref,
            dimensions_m=tuple(dm),
            airflow="upflow" if key == "building_rooftop_hvac" else "none",
        )
        C.set_scene_extras(extras)
        C.save_blend(f"{folder}/{key}.blend")

        paths, mn, mx, exact_dims = _export_glb_compact(f"{key}.glb", quality=74)
        lod0_size = paths[1].stat().st_size
        total_bytes += lod0_size

        if not args.no_thumbs:
            _render_webp_thumbs(key, mn, mx, include_ortho=needs_lod)

        if needs_lod:
            _export_lod_compact(f"{key}.glb", "LOD1", mn, mx, main_rgba, acc_rgba, extras)
            _export_lod_compact(f"{key}.glb", "LOD2", mn, mx, main_rgba, None, extras)
            for tier_dir in ("lod1", "lod2"):
                lp = C.PUBLIC_GLB_DIR / tier_dir / f"{key}.glb"
                if lp.exists():
                    total_bytes += lp.stat().st_size

        built.append((key, lod0_size, mount_ref))
        print(f"BUILT {key:26s} {mount_ref:13s} {lod0_size / 1024:6.1f} KB  dims={exact_dims}")

    # Count thumbnails size
    thumb_bytes = 0
    for key, _, _, _, needs_lod, _, _, _ in ASSETS:
        if only and key not in only:
            continue
        for suf in (("_front", "_rear", "_thumb") if needs_lod else ("_thumb",)):
            tf = THUMB_DIR / f"{key}{suf}.webp"
            if tf.exists():
                thumb_bytes += tf.stat().st_size

    print(f"\nBuilt {len(built)} assets. GLB total={total_bytes / 1024:.1f} KB, Thumbs={thumb_bytes / 1024:.1f} KB, Combined={(total_bytes + thumb_bytes) / 1048576:.2f} MB")


if __name__ == "__main__":
    main()
