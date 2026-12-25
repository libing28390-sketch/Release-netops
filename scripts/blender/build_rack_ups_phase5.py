"""Build Phase 5 rack-mounted UPS units, EBM battery packs, and rack-UPS FRUs (12 v3.1 assets).

Covers docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §8.2, §2.2, §4.4, §11, §13:
  1. Independent Vendor Rack UPS (5 distinct industrial designs, 2U, center_full_depth, pending_verification):
     - apc_smartups_srt_2u   (black/silver bezel + APC green accent + tilted LCD pod)
     - vertiv_gxt5_2u        (graphite + Vertiv orange trim + angular color LCD fascia)
     - huawei_ups2000g_2u    (satin metallic grey + Huawei red trim + split-bar grille)
     - eaton_9px_2u          (charcoal ribbed vent + brushed silver right fascia + Eaton blue + rotatable LCD)
     - kebos_rack_ups_2u     (industrial dark-grey + KEBOS cobalt-blue & orange trim + centered console)
  2. Generic Rack UPS & EBM Battery Packs (5 registry draft entries, center_full_depth, generic_standard):
     - rack__1u_ups
     - rack__2u_ups
     - rack__3u_ups
     - rack__2u_ups_battery_pack
     - rack__3u_ups_battery_pack
  3. Rack UPS FRUs (2, anchor_origin, generic_standard, <= 60 KiB, <= 1,200 tris):
     - fru_ups_batt_drawer   (hot-swap 4-cell battery cartridge w/ pull handle & rear blind-mate)
     - fru_ups_snmp_card     (SNMP network management card w/ RJ45, thumbscrews, PCB & status LED)

Budget & guardrails:
  - Total slice output <= 2.5 MB across all 12 assets (LOD0/1/2 GLBs + Cycles CPU WebP thumbs).
  - Compact 512px (hosts) / 256px (FRUs) numpy procedural PBR textures, WebP q=72-76.
  - <= 5 static materials, <= 2 dynamic LED materials, <= 4,500 tris LOD0 hosts, <= 1,200 tris FRUs.
  - Pure glTF 2.0 Core + EXT_texture_webp + KHR_materials_emissive_strength (zero Draco/KTX2/KHR_texture_transform).
  - NEVER calls bpy.ops.wm.read_factory_settings().

Usage:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background \
      --python scripts/blender/build_rack_ups_phase5.py -- [--only k1,k2] [--skip-thumbs] [--validate-blend] [--preview-dir DIR]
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
import validate_blend as VB

TEX_CACHE_DIR = C.SRC_BLEND_DIR / "_rack_ups_tex"
BLEND_UPS_DIR = C.SRC_BLEND_DIR / "power_rack" / "ups_rack"
BLEND_BATT_DIR = C.SRC_BLEND_DIR / "power_rack" / "battery_pack"
BLEND_FRU_DIR = C.SRC_BLEND_DIR / "power_rack" / "fru"

EAR_W = C.EAR_OUTER_W  # 0.4826 m
HOLE_X = C.HOLE_SPACING_X * 0.5  # 0.2325 m
BODY_W = 0.440

_TEX_CACHE: dict[str, bpy.types.Image] = {}


# ---------------------------------------------------------------------------
# Color & compact procedural PBR texture helpers (readable luma [#1B222C..#DCE2E8])
# ---------------------------------------------------------------------------

def _srgb_to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb(r: int, g: int, b: int) -> tuple[float, float, float, float]:
    return (_srgb_to_lin(r / 255.0), _srgb_to_lin(g / 255.0), _srgb_to_lin(b / 255.0), 1.0)


def _clear_scene() -> None:
    _TEX_CACHE.clear()
    C.clear_scene()


def _save_np_image(name: str, arr_rgba: np.ndarray, colorspace: str, out_path: Path) -> bpy.types.Image:
    h, w, _ = arr_rgba.shape
    img = bpy.data.images.new(name, width=w, height=h, alpha=False, float_buffer=False)
    img.colorspace_settings.name = colorspace
    flat = np.flipud(arr_rgba).astype(np.float32).ravel()
    img.pixels.foreach_set(flat)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.filepath_raw = str(out_path)
    img.file_format = "PNG"
    img.save()
    img.pack()
    return img


def _ensure_pbr_images(
    prefix: str,
    rgb255: tuple[int, int, int],
    roughness: float,
    metallic: float,
    size: int = 512,
    seed: int = 1,
    brushed: bool = False,
) -> tuple[bpy.types.Image, bpy.types.Image, bpy.types.Image]:
    TEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p_alb = TEX_CACHE_DIR / f"{prefix}_{size}_albedo.png"
    p_orm = TEX_CACHE_DIR / f"{prefix}_{size}_orm.png"
    p_nrm = TEX_CACHE_DIR / f"{prefix}_{size}_normal.png"

    ca = _TEX_CACHE.get(f"{prefix}_{size}_a")
    co = _TEX_CACHE.get(f"{prefix}_{size}_o")
    cn = _TEX_CACHE.get(f"{prefix}_{size}_n")
    if ca and co and cn and ca.name in bpy.data.images and co.name in bpy.data.images and cn.name in bpy.data.images:
        return ca, co, cn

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
            # Smooth horizontal brushed metallic grain (ultra-compact in WebP)
            row = rng.normal(0.0, 0.012, size=(size, 1))
            n = np.clip(np.repeat(row, size, axis=1), -0.035, 0.035)
        else:
            # Smooth macro powder-coat texture (clean WebP compression, ~3-6 KB per 512px)
            coarse_s = max(16, size // 8)
            coarse = rng.normal(0.0, 0.010, size=(coarse_s, coarse_s))
            n = np.clip(np.repeat(np.repeat(coarse, size // coarse_s, axis=0), size // coarse_s, axis=1), -0.03, 0.03)

        base = np.array(rgb255, dtype=np.float32) / 255.0
        alb = np.ones((size, size, 4), dtype=np.float32)
        for ch in range(3):
            alb[:, :, ch] = np.clip(base[ch] * (1.0 + n), 30 / 255.0, 222 / 255.0)
        img_a = _save_np_image(f"IMG_{prefix}_ALB", alb, "sRGB", p_alb)

        orm = np.ones((size, size, 4), dtype=np.float32)
        orm[:, :, 0] = np.clip(0.95 + n * 0.4, 0.88, 1.0)
        orm[:, :, 1] = np.clip(roughness - n * 0.4, 0.26, 0.88)
        orm[:, :, 2] = np.clip(metallic, 0.0, 1.0)
        img_o = _save_np_image(f"IMG_{prefix}_ORM", orm, "Non-Color", p_orm)

        nrm_s = max(64, size // 4)
        nrm = np.empty((nrm_s, nrm_s, 4), dtype=np.float32)
        nrm[:, :, 0] = 0.5
        nrm[:, :, 1] = 0.5
        nrm[:, :, 2] = 1.0
        nrm[:, :, 3] = 1.0
        img_n = _save_np_image(f"IMG_{prefix}_NRM", nrm, "Non-Color", p_nrm)

    _TEX_CACHE[f"{prefix}_{size}_a"] = img_a
    _TEX_CACHE[f"{prefix}_{size}_o"] = img_o
    _TEX_CACHE[f"{prefix}_{size}_n"] = img_n
    return img_a, img_o, img_n


def _make_tex_mat(
    name: str,
    prefix: str,
    rgb255: tuple[int, int, int],
    roughness: float = 0.46,
    metallic: float = 0.38,
    size: int = 512,
    seed: int = 1,
    brushed: bool = False,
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

    img_a, img_o, img_n = _ensure_pbr_images(prefix, rgb255, roughness, metallic, size=size, seed=seed, brushed=brushed)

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
    nrm_node.inputs["Strength"].default_value = 0.10
    nt.links.new(tex_n.outputs["Color"], nrm_node.inputs["Color"])
    nt.links.new(nrm_node.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def _make_solid_mat(
    name: str,
    rgb255: tuple[int, int, int],
    metallic: float = 0.15,
    roughness: float = 0.45,
    emissive_rgb255: tuple[int, int, int] | None = None,
    emissive_strength: float = 0.0,
) -> bpy.types.Material:
    em = None
    if emissive_rgb255 is not None and emissive_strength > 0.0:
        r, g, b = emissive_rgb255
        em = (_srgb_to_lin(r / 255.0), _srgb_to_lin(g / 255.0), _srgb_to_lin(b / 255.0))
    return C.make_solid_pbr(
        name,
        _rgb(*rgb255),
        metallic=metallic,
        roughness=max(0.25, roughness),
        emissive=em,
        emissive_strength=emissive_strength,
    )


# ---------------------------------------------------------------------------
# Compact hardware geometry primitives (all glTF +Y up, +Z front coords)
# ---------------------------------------------------------------------------

def _box(bm: bmesh.types.BMesh, w: float, h: float, d: float, gx: float, gy: float, gz: float) -> None:
    C.add_box_to_bm(bm, w, h, d, gx, gy, gz)


def _rot_box(
    bm: bmesh.types.BMesh,
    w: float, h: float, d: float,
    gx: float, gy: float, gz: float,
    rx_deg: float = 0.0, ry_deg: float = 0.0, rz_deg: float = 0.0,
) -> None:
    """Add a box rotated in glTF Euler angles (rx around X, ry around Y, rz around Z)."""
    # glTF (gx, gy, gz) -> Blender (gx, -gz, gy); glTF +X = Bl +X, glTF +Y = Bl +Z, glTF +Z = Bl -Y
    pos = C.bl_pos(gx, gy, gz)
    bx, by, bz = C.bl_box_dims(w, h, d)
    m = (
        Matrix.Translation(pos)
        @ Matrix.Rotation(math.radians(ry_deg), 4, "Z")
        @ Matrix.Rotation(math.radians(-rz_deg), 4, "Y")
        @ Matrix.Rotation(math.radians(rx_deg), 4, "X")
        @ Matrix.Diagonal((bx, by, bz, 1.0))
    )
    bmesh.ops.create_cube(bm, size=1.0, matrix=m)


def _cyl(
    bm: bmesh.types.BMesh,
    radius: float, length: float,
    gx: float, gy: float, gz: float,
    axis: str = "Z", segs: int = 12,
) -> None:
    p = C.bl_pos(gx, gy, gz)
    m = Matrix.Translation(p)
    if axis == "Z":
        m = m @ Matrix.Rotation(math.pi / 2, 4, "X")
    elif axis == "X":
        m = m @ Matrix.Rotation(math.pi / 2, 4, "Y")
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=segs,
        radius1=radius, radius2=radius, depth=length, matrix=m,
    )


def _finish(
    name: str,
    bm: bmesh.types.BMesh,
    mat: bpy.types.Material,
    parent: bpy.types.Object,
    bevel: float = 0.0,
    bevel_segs: int = 1,
    uv_scale: float = 3.0,
) -> bpy.types.Object | None:
    if len(bm.verts) == 0:
        bm.free()
        return None
    if bevel > 0.0:
        # Only bevel macro boxes (edge length >= 0.035m) so small louvers/outlets stay crisp & ultra-low-poly!
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        macro_edges = [
            e for e in bm.edges
            if len(e.link_faces) == 2
            and e.calc_face_angle(0.0) > math.radians(32)
            and e.calc_length() >= 0.035
        ]
        if macro_edges:
            bmesh.ops.bevel(
                bm, geom=macro_edges, offset=bevel, segments=bevel_segs,
                profile=0.5, affect="EDGES", clamp_overlap=True,
            )
    return C._finalize_bm_obj(
        name, bm, mat, parent,
        bevel_w=0.0, bevel_segs=1,
        weighted_normal=False, uv_scale=uv_scale,
    )


def _add_tilted_quad(
    name: str,
    w: float, h: float,
    gx: float, gy: float, gz: float,
    tilt_x_deg: float,
    mat: bpy.types.Material,
    parent: bpy.types.Object,
) -> bpy.types.Object:
    """Create a UV [0,1] non-mirrored HMI quad tilted upward by tilt_x_deg around glTF X (+Z facing)."""
    bm = bmesh.new()
    hw, hh = w * 0.5, h * 0.5
    # In Blender space, front is -Y, up is +Z; tilting top back (+Y) rotates around Blender +X by -tilt_x_deg
    rot = Matrix.Rotation(math.radians(-tilt_x_deg), 3, "X")
    pts = [
        rot @ Vector((-hw, 0.0, -hh)),
        rot @ Vector((+hw, 0.0, -hh)),
        rot @ Vector((+hw, 0.0, +hh)),
        rot @ Vector((-hw, 0.0, +hh)),
    ]
    vs = [bm.verts.new(p) for p in pts]
    face = bm.faces.new(vs)
    uv_layer = bm.loops.layers.uv.verify()
    for loop, uv in zip(face.loops, [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]):
        loop[uv_layer].uv = uv
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = parent
    obj.location = C.bl_pos(gx, gy, gz)
    return obj


def _add_rack_ears(
    bm_ear: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    h: float,
    ear_z: float,
    height_u: int,
    with_handles: bool = True,
    handle_style: str = "u_bar",
    handle_depth: float = 0.022,
) -> None:
    """Add exact 19-inch EIA-310 rack mounting ears (outer span 0.4826 m) + optional grab handles."""
    ear_span = (EAR_W - BODY_W) * 0.5  # 0.0213 m per side
    ear_t = 0.0032
    ear_h = h - 0.0024  # strictly within nominal U height
    for sx in (-1.0, 1.0):
        ex = sx * (BODY_W * 0.5 + ear_span * 0.5)
        # Flange plate
        _box(bm_ear, ear_span, ear_h, ear_t, ex, 0.0, ear_z)
        # Side return bracket welded to chassis sidewall
        _box(bm_ear, 0.0025, ear_h, 0.026, sx * (BODY_W * 0.5 + 0.0012), 0.0, ear_z - 0.013)
        # 2x mounting slots per U (or 2 on 1U, 4 on 2U, 4 on 3U)
        slot_ys = [0.0] if height_u == 1 else (
            [-0.024, 0.024] if height_u == 2 else [-0.044, -0.015, 0.015, 0.044]
        )
        for sy in slot_ys:
            _box(bm_cav, 0.0095, 0.0062, ear_t + 0.0012, sx * HOLE_X, sy, ear_z)
        if with_handles:
            hx = sx * (BODY_W * 0.5 + ear_span * 0.36)
            hh = min(ear_h * 0.72, 0.064 if height_u >= 2 else 0.028)
            if handle_style == "u_bar":
                # Rugged U-shaped front rack pull handle
                _box(bm_ear, 0.0055, hh, 0.0055, hx, 0.0, ear_z + handle_depth)
                for sy in (-1.0, 1.0):
                    _box(bm_ear, 0.0055, 0.0055, handle_depth, hx, sy * (hh * 0.5 - 0.0028), ear_z + handle_depth * 0.5)
            elif handle_style == "angled_tab":
                # Sleek curved/angled aluminum pull loop (Huawei/Eaton style)
                _box(bm_ear, 0.0045, hh * 0.84, 0.0045, hx, 0.0, ear_z + handle_depth * 0.85)
                for sy in (-1.0, 1.0):
                    _box(bm_ear, 0.0045, 0.0050, handle_depth * 0.85, hx, sy * (hh * 0.40), ear_z + handle_depth * 0.42)


def _add_louver_grille(
    bm_slat: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    cx: float, cy: float, gz_front: float,
    w: float, h: float,
    rows: int = 5,
    facing: str = "+Z",
    slat_protrude: float = 0.0030,
) -> None:
    """Recessed horizontal louver intake/exhaust grille (clean low-poly)."""
    s = 1.0 if facing == "+Z" else -1.0
    # Dark recessed backing plate
    _box(bm_cav, w, h, 0.0020, cx, cy, gz_front - s * 0.0005)
    step = h / max(rows, 1)
    for i in range(rows):
        sy = cy - h * 0.5 + step * (i + 0.5)
        _box(bm_slat, w - 0.004, step * 0.44, slat_protrude, cx, sy, gz_front + s * (slat_protrude * 0.45))


def _add_vert_vent_slots(
    bm_slat: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    cx: float, cy: float, gz_front: float,
    w: float, h: float,
    cols: int = 12,
    facing: str = "+Z",
) -> None:
    s = 1.0 if facing == "+Z" else -1.0
    _box(bm_cav, w, h, 0.0020, cx, cy, gz_front - s * 0.0004)
    step = w / max(cols, 1)
    for i in range(cols):
        sx = cx - w * 0.5 + step * (i + 0.5)
        _box(bm_slat, step * 0.44, h - 0.003, 0.0026, sx, cy, gz_front + s * 0.0012)


def _add_c13_rear(bm_rim: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh, gx: float, gy: float, gz_rear: float) -> None:
    # Compact recessed IEC C13 rear outlet facing -Z (solid rim + dark throat + 3 pin bars)
    ow, oh = 0.025, 0.018
    iw, ih = 0.021, 0.014
    _box(bm_rim, ow, oh, 0.0032, gx, gy, gz_rear - 0.0014)
    _box(bm_cav, iw, ih, 0.0018, gx, gy, gz_rear - 0.0024)
    for dx, dy in [(0.0, 0.0030), (-0.0054, -0.0022), (0.0054, -0.0022)]:
        _box(bm_rim, 0.0020, 0.0038, 0.0014, gx + dx, gy + dy, gz_rear - 0.0030)


def _add_c19_rear(bm_rim: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh, gx: float, gy: float, gz_rear: float) -> None:
    """Compact recessed IEC C19 16A/20A rear outlet facing -Z."""
    ow, oh = 0.031, 0.023
    iw, ih = 0.026, 0.018
    _box(bm_rim, ow, oh, 0.0036, gx, gy, gz_rear - 0.0016)
    _box(bm_cav, iw, ih, 0.0018, gx, gy, gz_rear - 0.0026)
    for dx, dy in [(0.0, 0.0040), (-0.0066, -0.0032), (0.0066, -0.0032)]:
        _box(bm_rim, 0.0052, 0.0020, 0.0014, gx + dx, gy + dy, gz_rear - 0.0032)


def _add_inlet_rear(
    bm_rim: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_rear: float,
    kind: str = "c20",
) -> None:
    """Recessed IEC C14 or C20 power inlet facing -Z."""
    ow, oh = (0.033, 0.024) if kind == "c20" else (0.027, 0.020)
    iw, ih = ow - 0.0044, oh - 0.0044
    _box(bm_rim, ow, oh, 0.0038, gx, gy, gz_rear - 0.0017)
    _box(bm_cav, iw, ih, 0.0018, gx, gy, gz_rear - 0.0028)
    pins = (
        [(0.0, 0.0042, 0.0046, 0.0018), (-0.0068, -0.0032, 0.0046, 0.0018), (0.0068, -0.0032, 0.0046, 0.0018)]
        if kind == "c20"
        else [(0.0, 0.0034, 0.0020, 0.0042), (-0.0060, -0.0026, 0.0020, 0.0042), (0.0060, -0.0026, 0.0020, 0.0042)]
    )
    for dx, dy, pw, ph in pins:
        _box(bm_rim, pw, ph, 0.0026, gx + dx, gy + dy, gz_rear - 0.0036)


def _add_anderson_dc_rear(
    bm_body: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_accent: bmesh.types.BMesh,
    gx: float, gy: float, gz_rear: float,
    scale: float = 1.0,
) -> None:
    """Heavy-duty Anderson SB50/SB120 dual-pole DC battery interconnect socket on rear (-Z)."""
    ow, oh = 0.034 * scale, 0.020 * scale
    _box(bm_body, ow + 0.008, oh + 0.006, 0.003, gx, gy, gz_rear - 0.0015)
    _box(bm_accent, ow, oh, 0.006, gx, gy, gz_rear - 0.0045)
    # Twin recessed polarised DC blade bays (Red+/Black-)
    for sx in (-1.0, 1.0):
        _box(bm_cav, ow * 0.36, oh * 0.64, 0.003, gx + sx * ow * 0.23, gy, gz_rear - 0.0068)
        _box(bm_body, ow * 0.16, oh * 0.24, 0.004, gx + sx * ow * 0.23, gy, gz_rear - 0.0062)


def _add_breaker_rear(
    bm_body: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_accent: bmesh.types.BMesh,
    gx: float, gy: float, gz_rear: float,
    h: float = 0.022,
) -> None:
    _box(bm_cav, 0.016, h, 0.004, gx, gy, gz_rear - 0.002)
    _box(bm_accent, 0.010, h * 0.45, 0.007, gx, gy + h * 0.06, gz_rear - 0.0045)
    for sx in (-1.0, 1.0):
        _box(bm_body, 0.0020, h + 0.002, 0.006, gx + sx * 0.0095, gy, gz_rear - 0.003)


def _add_snmp_bay_rear(
    bm_body: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    gx: float, gy: float, gz_rear: float,
    w: float = 0.115, h: float = 0.032,
) -> None:
    """Recessed rear SmartSlot / SNMP management card bay (with blank bezel guide rails)."""
    p = C.bl_pos(gx, gy, gz_rear)
    C.add_frame_ring_bm(bm_body, p.x, p.y + 0.0014, p.z, w + 0.006, h + 0.006, w, h, 0.0030, facing="-Z")
    _box(bm_cav, w - 0.002, h - 0.002, 0.0020, gx, gy, gz_rear - 0.0004)
    # Thumbscrew bosses on left & right edges
    for sx in (-1.0, 1.0):
        _cyl(bm_body, 0.0032, 0.0045, gx + sx * (w * 0.5 - 0.006), gy, gz_rear - 0.0025, axis="Z", segs=8)


def _add_compact_fan_rear(
    name: str,
    gx: float, gy: float, gz_rear: float,
    radius: float,
    mat_blade: bpy.types.Material,
    mat_guard: bpy.types.Material,
    mat_cav: bpy.types.Material,
    parent: bpy.types.Object,
) -> bpy.types.Object:
    """Compact low-poly (~180 tris) rear axial exhaust fan with ROT_FAN_* node & wire guard."""
    rot = bpy.data.objects.new(name, None)
    rot.empty_display_type = "ARROWS"
    rot.empty_display_size = radius * 0.5
    rot.parent = parent
    rot.location = C.bl_pos(gx, gy, gz_rear - 0.002)
    bpy.context.scene.collection.objects.link(rot)

    # Dark shroud disc (12 segs)
    bm_s = bmesh.new()
    _cyl(bm_s, radius * 0.96, 0.003, gx, gy, gz_rear - 0.001, axis="Z", segs=12)
    _finish(f"GEO_{name}_SHROUD", bm_s, mat_cav, parent, uv_scale=6.0)

    # 7 pitched blades + hub merged into one mesh under ROT_FAN_*
    bm_b = bmesh.new()
    for i in range(7):
        ang = i * math.tau / 7
        m = (
            Matrix.Rotation(ang, 4, "Z")
            @ Matrix.Translation((radius * 0.54, 0.0, 0.0))
            @ Matrix.Rotation(math.radians(26), 4, "X")
            @ Matrix.Diagonal((radius * 0.70, radius * 0.28, max(0.0012, radius * 0.03), 1.0))
        )
        bmesh.ops.create_cube(bm_b, size=1.0, matrix=m)
    bmesh.ops.create_cone(
        bm_b, cap_ends=True, cap_tris=False, segments=10,
        radius1=radius * 0.25, radius2=radius * 0.22, depth=max(0.004, radius * 0.14),
    )
    bmesh.ops.rotate(bm_b, verts=bm_b.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    _finish(f"GEO_{name}_ROTOR", bm_b, mat_blade, rot, uv_scale=8.0)

    # Concentric dual-ring + crosshair wire guard (super crisp, ~100 tris)
    bm_g = bmesh.new()
    for rfrac in (0.56, 0.95):
        r = radius * rfrac
        segs = 10
        thick = max(0.0009, radius * 0.028)
        for k in range(segs):
            a0 = k * math.tau / segs
            a1 = (k + 1) * math.tau / segs
            am = (a0 + a1) * 0.5
            seg_len = 2.0 * r * math.sin(math.pi / segs)
            sm = (
                Matrix.Translation((math.cos(am) * r, math.sin(am) * r, 0.0038))
                @ Matrix.Rotation(am + math.pi * 0.5, 4, "Z")
                @ Matrix.Diagonal((seg_len, thick, thick, 1.0))
            )
            bmesh.ops.create_cube(bm_g, size=1.0, matrix=sm)
    for ang in (0.0, math.pi * 0.5):
        cm = (
            Matrix.Translation((0.0, 0.0, 0.0042))
            @ Matrix.Rotation(ang, 4, "Z")
            @ Matrix.Diagonal((radius * 1.96, max(0.0011, radius * 0.032), max(0.0011, radius * 0.03), 1.0))
        )
        bmesh.ops.create_cube(bm_g, size=1.0, matrix=cm)
    bmesh.ops.rotate(bm_g, verts=bm_g.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    g_obj = _finish(f"GEO_{name}_GUARD", bm_g, mat_guard, parent, uv_scale=8.0)
    if g_obj:
        g_obj.location = C.bl_pos(gx, gy, gz_rear - 0.002)
    return rot


def _add_batt_anchors(root: bpy.types.Object, gz_front: float, height_u: int, xs: tuple[float, ...], cy: float = 0.0) -> None:
    slot_h = 0.034 if height_u == 1 else (0.068 if height_u == 2 else 0.092)
    slot_d = 0.340 if height_u == 1 else 0.360
    for idx, gx in enumerate(xs, start=1):
        sid = f"BATT_MOD_{idx:02d}"
        C.add_anchor(
            f"{sid}_ANCHOR",
            gx, cy, gz_front - 0.012,
            root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": sid,
                "slot_number": idx,
                "slot_kind": "battery_cell",
                "orientation": "horizontal",
                "connection_face": "front",
                "slot_dims_m": [0.165, slot_h, slot_d],
                "accepted_fru_types": ["ups_batt_drawer"],
                "default_fru_key": "fru_ups_batt_drawer",
            },
            facing="+Z",
        )


def _add_snmp_anchor(root: bpy.types.Object, gx: float, gy: float, gz_rear: float) -> None:
    C.add_anchor(
        "SNMP_CARD_ANCHOR",
        gx, gy, gz_rear,
        root,
        extras={
            "component_type": "slot_anchor",
            "slot_id": "SNMP_CARD",
            "slot_number": 1,
            "slot_kind": "ups_ctrl",
            "orientation": "horizontal",
            "connection_face": "rear",
            "slot_dims_m": [0.115, 0.032, 0.135],
            "accepted_fru_types": ["ups_snmp_card"],
            "default_fru_key": "fru_ups_snmp_card",
        },
        facing="-Z",
    )


def _add_power_inlet_anchor(
    root: bpy.types.Object,
    gx: float, gy: float, gz_rear: float,
    inlet_type: str = "c20",
    psu_id: str = "PSU_1",
) -> None:
    C.add_anchor(
        "POWER_INLET_1_ANCHOR",
        gx, gy, gz_rear - 0.002,
        root,
        extras={
            "component_type": "power_inlet_anchor",
            "psu_id": psu_id,
            "inlet_type": inlet_type,
            "feed_preference": "A",
            "connection_face": "rear",
        },
        facing="-Z",
    )


def _add_status_leds(
    root: bpy.types.Object,
    mat_led: bpy.types.Material,
    specs: list[tuple[str, str, str, float, float, float, float, float]],
) -> None:
    """Each tuple: (node_name, channel, module_id, gx, gy, gz, w, h)."""
    for name, ch, mod_id, gx, gy, gz, w, h in specs:
        C.add_led(
            name, gx, gy, gz, w, h, 0.0032, mat_led, root,
            {
                "component_type": "status_led",
                "led_channel": ch,
                "module_id": mod_id,
                "connection_face": "front",
            },
        )


def _add_rear_comm_ports(bm_body: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh, gx: float, gy: float, gz_rear: float) -> None:
    """Compact USB + RS232/EPO rear comm cluster (pure visual hardware detail)."""
    # USB-B & RJ45/RS485
    _box(bm_body, 0.011, 0.011, 0.003, gx - 0.012, gy, gz_rear - 0.0015)
    _box(bm_cav, 0.008, 0.008, 0.0035, gx - 0.012, gy, gz_rear - 0.0018)
    _box(bm_body, 0.014, 0.012, 0.003, gx + 0.006, gy, gz_rear - 0.0015)
    _box(bm_cav, 0.011, 0.009, 0.0035, gx + 0.006, gy, gz_rear - 0.0018)
    # EPO terminal block
    _box(bm_body, 0.018, 0.009, 0.004, gx + 0.026, gy, gz_rear - 0.0020)
    _box(bm_cav, 0.014, 0.005, 0.0045, gx + 0.026, gy, gz_rear - 0.0023)


# ---------------------------------------------------------------------------
# Shared finalize / export / thumbnail pipeline
# ---------------------------------------------------------------------------

def _export_host(
    asset_key: str,
    blend_rel: str,
    root: bpy.types.Object,
    height_u: int,
    vendor: str,
    family: str,
    category: str,
    dim_status: str,
    airflow: str,
    focus_zones: dict[str, Any],
    silkscreen: list[float],
    lod1_body_rgb: tuple[int, int, int],
    lod1_accent_rgb: tuple[int, int, int],
    has_hmi: bool = True,
    skip_thumbs: bool = False,
) -> dict[str, Any]:
    nominal_h = round(height_u * C.U_M - 0.0009, 5)

    C.batch_apply_all_modifiers_and_transforms(root)
    bpy.context.view_layer.update()
    mn, mx, exact_dims = C.compute_gltf_bbox(root)

    # Strictly center X/Y/Z at (0,0,0) for mountReference="center_full_depth" (+-2 mm rule)
    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5
    if abs(cx) > 0.0001 or abs(cy) > 0.0001 or abs(cz) > 0.0001:
        # glTF shift (-cx, -cy, -cz) -> Blender shift (-cx, +cz, -cy)
        shift_bl = Vector((-cx, cz, -cy))
        for child in root.children:
            child.location += shift_bl
        bpy.context.view_layer.update()
        mn, mx, exact_dims = C.compute_gltf_bbox(root)
        # Keep focusZones & silkscreen aligned with shift
        for z in focus_zones.values():
            z["center"] = [
                round(z["center"][0] - cx, 4),
                round(z["center"][1] - cy, 4),
                round(z["center"][2] - cz, 4),
            ]
        silkscreen = [
            round(silkscreen[0] - cx, 4),
            round(silkscreen[1] - cy, 4),
            round(silkscreen[2] - cz, 4),
            silkscreen[3],
            silkscreen[4],
        ]

    # Verify nominal U height & 19" ear width strictly
    assert abs(exact_dims[1] - nominal_h) <= 0.0009, f"{asset_key}: height {exact_dims[1]} != {nominal_h}"
    assert exact_dims[0] <= 0.4835, f"{asset_key}: width {exact_dims[0]} > 0.4826"

    scene_extras: dict[str, Any] = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": vendor,
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": exact_dims,
        "mountReference": "center_full_depth",
        "railFaceZ": C.RAIL_FACE_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": dim_status,
        "focusZones": focus_zones,
        "rackvisionSilkscreen": silkscreen,
    }
    C.set_scene_extras(scene_extras)
    C.save_blend(blend_rel)

    # Export compact LOD0 GLB (WebP q=72) to both build and public dirs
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
                export_image_quality=72,
                export_draco_mesh_compression_enable=False,
                use_selection=False,
            )
            first = p
        else:
            p.write_bytes(first.read_bytes())

    tris = sum(
        sum(max(1, len(poly.vertices) - 2) for poly in o.data.polygons)
        for o in bpy.data.objects if o.type == "MESH"
    )
    size_lod0 = (C.PUBLIC_GLB_DIR / f"{asset_key}.glb").stat().st_size

    dims_t = (exact_dims[0], exact_dims[1], exact_dims[2])
    thumb_bytes = 0
    if not skip_thumbs:
        C.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        w, h, d = dims_t
        span = max(w, h, d)
        ortho_w = 768
        ortho_h = max(180, int(ortho_w * min(0.65, max(0.24, (h * 1.35) / max(w, 0.01)))))

        C.setup_studio_render(ortho_w, ortho_h, samples=8, transparent=True)
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 76
        C.add_three_point_lights((0.0, 0.0, 0.0), max(0.55, span))
        pf = C.render_view(C.THUMB_DIR / f"{asset_key}_front.webp", (0.0, 0.0, d * 1.8 + 0.6), (0.0, 0.0, 0.0), ortho_scale=w * 1.06)
        pr = C.render_view(C.THUMB_DIR / f"{asset_key}_rear.webp", (0.0, 0.0, -d * 1.8 - 0.6), (0.0, 0.0, 0.0), ortho_scale=w * 1.06)

        C.setup_studio_render(512, 512, samples=10, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 74
        C.add_three_point_lights((0.0, 0.0, 0.0), max(0.55, span))
        dist = max(0.68, span * 1.48)
        pt = C.render_view(
            C.THUMB_DIR / f"{asset_key}_thumb.webp",
            (dist * 0.56, dist * 0.34, dist * 0.78),
            (0.0, 0.0, 0.0),
            lens=48.0,
        )
        thumb_bytes = pf.stat().st_size + pr.stat().st_size + pt.stat().st_size

    # LOD1 (2 solid mats: chassis + accent/LCD bar, exact bbox) & LOD2 (1 solid mat, exact bbox)
    sub_boxes = [
        ((w * 0.86, max(0.008, h * 0.16), 0.004), (0.0, h * 0.32, mx[2] - 0.002), _rgb(*lod1_accent_rgb)),
    ]
    if has_hmi:
        sub_boxes.append(((0.082, min(0.036, h * 0.54), 0.004), (0.11, 0.0, mx[2] - 0.002), _rgb(*lod1_accent_rgb)))
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD1", dims_t, (0.0, 0.0, 0.0), _rgb(*lod1_body_rgb), scene_extras, sub_boxes=sub_boxes)
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD2", dims_t, (0.0, 0.0, 0.0), _rgb(*lod1_body_rgb), scene_extras)

    size_lod1 = (C.PUBLIC_GLB_DIR / "lod1" / f"{asset_key}.glb").stat().st_size
    size_lod2 = (C.PUBLIC_GLB_DIR / "lod2" / f"{asset_key}.glb").stat().st_size
    tot = size_lod0 + size_lod1 + size_lod2 + thumb_bytes
    return {
        "key": asset_key,
        "blend": blend_rel,
        "dims": exact_dims,
        "tris": tris,
        "lod0_kb": round(size_lod0 / 1024, 1),
        "lod1_kb": round(size_lod1 / 1024, 1),
        "lod2_kb": round(size_lod2 / 1024, 1),
        "thumb_kb": round(thumb_bytes / 1024, 1),
        "total_kb": round(tot / 1024, 1),
    }


def _export_fru(
    asset_key: str,
    blend_rel: str,
    root: bpy.types.Object,
    family: str,
    category: str,
) -> dict[str, Any]:
    C.batch_apply_all_modifiers_and_transforms(root)
    bpy.context.view_layer.update()
    mn, mx, exact_dims = C.compute_gltf_bbox(root)

    # Verify anchor_origin contract
    assert mn[0] < 0.0 < mx[0] and mn[1] < 0.0 < mx[1], f"{asset_key}: origin not inside X/Y bbox"
    assert mn[2] < 0.0 and 0.0 <= mx[2] <= 0.06, f"{asset_key}: bad anchor_origin Z [{mn[2]}, {mx[2]}]"

    scene_extras: dict[str, Any] = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "module",
        "dimensionsM": exact_dims,
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": "generic_standard",
    }
    C.set_scene_extras(scene_extras)
    C.save_blend(blend_rel)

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
                export_image_quality=72,
                export_draco_mesh_compression_enable=False,
                use_selection=False,
            )
            first = p
        else:
            p.write_bytes(first.read_bytes())

    tris = sum(
        sum(max(1, len(poly.vertices) - 2) for poly in o.data.polygons)
        for o in bpy.data.objects if o.type == "MESH"
    )
    size_lod0 = (C.PUBLIC_GLB_DIR / f"{asset_key}.glb").stat().st_size
    assert size_lod0 <= 60 * 1024, f"{asset_key}: {size_lod0} B exceeds 60 KiB FRU budget"
    assert tris <= 1200, f"{asset_key}: {tris} tris exceeds 1,200 FRU tri budget"
    return {
        "key": asset_key,
        "blend": blend_rel,
        "dims": exact_dims,
        "tris": tris,
        "lod0_kb": round(size_lod0 / 1024, 1),
        "lod1_kb": 0.0,
        "lod2_kb": 0.0,
        "thumb_kb": 0.0,
        "total_kb": round(size_lod0 / 1024, 1),
    }


# ---------------------------------------------------------------------------
# 1. Independent Vendor 2U Rack UPS Builders (5 distinct industrial designs)
# ---------------------------------------------------------------------------

def build_apc_smartups_srt_2u(skip_thumbs: bool = False) -> dict[str, Any]:
    """APC Smart-UPS SRT 2U: matte black chassis, brushed silver outer cheek trims, APC green bar, tilted LCD pod."""
    _clear_scene()
    root = C.create_root()
    h = 2 * C.U_M - 0.0009  # 0.08800 m
    d_body = 0.606
    bezel_d = 0.032
    front_z = (d_body + bezel_d) * 0.5  # +0.319
    rear_z = front_z - bezel_d - d_body  # exact rear face of chassis (-0.319)
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_body = _make_tex_mat("MAT_APC_BODY", "apc_black", (44, 50, 58), roughness=0.48, metallic=0.35, seed=11)
    mat_silver = _make_tex_mat("MAT_APC_SILVER", "apc_silver", (166, 176, 188), roughness=0.34, metallic=0.68, seed=12, brushed=True)
    mat_green = _make_solid_mat("MAT_APC_GREEN", (42, 168, 72), metallic=0.18, roughness=0.34)
    mat_cav = _make_solid_mat("MAT_APC_CAVITY", (32, 38, 46), metallic=0.10, roughness=0.72)
    mat_scr = _make_solid_mat("MAT_APC_LCD", (36, 74, 88), metallic=0.10, roughness=0.25, emissive_rgb255=(46, 162, 178), emissive_strength=0.65)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_body = bmesh.new()
    bm_silv = bmesh.new()
    bm_grn = bmesh.new()
    bm_cav = bmesh.new()

    # Main 2U chassis box (strictly exact height h)
    _box(bm_body, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    # Recessed black front bezel base
    _box(bm_body, BODY_W - 0.002, h - 0.001, bezel_d - 0.006, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.003)
    # Iconic brushed silver left & right outer vertical bezel cheeks + thin top/bottom silver rails
    for sx in (-1.0, 1.0):
        _box(bm_silv, 0.028, h - 0.002, 0.012, sx * (BODY_W * 0.5 - 0.015), 0.0, front_z - 0.006)
    _box(bm_silv, BODY_W - 0.060, 0.0055, 0.008, 0.0, h * 0.5 - 0.004, front_z - 0.004)
    _box(bm_silv, BODY_W - 0.060, 0.0055, 0.008, 0.0, -h * 0.5 + 0.004, front_z - 0.004)
    # 19" mounting ears (silver finish) + compact grab handles
    _add_rack_ears(bm_silv, bm_cav, h, front_z - bezel_d + 0.004, 2, with_handles=True, handle_style="angled_tab", handle_depth=0.018)

    # Left battery door: twin-zone horizontal louver intake + silver quick-release latch
    _add_louver_grille(bm_body, bm_cav, -0.095, 0.0, front_z - 0.004, 0.190, h - 0.022, rows=6)
    _box(bm_silv, 0.008, 0.036, 0.008, 0.010, 0.0, front_z - 0.001)  # battery door release clip
    # Iconic APC green vertical accent stripe separating battery bay from LCD pod
    _box(bm_grn, 0.007, h - 0.016, 0.009, 0.026, 0.0, front_z - 0.002)
    _box(bm_grn, 0.044, 0.0045, 0.004, -0.172, h * 0.5 - 0.012, front_z - 0.001)

    # Stepped, tilted (12 deg upward viewing angle: top tilts back -> Blender rot_x = -12 deg) APC SRT LCD pod
    pod_x = 0.105
    tilt_deg = 12.0
    tilt_rad = math.radians(tilt_deg)
    # Match _add_tilted_quad (-tilt_deg around Blender +X so top edge recedes into -Z and face angles slightly up)
    _rot_box(bm_body, 0.128, 0.064, 0.014, pod_x, -0.001, front_z - 0.004, rx_deg=-tilt_deg)
    _rot_box(bm_silv, 0.072, 0.044, 0.004, pod_x - 0.014, 0.001, front_z + 0.0025, rx_deg=-tilt_deg)
    # Place HMI_SCREEN_MAIN flush & proud along exact tilted normal (normal = (0, sin(t), cos(t)))
    _add_tilted_quad(
        "HMI_SCREEN_MAIN", 0.064, 0.036,
        pod_x - 0.014,
        0.001 + 0.0032 * math.sin(tilt_rad),
        front_z + 0.0025 + 0.0032 * math.cos(tilt_rad),
        tilt_deg, mat_scr, root,
    )
    # 4 tactile nav buttons + green center OK button aligned & tilted cleanly proud of the tilted pod front face
    pod_face_z = front_z + 0.0032
    for dx, dy in [(0.036, 0.013), (0.036, -0.013), (0.025, 0.0), (0.047, 0.0)]:
        # On a plane tilted by -tilt_deg around Blender +X, surface Z shifts by -dy * tan(tilt_rad)
        bz = pod_face_z - dy * math.tan(tilt_rad) + 0.0018
        _rot_box(bm_silv, 0.0068, 0.0068, 0.0042, pod_x + dx, dy, bz, rx_deg=-tilt_deg)
    _rot_box(bm_grn, 0.0085, 0.0085, 0.0048, pod_x + 0.036, 0.0, pod_face_z + 0.0024, rx_deg=-tilt_deg)

    C.add_quad_label("BADGE_PLATE_BRAND", 0.056, 0.012, -0.160, h * 0.5 - 0.013, front_z + 0.0012, mat_green, root, facing="+Z")

    # Rear panel: C20 inlet, breaker, 6x C13 + 2x C19, SNMP SmartSlot, Anderson EBM, dual 60mm fans
    _add_inlet_rear(bm_silv, bm_cav, -0.186, -0.012, rear_z, "c20")
    _add_breaker_rear(bm_body, bm_cav, bm_grn, -0.186, 0.020, rear_z, h=0.020)
    _add_anderson_dc_rear(bm_body, bm_cav, bm_grn, -0.142, -0.018, rear_z, scale=0.85)
    # 6x C13 (2 rows x 3 cols) + 2x C19
    for col in range(3):
        for row in (-1, 1):
            _add_c13_rear(bm_body, bm_cav, -0.095 + col * 0.032, row * 0.016, rear_z)
    for row in (-1, 1):
        _add_c19_rear(bm_body, bm_cav, 0.005, row * 0.018, rear_z)
    # SmartSlot SNMP card bay + comm ports
    _add_snmp_bay_rear(bm_silv, bm_cav, 0.096, 0.018, rear_z)
    _add_rear_comm_ports(bm_silv, bm_cav, 0.088, -0.020, rear_z)
    # Dual rear fans
    _add_compact_fan_rear("ROT_FAN_01", 0.182, 0.0, rear_z, 0.028, mat_body, mat_silver, mat_cav, root)

    # Anchors & status LEDs
    _add_batt_anchors(root, front_z, 2, (-0.115, 0.045))
    _add_snmp_anchor(root, 0.096, 0.018, rear_z)
    _add_power_inlet_anchor(root, -0.186, -0.012, rear_z, inlet_type="c20")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.026, 0.020, front_z + 0.003, 0.006, 0.006),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.026, 0.004, front_z + 0.003, 0.006, 0.006),
        ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.026, -0.012, front_z + 0.003, 0.006, 0.006),
    ])

    _finish("GEO_APC_CHASSIS", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish("GEO_APC_SILVER_TRIM", bm_silv, mat_silver, root, bevel=0.0008, bevel_segs=1)
    _finish("GEO_APC_GREEN_ACCENT", bm_grn, mat_green, root, bevel=0.0005, bevel_segs=1)
    _finish("GEO_APC_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        "apc_smartups_srt_2u",
        "power_rack/ups_rack/apc_smartups_srt_2u.blend",
        root, 2, "apc", "Smart-UPS SRT 2U", "power_rack",
        "pending_verification", "front_to_back",
        focus_zones={
            "leds": {"center": [0.09, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.05, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [0.096, 0.018, rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [-0.186, 0.0, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[-0.160, h * 0.5 - 0.013, front_z + 0.002, 0.060, 0.012],
        lod1_body_rgb=(44, 50, 58), lod1_accent_rgb=(42, 168, 72),
        skip_thumbs=skip_thumbs,
    )


def build_vertiv_gxt5_2u(skip_thumbs: bool = False) -> dict[str, Any]:
    """Vertiv Liebert GXT5 2U: graphite chassis, angular Vertiv orange diagonal trim, flush color LCD."""
    _clear_scene()
    root = C.create_root()
    h = 2 * C.U_M - 0.0009
    d_body = 0.616
    bezel_d = 0.032
    front_z = (d_body + bezel_d) * 0.5
    rear_z = front_z - bezel_d - d_body
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_body = _make_tex_mat("MAT_VERTIV_GRAPHITE", "vertiv_graphite", (48, 54, 64), roughness=0.45, metallic=0.40, seed=21)
    mat_face = _make_tex_mat("MAT_VERTIV_GUNMETAL", "vertiv_face", (68, 76, 88), roughness=0.38, metallic=0.52, seed=22, brushed=True)
    mat_orange = _make_solid_mat("MAT_VERTIV_ORANGE", (224, 92, 24), metallic=0.16, roughness=0.34)
    mat_cav = _make_solid_mat("MAT_VERTIV_CAVITY", (33, 39, 47), metallic=0.10, roughness=0.74)
    mat_scr = _make_solid_mat("MAT_VERTIV_LCD", (34, 52, 78), metallic=0.10, roughness=0.25, emissive_rgb255=(72, 136, 224), emissive_strength=0.68)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_body = bmesh.new()
    bm_face = bmesh.new()
    bm_org = bmesh.new()
    bm_cav = bmesh.new()

    _box(bm_body, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    # Angular sculpted front bezel with stepped right LCD housing
    _box(bm_face, BODY_W - 0.004, h - 0.002, bezel_d - 0.008, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.002)
    # Chunky graphite ears & rugged black U-handles
    _add_rack_ears(bm_body, bm_cav, h, front_z - bezel_d + 0.004, 2, with_handles=True, handle_style="u_bar", handle_depth=0.022)

    # Left twin-column vertical slotted intake grilles (distinct from APC horizontal louvers!)
    _add_vert_vent_slots(bm_body, bm_cav, -0.145, 0.0, front_z - 0.003, 0.115, h - 0.020, cols=10)
    _add_vert_vent_slots(bm_body, bm_cav, -0.020, 0.0, front_z - 0.003, 0.105, h - 0.020, cols=9)

    # Signature Vertiv orange angular slash / L-trim framing right control deck
    _rot_box(bm_org, 0.008, h - 0.012, 0.008, 0.046, 0.0, front_z - 0.001, rz_deg=-14.0)
    _box(bm_org, 0.155, 0.005, 0.006, 0.132, h * 0.5 - 0.007, front_z - 0.001)

    # Right recessed color LCD console + 4 circular directional keys
    lcd_x = 0.130
    _box(bm_cav, 0.088, 0.044, 0.006, lcd_x - 0.010, 0.006, front_z - 0.002)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.078, 0.036, lcd_x - 0.010, 0.006, front_z + 0.0018, mat_scr, root, facing="+Z")
    for i in range(4):
        _cyl(bm_body, 0.0042, 0.004, lcd_x - 0.034 + i * 0.016, -0.024, front_z + 0.001, axis="Z", segs=10)
    # Prominent right-side recessed Power button with orange ring
    _cyl(bm_org, 0.0075, 0.004, 0.194, -0.002, front_z + 0.001, axis="Z", segs=10)
    _cyl(bm_body, 0.0048, 0.005, 0.194, -0.002, front_z + 0.002, axis="Z", segs=10)

    C.add_quad_label("BADGE_PLATE_BRAND", 0.062, 0.010, 0.132, h * 0.5 - 0.015, front_z + 0.0015, mat_orange, root, facing="+Z")

    # Rear: C20 inlet + breaker + Anderson EBM + 8x C13 (2x4) + 2x C19 + RDU101 Intellislot + 60mm fan (clean gap!)
    _add_inlet_rear(bm_face, bm_cav, -0.188, 0.014, rear_z, "c20")
    _add_breaker_rear(bm_body, bm_cav, bm_org, -0.188, -0.018, rear_z, h=0.020)
    _add_anderson_dc_rear(bm_face, bm_cav, bm_org, -0.147, 0.0, rear_z, scale=0.88)
    for col in range(4):
        for row in (-1, 1):
            _add_c13_rear(bm_body, bm_cav, -0.104 + col * 0.029, row * 0.016, rear_z)
    for row in (-1, 1):
        _add_c19_rear(bm_body, bm_cav, 0.014, row * 0.018, rear_z)
    _add_snmp_bay_rear(bm_face, bm_cav, 0.096, 0.018, rear_z, w=0.106, h=0.030)
    _add_rear_comm_ports(bm_face, bm_cav, 0.090, -0.020, rear_z)
    _add_compact_fan_rear("ROT_FAN_01", 0.186, 0.0, rear_z, 0.028, mat_body, mat_face, mat_cav, root)

    _add_batt_anchors(root, front_z, 2, (-0.115, 0.045))
    _add_snmp_anchor(root, 0.096, 0.018, rear_z)
    _add_power_inlet_anchor(root, -0.188, 0.014, rear_z, inlet_type="c20")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.064, 0.020, front_z + 0.002, 0.007, 0.004),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.064, 0.006, front_z + 0.002, 0.007, 0.004),
        ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.064, -0.008, front_z + 0.002, 0.007, 0.004),
    ])

    _finish("GEO_VERTIV_CHASSIS", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish("GEO_VERTIV_BEZEL", bm_face, mat_face, root, bevel=0.0010, bevel_segs=1)
    _finish("GEO_VERTIV_ORANGE_TRIM", bm_org, mat_orange, root, bevel=0.0005, bevel_segs=1)
    _finish("GEO_VERTIV_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        "vertiv_gxt5_2u",
        "power_rack/ups_rack/vertiv_gxt5_2u.blend",
        root, 2, "vertiv", "Liebert GXT5 2U", "power_rack",
        "pending_verification", "front_to_back",
        focus_zones={
            "leds": {"center": [0.12, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.04, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [0.096, 0.018, rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [-0.188, 0.014, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[0.132, h * 0.5 - 0.015, front_z + 0.002, 0.062, 0.010],
        lod1_body_rgb=(54, 62, 72), lod1_accent_rgb=(224, 92, 24),
        skip_thumbs=skip_thumbs,
    )


def build_huawei_ups2000g_2u(skip_thumbs: bool = False) -> dict[str, Any]:
    """Huawei UPS2000-G 2U: satin metallic grey chassis, Huawei red hairline trim, full horizontal blade slats."""
    _clear_scene()
    root = C.create_root()
    h = 2 * C.U_M - 0.0009
    d_body = 0.626
    bezel_d = 0.032
    front_z = (d_body + bezel_d) * 0.5
    rear_z = front_z - bezel_d - d_body
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_grey = _make_tex_mat("MAT_HUAWEI_GREY", "huawei_met_grey", (122, 132, 144), roughness=0.36, metallic=0.62, seed=31, brushed=True)
    mat_dark = _make_tex_mat("MAT_HUAWEI_DARK", "huawei_bezel_dark", (42, 48, 56), roughness=0.46, metallic=0.32, seed=32)
    mat_red = _make_solid_mat("MAT_HUAWEI_RED", (198, 30, 38), metallic=0.18, roughness=0.34)
    mat_cav = _make_solid_mat("MAT_HUAWEI_CAVITY", (33, 39, 47), metallic=0.10, roughness=0.72)
    mat_scr = _make_solid_mat("MAT_HUAWEI_OLED", (32, 68, 96), metallic=0.10, roughness=0.25, emissive_rgb255=(78, 178, 228), emissive_strength=0.66)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_grey = bmesh.new()
    bm_dark = bmesh.new()
    bm_red = bmesh.new()
    bm_cav = bmesh.new()

    _box(bm_grey, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    # Sleek metallic-grey upper header band + dark recessed lower air-intake bezel
    _box(bm_dark, BODY_W - 0.004, h - 0.002, bezel_d - 0.008, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.002)
    _box(bm_grey, BODY_W - 0.004, 0.017, 0.010, 0.0, h * 0.5 - 0.0095, front_z - 0.004)
    # Signature Huawei red precision pinstripe beneath upper silver header
    _box(bm_red, BODY_W - 0.012, 0.0038, 0.008, 0.0, h * 0.5 - 0.0195, front_z - 0.002)
    # Satin aluminum side rack ears & sleek angled pull loops
    _add_rack_ears(bm_grey, bm_cav, h, front_z - bezel_d + 0.004, 2, with_handles=True, handle_style="angled_tab", handle_depth=0.018)

    # Full-length crisp horizontal intake blades across left & far-right flanking dark glass control module
    _add_louver_grille(bm_grey, bm_cav, -0.098, -0.010, front_z - 0.003, 0.215, h - 0.030, rows=5)
    _add_louver_grille(bm_grey, bm_cav, 0.175, -0.010, front_z - 0.003, 0.072, h - 0.030, rows=5)

    # Center-right dark-glass Huawei HMI module (flush minimalist rectangular LCD + 4 slim pill buttons)
    hmi_x = 0.074
    _box(bm_dark, 0.112, h - 0.026, 0.010, hmi_x, -0.010, front_z - 0.002)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.068, 0.032, hmi_x - 0.014, -0.002, front_z + 0.0036, mat_scr, root, facing="+Z")
    # 4 horizontal slim pill keys below LCD
    for i in range(4):
        _box(bm_grey, 0.013, 0.0045, 0.004, hmi_x - 0.036 + i * 0.016, -0.028, front_z + 0.003)
    # Red Huawei brand accent badge on top-left silver header
    C.add_quad_label("BADGE_PLATE_BRAND", 0.060, 0.010, -0.174, h * 0.5 - 0.0095, front_z + 0.0018, mat_red, root, facing="+Z")

    # Rear: C20 inlet, manual breaker, DC battery port, 6x C13 + 1x C19, SNMP slot, dual 60mm fans
    _add_inlet_rear(bm_grey, bm_cav, -0.186, -0.012, rear_z, "c20")
    _add_breaker_rear(bm_dark, bm_cav, bm_red, -0.186, 0.020, rear_z, h=0.020)
    _add_anderson_dc_rear(bm_dark, bm_cav, bm_red, -0.140, -0.012, rear_z, scale=0.85)
    for col in range(3):
        for row in (-1, 1):
            _add_c13_rear(bm_dark, bm_cav, -0.092 + col * 0.031, row * 0.016, rear_z)
    _add_c19_rear(bm_dark, bm_cav, 0.005, 0.0, rear_z)
    _add_snmp_bay_rear(bm_grey, bm_cav, 0.092, 0.018, rear_z)
    _add_rear_comm_ports(bm_grey, bm_cav, 0.086, -0.020, rear_z)
    _add_compact_fan_rear("ROT_FAN_01", 0.184, 0.0, rear_z, 0.028, mat_dark, mat_grey, mat_cav, root)

    _add_batt_anchors(root, front_z, 2, (-0.115, 0.045))
    _add_snmp_anchor(root, 0.092, 0.018, rear_z)
    _add_power_inlet_anchor(root, -0.186, -0.012, rear_z, inlet_type="c20")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "MAIN", hmi_x + 0.038, 0.010, front_z + 0.004, 0.009, 0.004),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", hmi_x + 0.038, -0.004, front_z + 0.004, 0.009, 0.004),
        ("STATUS_LED_ALARM_01", "alarm", "MAIN", hmi_x + 0.038, -0.018, front_z + 0.004, 0.009, 0.004),
    ])

    _finish("GEO_HUAWEI_CHASSIS", bm_grey, mat_grey, root, bevel=0.0012, bevel_segs=1)
    _finish("GEO_HUAWEI_BEZEL", bm_dark, mat_dark, root, bevel=0.0008, bevel_segs=1)
    _finish("GEO_HUAWEI_RED_TRIM", bm_red, mat_red, root, bevel=0.0004, bevel_segs=1)
    _finish("GEO_HUAWEI_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        "huawei_ups2000g_2u",
        "power_rack/ups_rack/huawei_ups2000g_2u.blend",
        root, 2, "huawei", "UPS2000-G 2U", "power_rack",
        "pending_verification", "front_to_back",
        focus_zones={
            "leds": {"center": [hmi_x, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.04, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [0.092, 0.018, rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [-0.186, -0.012, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[-0.174, h * 0.5 - 0.0095, front_z + 0.002, 0.060, 0.010],
        lod1_body_rgb=(122, 132, 144), lod1_accent_rgb=(198, 30, 38),
        skip_thumbs=skip_thumbs,
    )


def build_eaton_9px_2u(skip_thumbs: bool = False) -> dict[str, Any]:
    """Eaton 9PX 2U: charcoal deep-ribbed left battery fascia + brushed silver right fascia + Eaton blue bar + square rotatable LCD."""
    _clear_scene()
    root = C.create_root()
    h = 2 * C.U_M - 0.0009
    d_body = 0.606
    bezel_d = 0.032
    front_z = (d_body + bezel_d) * 0.5
    rear_z = front_z - bezel_d - d_body
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_char = _make_tex_mat("MAT_EATON_CHARCOAL", "eaton_charcoal", (44, 51, 60), roughness=0.48, metallic=0.35, seed=41)
    mat_silv = _make_tex_mat("MAT_EATON_SILVER", "eaton_silver", (178, 188, 198), roughness=0.32, metallic=0.72, seed=42, brushed=True)
    mat_blue = _make_solid_mat("MAT_EATON_BLUE", (24, 108, 198), metallic=0.18, roughness=0.32)
    mat_cav = _make_solid_mat("MAT_EATON_CAVITY", (33, 39, 47), metallic=0.10, roughness=0.72)
    mat_scr = _make_solid_mat("MAT_EATON_LCD", (30, 62, 108), metallic=0.10, roughness=0.25, emissive_rgb255=(58, 146, 232), emissive_strength=0.70)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_char = bmesh.new()
    bm_silv = bmesh.new()
    bm_blue = bmesh.new()
    bm_cav = bmesh.new()

    _box(bm_char, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    # Iconic 9PX two-tone split bezel: Left 60% charcoal ribbed cover + Right 40% brushed silver control fascia
    _box(bm_char, 0.262, h - 0.002, bezel_d - 0.006, -0.088, 0.0, front_z - bezel_d * 0.5 - 0.002)
    _box(bm_silv, 0.174, h - 0.002, bezel_d - 0.004, 0.132, 0.0, front_z - bezel_d * 0.5 - 0.001)
    # Heavy ribbed horizontal louvres on left charcoal door
    _add_louver_grille(bm_char, bm_cav, -0.090, 0.0, front_z - 0.002, 0.232, h - 0.018, rows=5, slat_protrude=0.0055)
    # Vertical stepped groove dividing charcoal & silver sections
    _box(bm_cav, 0.004, h - 0.004, 0.014, 0.044, 0.0, front_z - 0.006)
    # Brushed silver 19" ears
    _add_rack_ears(bm_silv, bm_cav, h, front_z - bezel_d + 0.004, 2, with_handles=True, handle_style="u_bar", handle_depth=0.020)

    # Eaton 9PX hallmark square rotatable LCD ring bezel on silver right fascia
    lcd_x = 0.115
    _box(bm_char, 0.064, 0.056, 0.008, lcd_x, 0.006, front_z + 0.001)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.052, 0.044, lcd_x, 0.006, front_z + 0.0056, mat_scr, root, facing="+Z")
    # 5-button Eaton arc cluster to right of LCD
    for dx, dy in [(0.052, 0.018), (0.052, 0.0), (0.052, -0.018), (0.072, 0.009), (0.072, -0.009)]:
        _cyl(bm_char, 0.0045, 0.004, lcd_x + dx, dy, front_z + 0.001, axis="Z", segs=10)
    # Iconic Eaton blue wide horizontal status bar along bottom edge of right silver fascia
    _box(bm_blue, 0.148, 0.0075, 0.006, 0.132, -h * 0.5 + 0.010, front_z + 0.001)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.052, 0.011, 0.178, h * 0.5 - 0.012, front_z + 0.0020, mat_blue, root, facing="+Z")

    # Rear: C20 inlet, breaker, Anderson EBM port, 8x C13 (2 load segments) + 2x C19, MiniSlot SNMP, 75mm fan
    _add_inlet_rear(bm_silv, bm_cav, -0.186, -0.012, rear_z, "c20")
    _add_breaker_rear(bm_char, bm_cav, bm_blue, -0.186, 0.020, rear_z, h=0.020)
    _add_anderson_dc_rear(bm_silv, bm_cav, bm_blue, -0.142, 0.0, rear_z, scale=0.88)
    for col in range(4):
        for row in (-1, 1):
            _add_c13_rear(bm_char, bm_cav, -0.095 + col * 0.030, row * 0.016, rear_z)
    for row in (-1, 1):
        _add_c19_rear(bm_char, bm_cav, 0.026, row * 0.018, rear_z)
    _add_snmp_bay_rear(bm_silv, bm_cav, 0.112, 0.018, rear_z)
    _add_rear_comm_ports(bm_silv, bm_cav, 0.104, -0.020, rear_z)
    _add_compact_fan_rear("ROT_FAN_01", 0.184, 0.0, rear_z, 0.031, mat_char, mat_silv, mat_cav, root)

    _add_batt_anchors(root, front_z, 2, (-0.120, 0.020))
    _add_snmp_anchor(root, 0.112, 0.018, rear_z)
    _add_power_inlet_anchor(root, -0.186, -0.012, rear_z, inlet_type="c20")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.068, -0.028, front_z + 0.004, 0.012, 0.004),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.088, -0.028, front_z + 0.004, 0.012, 0.004),
        ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.108, -0.028, front_z + 0.004, 0.012, 0.004),
    ])

    _finish("GEO_EATON_CHASSIS", bm_char, mat_char, root, bevel=0.0012, bevel_segs=1)
    _finish("GEO_EATON_SILVER", bm_silv, mat_silv, root, bevel=0.0009, bevel_segs=1)
    _finish("GEO_EATON_BLUE_TRIM", bm_blue, mat_blue, root, bevel=0.0005, bevel_segs=1)
    _finish("GEO_EATON_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        "eaton_9px_2u",
        "power_rack/ups_rack/eaton_9px_2u.blend",
        root, 2, "eaton", "Eaton 9PX 2U", "power_rack",
        "pending_verification", "front_to_back",
        focus_zones={
            "leds": {"center": [0.13, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.04, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [0.096, 0.018, rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [-0.186, -0.012, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[0.178, h * 0.5 - 0.012, front_z + 0.002, 0.052, 0.011],
        lod1_body_rgb=(98, 108, 120), lod1_accent_rgb=(24, 108, 198),
        skip_thumbs=skip_thumbs,
    )


def build_kebos_rack_ups_2u(skip_thumbs: bool = False) -> dict[str, Any]:
    """KEBOS Industrial Rack UPS 2U: heavy dark-grey steel, KEBOS cobalt-blue + orange dual trim, centered console."""
    _clear_scene()
    root = C.create_root()
    h = 2 * C.U_M - 0.0009
    d_body = 0.626
    bezel_d = 0.032
    front_z = (d_body + bezel_d) * 0.5
    rear_z = front_z - bezel_d - d_body
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    # Strictly 5 static materials: textured dark-grey steel, textured dark charcoal/cavity, KEBOS blue, KEBOS orange, LCD
    mat_steel = _make_tex_mat("MAT_KEBOS_STEEL", "kebos_dark_grey", (60, 68, 78), roughness=0.44, metallic=0.45, seed=51)
    mat_dark = _make_tex_mat("MAT_KEBOS_DARK", "kebos_charcoal", (36, 42, 50), roughness=0.62, metallic=0.18, seed=52)
    mat_blue = _make_solid_mat("MAT_KEBOS_BLUE", (26, 94, 174), metallic=0.22, roughness=0.34)
    mat_org = _make_solid_mat("MAT_KEBOS_ORANGE", (222, 108, 26), metallic=0.18, roughness=0.36)
    mat_scr = _make_solid_mat("MAT_KEBOS_LCD", (30, 72, 102), metallic=0.10, roughness=0.25, emissive_rgb255=(54, 168, 224), emissive_strength=0.68)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_steel = bmesh.new()
    bm_dark = bmesh.new()
    bm_blue = bmesh.new()
    bm_org = bmesh.new()

    _box(bm_steel, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    _box(bm_steel, BODY_W - 0.002, h - 0.002, bezel_d - 0.006, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.002)
    # Heavy-duty steel rack ears + robust U-bar grab handles
    _add_rack_ears(bm_steel, bm_dark, h, front_z - bezel_d + 0.004, 2, with_handles=True, handle_style="u_bar", handle_depth=0.024)

    # Symmetrical dual side cooling intake grilles flanking a CENTERED industrial console (unique silhouette!)
    _add_louver_grille(bm_steel, bm_dark, -0.145, 0.0, front_z - 0.002, 0.118, h - 0.022, rows=6)
    _add_louver_grille(bm_steel, bm_dark, 0.145, 0.0, front_z - 0.002, 0.118, h - 0.022, rows=6)

    # Centered raised industrial LCD console framed by KEBOS cobalt-blue top bar & orange bottom accent stripe
    _box(bm_dark, 0.142, h - 0.012, 0.012, 0.0, 0.0, front_z - 0.001)
    _box(bm_blue, 0.146, 0.007, 0.014, 0.0, h * 0.5 - 0.008, front_z)
    _box(bm_org, 0.146, 0.0055, 0.014, 0.0, -h * 0.5 + 0.007, front_z)
    # Side orange corner markers on both vent frames
    for sx in (-1.0, 1.0):
        _box(bm_org, 0.005, 0.026, 0.006, sx * 0.210, 0.0, front_z - 0.001)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.082, 0.038, -0.014, 0.002, front_z + 0.0058, mat_scr, root, facing="+Z")
    # Tactile industrial membrane buttons right of LCD
    for dy in (0.014, 0.0, -0.014):
        _box(bm_steel, 0.014, 0.008, 0.005, 0.044, dy, front_z + 0.005)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.056, 0.010, -0.145, h * 0.5 - 0.008, front_z + 0.0018, mat_blue, root, facing="+Z")

    # Rear: C20 inlet, breaker, Anderson DC port, 6x C13 + 2x C19, SNMP slot, dual 60mm fans
    _add_inlet_rear(bm_steel, bm_dark, -0.186, -0.012, rear_z, "c20")
    _add_breaker_rear(bm_steel, bm_dark, bm_org, -0.186, 0.020, rear_z, h=0.020)
    _add_anderson_dc_rear(bm_steel, bm_dark, bm_org, -0.142, -0.012, rear_z, scale=0.88)
    for col in range(3):
        for row in (-1, 1):
            _add_c13_rear(bm_steel, bm_dark, -0.095 + col * 0.031, row * 0.016, rear_z)
    for row in (-1, 1):
        _add_c19_rear(bm_steel, bm_dark, 0.004, row * 0.018, rear_z)
    _add_snmp_bay_rear(bm_steel, bm_dark, 0.092, 0.018, rear_z)
    _add_rear_comm_ports(bm_steel, bm_dark, 0.086, -0.020, rear_z)
    _add_compact_fan_rear("ROT_FAN_01", 0.182, 0.0, rear_z, 0.028, mat_dark, mat_steel, mat_dark, root)

    _add_batt_anchors(root, front_z, 2, (-0.130, 0.130))
    _add_snmp_anchor(root, 0.092, 0.018, rear_z)
    _add_power_inlet_anchor(root, -0.186, -0.012, rear_z, inlet_type="c20")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.060, 0.016, front_z + 0.006, 0.006, 0.006),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.060, 0.0, front_z + 0.006, 0.006, 0.006),
        ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.060, -0.016, front_z + 0.006, 0.006, 0.006),
    ])

    _finish("GEO_KEBOS_CHASSIS", bm_steel, mat_steel, root, bevel=0.0012, bevel_segs=1)
    _finish("GEO_KEBOS_DARK_TRIM", bm_dark, mat_dark, root, bevel=0.0008, bevel_segs=1)
    _finish("GEO_KEBOS_BLUE_TRIM", bm_blue, mat_blue, root, bevel=0.0005, bevel_segs=1)
    _finish("GEO_KEBOS_ORANGE_TRIM", bm_org, mat_org, root, bevel=0.0005, bevel_segs=1)

    return _export_host(
        "kebos_rack_ups_2u",
        "power_rack/ups_rack/kebos_rack_ups_2u.blend",
        root, 2, "kebos", "KEBOS Rack UPS 2U", "power_rack",
        "pending_verification", "front_to_back",
        focus_zones={
            "leds": {"center": [0.0, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.05, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [0.092, 0.018, rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [-0.186, -0.012, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[-0.145, h * 0.5 - 0.008, front_z + 0.002, 0.056, 0.010],
        lod1_body_rgb=(60, 68, 78), lod1_accent_rgb=(26, 94, 174),
        skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# 2. Generic Rack UPS (1U / 2U / 3U) & EBM Battery Pack (2U / 3U) Builders
# ---------------------------------------------------------------------------

def build_generic_rack_ups(height_u: int, skip_thumbs: bool = False) -> dict[str, Any]:
    """Generic 1U / 2U / 3U Online Rack UPS (neutral industrial dark-slate, zero vendor branding)."""
    _clear_scene()
    root = C.create_root()
    asset_key = f"rack__{height_u}u_ups"
    h = height_u * C.U_M - 0.0009
    total_d = 0.600 if height_u == 1 else (0.640 if height_u == 2 else 0.680)
    bezel_d = 0.028 if height_u == 1 else 0.032
    d_body = total_d - bezel_d - 0.008
    front_z = total_d * 0.5
    rear_z = -total_d * 0.5 + 0.008
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_body = _make_tex_mat(f"MAT_GEN{height_u}U_BODY", f"gen_ups_{height_u}u_body", (56, 64, 74), roughness=0.46, metallic=0.42, seed=60 + height_u)
    mat_bezel = _make_tex_mat(f"MAT_GEN{height_u}U_BEZEL", f"gen_ups_{height_u}u_bezel", (78, 86, 98), roughness=0.40, metallic=0.50, seed=70 + height_u, brushed=True)
    mat_trim = _make_solid_mat(f"MAT_GEN{height_u}U_TRIM", (134, 146, 160), metallic=0.55, roughness=0.36)
    mat_cav = _make_solid_mat(f"MAT_GEN{height_u}U_CAVITY", (33, 39, 47), metallic=0.10, roughness=0.72)
    mat_scr = _make_solid_mat(f"MAT_GEN{height_u}U_LCD", (30, 68, 92), metallic=0.10, roughness=0.25, emissive_rgb255=(54, 158, 206), emissive_strength=0.64)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_body = bmesh.new()
    bm_bez = bmesh.new()
    bm_trim = bmesh.new()
    bm_cav = bmesh.new()

    _box(bm_body, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    _box(bm_bez, BODY_W - 0.002, h - 0.002, bezel_d - 0.006, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.002)
    _add_rack_ears(bm_trim, bm_cav, h, front_z - bezel_d + 0.004, height_u, with_handles=(height_u >= 2), handle_style="u_bar", handle_depth=0.020)

    # Top/bottom brushed silver accent rails on bezel
    _box(bm_trim, BODY_W - 0.010, 0.0038, 0.005, 0.0, h * 0.5 - 0.0035, front_z - 0.002)
    _box(bm_trim, BODY_W - 0.010, 0.0038, 0.005, 0.0, -h * 0.5 + 0.0035, front_z - 0.002)

    if height_u == 1:
        # 1U ultra-slim layout: wide left slotted vent + compact wide HMI on right
        _add_louver_grille(bm_body, bm_cav, -0.072, 0.0, front_z - 0.002, 0.256, h - 0.014, rows=3)
        _box(bm_cav, 0.074, 0.026, 0.005, 0.118, 0.0, front_z - 0.001)
        C.add_quad_label("HMI_SCREEN_MAIN", 0.066, 0.020, 0.118, 0.0, front_z + 0.0020, mat_scr, root, facing="+Z")
        for i in range(3):
            _box(bm_trim, 0.007, 0.005, 0.004, 0.168 + i * 0.012, -0.005, front_z + 0.001)
        C.add_quad_label("BADGE_PLATE_BRAND", 0.044, 0.009, 0.180, 0.009, front_z + 0.0016, mat_trim, root, facing="+Z")
        # Rear 1U: C14 inlet, breaker, 4x C13 + 1x C19, slim SNMP slot, dual 34mm fans
        _add_inlet_rear(bm_trim, bm_cav, -0.186, 0.0, rear_z, "c14")
        _add_breaker_rear(bm_body, bm_cav, bm_trim, -0.152, 0.0, rear_z, h=0.018)
        for i in range(4):
            _add_c13_rear(bm_body, bm_cav, -0.112 + i * 0.032, 0.0, rear_z)
        _add_c19_rear(bm_body, bm_cav, 0.018, 0.0, rear_z)
        _add_snmp_bay_rear(bm_trim, bm_cav, 0.098, 0.0, rear_z, w=0.105, h=0.026)
        _add_compact_fan_rear("ROT_FAN_01", 0.178, 0.0, rear_z, 0.015, mat_body, bm_trim_mat := mat_trim, mat_cav, root)
        _add_compact_fan_rear("ROT_FAN_02", 0.204, 0.0, rear_z, 0.015, mat_body, bm_trim_mat, mat_cav, root)
        inlet_type = "c14"
        snmp_pos = (0.098, 0.0)
        inlet_pos = (-0.186, 0.0)
        led_specs = [
            ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.068, 0.007, front_z + 0.002, 0.006, 0.004),
            ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.068, 0.0, front_z + 0.002, 0.006, 0.004),
            ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.068, -0.007, front_z + 0.002, 0.006, 0.004),
        ]
    elif height_u == 2:
        # 2U neutral online UPS: left horizontal vent door + right framed HMI console
        _add_louver_grille(bm_body, bm_cav, -0.082, 0.0, front_z - 0.002, 0.236, h - 0.020, rows=6)
        _box(bm_trim, 0.006, h - 0.018, 0.007, 0.048, 0.0, front_z - 0.001)
        _box(bm_cav, 0.086, 0.044, 0.006, 0.118, 0.006, front_z - 0.001)
        C.add_quad_label("HMI_SCREEN_MAIN", 0.076, 0.036, 0.118, 0.006, front_z + 0.0024, mat_scr, root, facing="+Z")
        for i in range(4):
            _box(bm_trim, 0.012, 0.006, 0.004, 0.090 + i * 0.018, -0.024, front_z + 0.001)
        C.add_quad_label("BADGE_PLATE_BRAND", 0.056, 0.010, 0.184, h * 0.5 - 0.014, front_z + 0.0018, mat_trim, root, facing="+Z")
        # Rear 2U: C20 inlet, breaker, Anderson EBM, 6x C13 + 2x C19, SNMP slot, fan
        _add_inlet_rear(bm_trim, bm_cav, -0.186, -0.012, rear_z, "c20")
        _add_breaker_rear(bm_body, bm_cav, bm_trim, -0.186, 0.020, rear_z, h=0.020)
        _add_anderson_dc_rear(bm_trim, bm_cav, bm_body, -0.142, 0.0, rear_z, scale=0.88)
        for col in range(3):
            for row in (-1, 1):
                _add_c13_rear(bm_body, bm_cav, -0.092 + col * 0.031, row * 0.016, rear_z)
        for row in (-1, 1):
            _add_c19_rear(bm_body, bm_cav, 0.006, row * 0.018, rear_z)
        _add_snmp_bay_rear(bm_trim, bm_cav, 0.096, 0.018, rear_z)
        _add_rear_comm_ports(bm_trim, bm_cav, 0.090, -0.020, rear_z)
        _add_compact_fan_rear("ROT_FAN_01", 0.184, 0.0, rear_z, 0.029, mat_body, mat_trim, mat_cav, root)
        inlet_type = "c20"
        snmp_pos = (0.096, 0.018)
        inlet_pos = (-0.186, -0.012)
        led_specs = [
            ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.178, 0.010, front_z + 0.002, 0.008, 0.005),
            ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.178, -0.004, front_z + 0.002, 0.008, 0.005),
            ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.178, -0.018, front_z + 0.002, 0.008, 0.005),
        ]
    else:
        # 3U high-power online UPS (6-10 kVA): 2-tier louvered battery door + larger HMI + heavy 4xC13 + 4xC19 + dual 80mm fans
        _add_louver_grille(bm_body, bm_cav, -0.082, 0.028, front_z - 0.002, 0.236, 0.044, rows=4)
        _add_louver_grille(bm_body, bm_cav, -0.082, -0.028, front_z - 0.002, 0.236, 0.044, rows=4)
        _box(bm_trim, 0.006, h - 0.020, 0.008, 0.048, 0.0, front_z - 0.001)
        _box(bm_cav, 0.098, 0.056, 0.007, 0.124, 0.014, front_z - 0.001)
        C.add_quad_label("HMI_SCREEN_MAIN", 0.088, 0.046, 0.124, 0.014, front_z + 0.0028, mat_scr, root, facing="+Z")
        for i in range(4):
            _box(bm_trim, 0.014, 0.007, 0.005, 0.092 + i * 0.020, -0.032, front_z + 0.001)
        C.add_quad_label("BADGE_PLATE_BRAND", 0.062, 0.012, 0.124, h * 0.5 - 0.014, front_z + 0.0018, mat_trim, root, facing="+Z")
        # Rear 3U: C20 inlet + dual breakers + Anderson EBM + 4x C13 + 4x C19 + SNMP slot + dual 48mm stacked/side fans
        _add_inlet_rear(bm_trim, bm_cav, -0.184, -0.026, rear_z, "c20")
        _add_breaker_rear(bm_body, bm_cav, bm_trim, -0.184, 0.014, rear_z, h=0.026)
        _add_breaker_rear(bm_body, bm_cav, bm_trim, -0.156, 0.014, rear_z, h=0.026)
        _add_anderson_dc_rear(bm_trim, bm_cav, bm_body, -0.144, -0.030, rear_z, scale=1.0)
        for col in range(2):
            for row in (-1, 1):
                _add_c13_rear(bm_body, bm_cav, -0.092 + col * 0.032, row * 0.022, rear_z)
        for col in range(2):
            for row in (-1, 1):
                _add_c19_rear(bm_body, bm_cav, -0.020 + col * 0.038, row * 0.024, rear_z)
        _add_snmp_bay_rear(bm_trim, bm_cav, 0.106, 0.036, rear_z)
        _add_rear_comm_ports(bm_trim, bm_cav, 0.098, -0.038, rear_z)
        _add_compact_fan_rear("ROT_FAN_01", 0.178, 0.028, rear_z, 0.028, mat_body, mat_trim, mat_cav, root)
        _add_compact_fan_rear("ROT_FAN_02", 0.178, -0.028, rear_z, 0.028, mat_body, mat_trim, mat_cav, root)
        inlet_type = "c20"
        snmp_pos = (0.106, 0.036)
        inlet_pos = (-0.184, -0.026)
        led_specs = [
            ("STATUS_LED_PWR_MAIN", "power", "MAIN", 0.192, 0.020, front_z + 0.002, 0.008, 0.006),
            ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.192, 0.0, front_z + 0.002, 0.008, 0.006),
            ("STATUS_LED_ALARM_01", "alarm", "MAIN", 0.192, -0.020, front_z + 0.002, 0.008, 0.006),
        ]

    _add_batt_anchors(root, front_z, height_u, (-0.115, 0.045))
    _add_snmp_anchor(root, snmp_pos[0], snmp_pos[1], rear_z)
    _add_power_inlet_anchor(root, inlet_pos[0], inlet_pos[1], rear_z, inlet_type=inlet_type)
    _add_status_leds(root, mat_led, led_specs)

    _finish(f"GEO_GEN{height_u}U_CHASSIS", bm_body, mat_body, root, bevel=0.0010, bevel_segs=1)
    _finish(f"GEO_GEN{height_u}U_BEZEL", bm_bez, mat_bezel, root, bevel=0.0009, bevel_segs=1)
    _finish(f"GEO_GEN{height_u}U_TRIM", bm_trim, mat_trim, root, bevel=0.0006, bevel_segs=1)
    _finish(f"GEO_GEN{height_u}U_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        asset_key,
        f"power_rack/ups_rack/{asset_key}.blend",
        root, height_u, "generic", f"Generic {height_u}U Online UPS", "power_rack",
        "generic_standard", "front_to_back",
        focus_zones={
            "leds": {"center": [0.12, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.04, 0.0, rear_z], "face": "rear", "distanceM": 0.30},
            "uplinks": {"center": [snmp_pos[0], snmp_pos[1], rear_z], "face": "rear", "distanceM": 0.18},
            "psu": {"center": [inlet_pos[0], inlet_pos[1], rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[0.14, h * 0.5 - 0.012, front_z + 0.002, 0.056, 0.010],
        lod1_body_rgb=(56, 64, 74), lod1_accent_rgb=(134, 146, 160),
        has_hmi=True,
        skip_thumbs=skip_thumbs,
    )


def build_generic_battery_pack(height_u: int, skip_thumbs: bool = False) -> dict[str, Any]:
    """Generic 2U / 3U Extended Battery Module (EBM): dual battery bay fascia, NO LCD, rear Anderson DC connectors."""
    _clear_scene()
    root = C.create_root()
    asset_key = f"rack__{height_u}u_ups_battery_pack"
    h = height_u * C.U_M - 0.0009
    total_d = 0.640 if height_u == 2 else 0.680
    bezel_d = 0.030
    d_body = total_d - bezel_d - 0.008
    front_z = total_d * 0.5
    rear_z = -total_d * 0.5 + 0.008
    body_cz = (rear_z + (front_z - bezel_d)) * 0.5

    mat_body = _make_tex_mat(f"MAT_EBM{height_u}U_BODY", f"ebm_{height_u}u_body", (52, 58, 68), roughness=0.48, metallic=0.42, seed=80 + height_u)
    mat_face = _make_tex_mat(f"MAT_EBM{height_u}U_FACE", f"ebm_{height_u}u_face", (70, 78, 88), roughness=0.42, metallic=0.48, seed=90 + height_u, brushed=True)
    mat_dc = _make_solid_mat(f"MAT_EBM{height_u}U_DC_ACCENT", (204, 118, 28), metallic=0.20, roughness=0.36)
    mat_cav = _make_solid_mat(f"MAT_EBM{height_u}U_CAVITY", (33, 39, 47), metallic=0.10, roughness=0.72)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_body = bmesh.new()
    bm_face = bmesh.new()
    bm_dc = bmesh.new()
    bm_cav = bmesh.new()

    _box(bm_body, BODY_W, h, d_body, 0.0, 0.0, body_cz)
    _box(bm_face, BODY_W - 0.002, h - 0.002, bezel_d - 0.006, 0.0, 0.0, front_z - bezel_d * 0.5 - 0.002)
    # Reinforced steel ears & heavy grab handles (EBMs are very heavy!)
    _add_rack_ears(bm_face, bm_cav, h, front_z - bezel_d + 0.004, height_u, with_handles=True, handle_style="u_bar", handle_depth=0.022)

    # Full-width symmetrical dual battery bay fascia with central quick-release latch & DC-pack warning stripe
    if height_u == 2:
        _add_louver_grille(bm_body, bm_cav, -0.115, 0.0, front_z - 0.002, 0.178, h - 0.022, rows=5)
        _add_louver_grille(bm_body, bm_cav, 0.115, 0.0, front_z - 0.002, 0.178, h - 0.022, rows=5)
    else:
        for gy in (0.028, -0.028):
            _add_louver_grille(bm_body, bm_cav, -0.115, gy, front_z - 0.002, 0.178, 0.042, rows=4)
            _add_louver_grille(bm_body, bm_cav, 0.115, gy, front_z - 0.002, 0.178, 0.042, rows=4)

    # Central lock/latch pillar + amber high-voltage DC battery indicator bar
    _box(bm_body, 0.036, h - 0.010, 0.009, 0.0, 0.0, front_z - 0.001)
    _box(bm_dc, 0.022, 0.0055, 0.008, 0.0, h * 0.5 - 0.012, front_z)
    _cyl(bm_cav, 0.006, 0.006, 0.0, -0.012, front_z + 0.002, axis="Z", segs=10)  # keylock cylinder
    C.add_quad_label("BADGE_PLATE_BRAND", 0.056, 0.010, -0.170, h * 0.5 - 0.010, front_z + 0.0018, mat_dc, root, facing="+Z")

    # Rear: Dual heavy Anderson DC connectors (UPS IN + EBM DAISY-CHAIN OUT), high-amp DC breaker, passive rear vent, ground stud
    _add_anderson_dc_rear(bm_face, bm_cav, bm_dc, -0.145, 0.0, rear_z, scale=1.15)
    _add_anderson_dc_rear(bm_face, bm_cav, bm_dc, -0.088, 0.0, rear_z, scale=1.15)
    _add_breaker_rear(bm_body, bm_cav, bm_dc, -0.025, 0.0, rear_z, h=0.028 if height_u == 2 else 0.036)
    _add_louver_grille(bm_body, bm_cav, 0.105, 0.0, rear_z, 0.165, h - 0.026, rows=4 if height_u == 2 else 6, facing="-Z")
    # Chassis grounding lug
    _cyl(bm_dc, 0.0045, 0.007, -0.194, -0.018, rear_z - 0.003, axis="Z", segs=8)

    _add_batt_anchors(root, front_z, height_u, (-0.115, 0.115))
    _add_power_inlet_anchor(root, -0.145, 0.0, rear_z, inlet_type="anderson_dc", psu_id="DC_BUS_IN")
    _add_status_leds(root, mat_led, [
        ("STATUS_LED_PWR_MAIN", "power", "DC_BUS_IN", -0.007, 0.012, front_z + 0.004, 0.007, 0.005),
        ("STATUS_LED_BATT_01", "battery", "BATT_MOD_01", 0.007, 0.012, front_z + 0.004, 0.007, 0.005),
    ])

    _finish(f"GEO_EBM{height_u}U_CHASSIS", bm_body, mat_body, root, bevel=0.0010, bevel_segs=1)
    _finish(f"GEO_EBM{height_u}U_BEZEL", bm_face, mat_face, root, bevel=0.0009, bevel_segs=1)
    _finish(f"GEO_EBM{height_u}U_DC_ACCENT", bm_dc, mat_dc, root, bevel=0.0005, bevel_segs=1)
    _finish(f"GEO_EBM{height_u}U_CAVITIES", bm_cav, mat_cav, root)

    return _export_host(
        asset_key,
        f"power_rack/battery_pack/{asset_key}.blend",
        root, height_u, "generic", f"Generic {height_u}U UPS Battery Pack", "power_rack_ebm",
        "generic_standard", "front_to_back",
        focus_zones={
            "leds": {"center": [0.0, 0.0, front_z], "face": "front", "distanceM": 0.22},
            "ports": {"center": [-0.115, 0.0, rear_z], "face": "rear", "distanceM": 0.24},
            "psu": {"center": [-0.145, 0.0, rear_z], "face": "rear", "distanceM": 0.20},
        },
        silkscreen=[-0.170, h * 0.5 - 0.010, front_z + 0.002, 0.056, 0.010],
        lod1_body_rgb=(52, 58, 68), lod1_accent_rgb=(204, 118, 28),
        has_hmi=False,
        skip_thumbs=skip_thumbs,
    )


# ---------------------------------------------------------------------------
# 3. Rack UPS FRU Builders (2, mount_reference="anchor_origin", <= 60 KiB)
# ---------------------------------------------------------------------------

def build_fru_ups_batt_drawer() -> dict[str, Any]:
    """Hot-swap rack UPS battery cartridge w/ ergonomic pull handle, 4 VRLA cells, rear Anderson blade."""
    _clear_scene()
    root = C.create_root()

    # Lock plane at Z=0.000; handle protrudes to +0.024m; steel battery tray extends to -0.336m
    w, h, tray_d = 0.165, 0.068, 0.336

    mat_tray = _make_tex_mat("MAT_FRU_BATT_TRAY", "fru_batt_galv", (142, 150, 160), roughness=0.38, metallic=0.70, size=256, seed=101, brushed=True)
    mat_cell = _make_solid_mat("MAT_FRU_BATT_CELL", (38, 44, 52), metallic=0.08, roughness=0.58)
    mat_acc = _make_solid_mat("MAT_FRU_BATT_ACCENT", (212, 82, 26), metallic=0.18, roughness=0.36)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_tray = bmesh.new()
    bm_cell = bmesh.new()
    bm_acc = bmesh.new()

    # Front retaining faceplate seated flush at Z = 0.000 (spanning [-0.004, +0.004])
    _box(bm_tray, w, h, 0.005, 0.0, 0.0, 0.0015)
    # Ergonomic front U-shaped hot-swap pull handle extending to maxZ = +0.024
    _box(bm_cell, 0.096, 0.010, 0.008, 0.0, -0.006, 0.020)
    for sx in (-1.0, 1.0):
        _box(bm_cell, 0.010, 0.010, 0.020, sx * 0.043, -0.006, 0.012)
    # Top retaining thumbscrew & orange high-voltage DC pull tab stripe
    _cyl(bm_tray, 0.0042, 0.008, -w * 0.5 + 0.014, h * 0.5 - 0.012, 0.006, axis="Z", segs=8)
    _cyl(bm_tray, 0.0042, 0.008, w * 0.5 - 0.014, h * 0.5 - 0.012, 0.006, axis="Z", segs=8)
    _box(bm_acc, 0.084, 0.007, 0.003, 0.0, h * 0.5 - 0.010, 0.0048)

    # U-channel steel tray bottom + left/right side rails extending behind lock plane (-Z)
    _box(bm_tray, w - 0.004, 0.003, tray_d, 0.0, -h * 0.5 + 0.0015, -tray_d * 0.5)
    for sx in (-1.0, 1.0):
        _box(bm_tray, 0.003, h * 0.55, tray_d, sx * (w * 0.5 - 0.0035), -h * 0.22, -tray_d * 0.5)
    # Rear bulkhead plate
    _box(bm_tray, w - 0.004, h - 0.004, 0.004, 0.0, 0.0, -tray_d + 0.002)

    # 4x sealed VRLA 12V battery block cells visibly nested inside steel carrier (2x2 array)
    for cz_i, cz in enumerate((-0.086, -0.244)):
        for cx in (-0.039, 0.039):
            _box(bm_cell, 0.072, h - 0.009, 0.146, cx, 0.001, cz)
            # Positive terminal cap & jumper bar on top of each cell
            _box(bm_acc, 0.012, 0.004, 0.014, cx + 0.020, h * 0.5 - 0.003, cz + 0.052)
    # Rear blind-mate Anderson DC power blade connector
    _box(bm_acc, 0.036, 0.018, 0.014, 0.0, -0.006, -tray_d - 0.005)

    C.add_led(
        "STATUS_LED_BATT_01",
        0.054, h * 0.5 - 0.010, 0.0055,
        0.008, 0.005, 0.003, mat_led, root,
        {"component_type": "status_led", "led_channel": "battery", "module_id": "BATT_MOD", "connection_face": "front"},
    )

    _finish("GEO_FRU_BATT_TRAY", bm_tray, mat_tray, root, bevel=0.0006, bevel_segs=1)
    _finish("GEO_FRU_BATT_CELLS", bm_cell, mat_cell, root, bevel=0.0008, bevel_segs=1)
    _finish("GEO_FRU_BATT_ACCENT", bm_acc, mat_acc, root)

    return _export_fru(
        "fru_ups_batt_drawer",
        "power_rack/fru/fru_ups_batt_drawer.blend",
        root,
        "Rack UPS Hot-Swap Battery Cartridge",
        "fru_battery",
    )


def build_fru_ups_snmp_card() -> dict[str, Any]:
    """Rack UPS SNMP Network Management Card w/ shielded RJ45, thumbscrews, PCB, gold fingers & status LED."""
    _clear_scene()
    root = C.create_root()

    # Lock plane at Z=0.000; bracket + thumbscrews protrude to +0.014m; PCB extends to -0.121m
    w, h, pcb_d = 0.115, 0.032, 0.121

    mat_brkt = _make_tex_mat("MAT_FRU_SNMP_BRACKET", "fru_snmp_steel", (166, 174, 184), roughness=0.34, metallic=0.76, size=256, seed=102, brushed=True)
    mat_pcb = _make_solid_mat("MAT_FRU_SNMP_PCB", (38, 96, 56), metallic=0.08, roughness=0.52)
    mat_dark = _make_solid_mat("MAT_FRU_SNMP_DARK", (34, 40, 48), metallic=0.15, roughness=0.60)
    mat_gold = _make_solid_mat("MAT_FRU_SNMP_GOLD", (204, 152, 46), metallic=0.88, roughness=0.28)
    mat_led = _make_solid_mat("MAT_LED_STATUS_OFF", (38, 48, 56), metallic=0.12, roughness=0.25)

    bm_brkt = bmesh.new()
    bm_pcb = bmesh.new()
    bm_dark = bmesh.new()
    bm_gold = bmesh.new()

    # Front brushed stainless faceplate at Z = 0.000
    _box(bm_brkt, w, h, 0.003, 0.0, 0.0, 0.0010)
    # Left & right knurled thumbscrews protruding to +0.014m
    for sx in (-1.0, 1.0):
        _cyl(bm_brkt, 0.0052, 0.011, sx * (w * 0.5 - 0.009), 0.0, 0.0080, axis="Z", segs=10)
        _cyl(bm_brkt, 0.0026, 0.006, sx * (w * 0.5 - 0.009), 0.0, -0.0020, axis="Z", segs=8)

    # Shielded RJ45 Ethernet management port (left-center)
    rj_x = -0.018
    p_rj = C.bl_pos(rj_x, 0.0, 0.0025)
    C.add_frame_ring_bm(bm_brkt, p_rj.x, p_rj.y - 0.0020, p_rj.z, 0.016, 0.014, 0.013, 0.011, 0.0040, facing="+Z")
    _box(bm_dark, 0.013, 0.011, 0.002, rj_x, 0.0, 0.0022)
    _box(bm_gold, 0.009, 0.002, 0.002, rj_x, -0.003, 0.0032)

    # Mini-USB / Environmental sensor port (right-center)
    _box(bm_brkt, 0.011, 0.008, 0.0035, 0.012, 0.0, 0.0032)
    _box(bm_dark, 0.008, 0.005, 0.0038, 0.012, 0.0, 0.0034)
    # Reset pinhole
    _cyl(bm_dark, 0.0014, 0.003, 0.032, -0.005, 0.0022, axis="Z", segs=8)

    # Green fiberglass PCB extending behind faceplate (-Z)
    _box(bm_pcb, w - 0.022, 0.0022, pcb_d - 0.004, 0.0, -0.006, -pcb_d * 0.5)
    # RJ45 magnetic housing, main ARM SoC IC, flash chip & gold rear edge connector fingers
    _box(bm_brkt, 0.016, 0.014, 0.022, rj_x, 0.0, -0.011)
    _box(bm_dark, 0.020, 0.004, 0.020, 0.004, -0.003, -0.056)
    _box(bm_dark, 0.012, 0.003, 0.014, -0.024, -0.0035, -0.072)
    _box(bm_gold, 0.044, 0.0026, 0.008, 0.0, -0.006, -pcb_d + 0.002)

    C.add_anchor(
        "PORT_ANCHOR_FRONT_0_1",
        rj_x, 0.0, 0.0045,
        root,
        extras={
            "component_type": "port_anchor",
            "slot": 0,
            "subslot": 0,
            "port_index": 1,
            "media": "mgmt_rj45",
            "connection_face": "front",
            "plug_insert_depth_m": 0.008,
        },
        facing="+Z",
    )
    C.add_led(
        "STATUS_LED_NET_01",
        0.032, 0.005, 0.0032,
        0.006, 0.005, 0.003, mat_led, root,
        {"component_type": "status_led", "led_channel": "network", "module_id": "SNMP_CARD", "connection_face": "front"},
    )

    _finish("GEO_FRU_SNMP_BRACKET", bm_brkt, mat_brkt, root, bevel=0.0004, bevel_segs=1)
    _finish("GEO_FRU_SNMP_PCB", bm_pcb, mat_pcb, root)
    _finish("GEO_FRU_SNMP_CHIPS", bm_dark, mat_dark, root)
    _finish("GEO_FRU_SNMP_GOLD", bm_gold, mat_gold, root)

    return _export_fru(
        "fru_ups_snmp_card",
        "power_rack/fru/fru_ups_snmp_card.blend",
        root,
        "Rack UPS SNMP Network Management Card",
        "fru_ups_module",
    )


# ---------------------------------------------------------------------------
# Cycles CPU Multi-Asset Verification Preview Renderer
# ---------------------------------------------------------------------------

def render_preview_sheets(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    scratch_blend = C.SRC_BLEND_DIR / "_rack_ups_preview_scratch.blend"
    written: list[Path] = []

    def _append_group(items: list[tuple[str, tuple[float, float, float]]]) -> None:
        _clear_scene()
        bpy.ops.wm.save_as_mainfile(filepath=str(scratch_blend))
        for idx, (rel, loc_gltf) in enumerate(items):
            p = str(C.SRC_BLEND_DIR / rel)
            with bpy.data.libraries.load(p, link=False) as (df, dt):
                dt.objects = list(df.objects)
            r_obj = None
            for o in dt.objects:
                if o is None:
                    continue
                bpy.context.scene.collection.objects.link(o)
                o.name = f"G{idx}_{o.name}"
                if o.parent is None:
                    r_obj = o
            if r_obj is not None:
                r_obj.location = C.bl_pos(*loc_gltf)

    # 1. 5 Independent Vendor 2U Rack UPS Lineup (Front 3/4 + Rear 3/4)
    vendors = [
        ("power_rack/ups_rack/apc_smartups_srt_2u.blend", (0.0, 0.00, 0.0)),
        ("power_rack/ups_rack/vertiv_gxt5_2u.blend", (0.0, 0.115, 0.0)),
        ("power_rack/ups_rack/huawei_ups2000g_2u.blend", (0.0, 0.230, 0.0)),
        ("power_rack/ups_rack/eaton_9px_2u.blend", (0.0, 0.345, 0.0)),
        ("power_rack/ups_rack/kebos_rack_ups_2u.blend", (0.0, 0.460, 0.0)),
    ]
    _append_group(vendors)
    C.setup_studio_render(1280, 920, samples=16, bg_rgb=(0.12, 0.15, 0.19))
    C.add_three_point_lights((0.0, 0.23, 0.0), 0.95)
    p1 = C.render_view(out_dir / "phase5_vendor_rack_ups_front.png", (0.48, 0.30, 1.32), (0.0, 0.23, 0.08), lens=44.0)
    p2 = C.render_view(out_dir / "phase5_vendor_rack_ups_rear.png", (-0.48, 0.30, -1.32), (0.0, 0.23, -0.08), lens=44.0)
    written.extend([p1, p2])

    # 2. 5 Generic Rack UPS + Battery Packs + 2 FRU Modules Lineup
    generics_frus = [
        ("power_rack/ups_rack/rack__1u_ups.blend", (-0.28, 0.00, 0.0)),
        ("power_rack/ups_rack/rack__2u_ups.blend", (-0.28, 0.11, 0.0)),
        ("power_rack/ups_rack/rack__3u_ups.blend", (-0.28, 0.26, 0.0)),
        ("power_rack/battery_pack/rack__2u_ups_battery_pack.blend", (0.28, 0.06, 0.0)),
        ("power_rack/battery_pack/rack__3u_ups_battery_pack.blend", (0.28, 0.22, 0.0)),
        ("power_rack/fru/fru_ups_batt_drawer.blend", (-0.12, 0.42, 0.28)),
        ("power_rack/fru/fru_ups_snmp_card.blend", (0.14, 0.42, 0.28)),
    ]
    _append_group(generics_frus)
    C.setup_studio_render(1280, 820, samples=16, bg_rgb=(0.12, 0.15, 0.19))
    C.add_three_point_lights((0.0, 0.20, 0.05), 1.05)
    p3 = C.render_view(out_dir / "phase5_generic_ups_ebm_frus_front.png", (0.36, 0.36, 1.38), (0.0, 0.20, 0.05), lens=46.0)
    p4 = C.render_view(out_dir / "phase5_generic_ups_ebm_frus_rear.png", (-0.36, 0.34, -1.32), (0.0, 0.16, -0.05), lens=46.0)
    written.extend([p3, p4])

    if scratch_blend.exists():
        scratch_blend.unlink()
    return written


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def _all_builders(skip_thumbs: bool) -> list[tuple[str, Any]]:
    return [
        ("apc_smartups_srt_2u", lambda: build_apc_smartups_srt_2u(skip_thumbs=skip_thumbs)),
        ("vertiv_gxt5_2u", lambda: build_vertiv_gxt5_2u(skip_thumbs=skip_thumbs)),
        ("huawei_ups2000g_2u", lambda: build_huawei_ups2000g_2u(skip_thumbs=skip_thumbs)),
        ("eaton_9px_2u", lambda: build_eaton_9px_2u(skip_thumbs=skip_thumbs)),
        ("kebos_rack_ups_2u", lambda: build_kebos_rack_ups_2u(skip_thumbs=skip_thumbs)),
        ("rack__1u_ups", lambda: build_generic_rack_ups(1, skip_thumbs=skip_thumbs)),
        ("rack__2u_ups", lambda: build_generic_rack_ups(2, skip_thumbs=skip_thumbs)),
        ("rack__3u_ups", lambda: build_generic_rack_ups(3, skip_thumbs=skip_thumbs)),
        ("rack__2u_ups_battery_pack", lambda: build_generic_battery_pack(2, skip_thumbs=skip_thumbs)),
        ("rack__3u_ups_battery_pack", lambda: build_generic_battery_pack(3, skip_thumbs=skip_thumbs)),
        ("fru_ups_batt_drawer", build_fru_ups_batt_drawer),
        ("fru_ups_snmp_card", build_fru_ups_snmp_card),
    ]


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Build Phase 5 rack UPS, EBM battery pack & FRU assets")
    parser.add_argument("--only", default="", help="Comma-separated asset_keys to build")
    parser.add_argument("--skip-thumbs", action="store_true", help="Skip Cycles CPU WebP thumbnail rendering")
    parser.add_argument("--validate-blend", action="store_true", help="Run validate_blend.check_file on all built .blend files")
    parser.add_argument("--preview-dir", default="", help="Optional dir for multi-asset Cycles verification PNGs")
    args = parser.parse_args(argv)

    only = {s.strip() for s in args.only.split(",") if s.strip()}
    builders = [(k, fn) for k, fn in _all_builders(args.skip_thumbs) if not only or k in only]

    results: list[dict[str, Any]] = []
    for key, fn in builders:
        print(f"[build_rack_ups_phase5] Building {key}...")
        res = fn()
        results.append(res)
        print(
            f"  OK {key}: dims={res['dims']} tris={res['tris']} "
            f"LOD0={res['lod0_kb']}KB LOD1={res['lod1_kb']}KB LOD2={res['lod2_kb']}KB "
            f"thumbs={res['thumb_kb']}KB total={res['total_kb']}KB"
        )

    tot_kb = sum(r["total_kb"] for r in results)
    print(f"\nBuilt {len(results)} assets. Total added (GLBs + LOD1/2 + WebP thumbs): {tot_kb / 1024:.2f} MB ({tot_kb:.1f} KB)")

    if args.preview_dir:
        written = render_preview_sheets(Path(args.preview_dir))
        for p in written:
            print(f"PREVIEW {p}")

    if args.validate_blend:
        errs: list[str] = []
        for r in results:
            rel = f"assets/source/blender/{r['blend']}"
            e = VB.check_file(rel)
            if e:
                errs.extend(e)
            else:
                print(f"BLEND OK  {rel}")
        if errs:
            for e in errs:
                print("BLEND ERR", e)
            sys.exit(1)
        print(f"Validated {len(results)} Phase 5 rack UPS .blend files via validate_blend.py: PASS")


if __name__ == "__main__":
    main()
