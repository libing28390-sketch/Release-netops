"""Shared Blender 5.3.1 utilities for Nexora RackVision v3.1 pipeline.

IMPORTANT:
- NEVER call bpy.ops.wm.read_factory_settings() — it unloads the MCP addon.
- Blender space: +Z up, -Y front, metric 1m.
- glTF export (export_yup=True): (bx, by, bz) -> (gx, gy, gz) = (bx, bz, -by) => +Y up, +Z front.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Iterable, Sequence

import bmesh
import bpy
from mathutils import Matrix, Vector

REPO_ROOT = Path(__file__).resolve().parents[2]
TEX_DIR = REPO_ROOT / "assets" / "source" / "textures" / "v3"
SRC_BLEND_DIR = REPO_ROOT / "assets" / "source" / "blender"
LIB_DIR = SRC_BLEND_DIR / "lib"
BUILD_GLB_DIR = REPO_ROOT / "assets" / "build" / "glb"
PUBLIC_GLB_DIR = REPO_ROOT / "public" / "assets" / "3d"
THUMB_DIR = PUBLIC_GLB_DIR / "thumbnails"

U_M = 0.04445
RAIL_FACE_Z = 0.420  # glTF +Z front / -Z rear (Blender -Y / +Y)
EAR_OUTER_W = 0.4826
HOLE_SPACING_X = 0.465

_IMAGE_CACHE: dict[str, bpy.types.Image] = {}


def bl_pos(gx: float, gy: float, gz: float) -> Vector:
    """Convert glTF (+Y up, +Z front) coordinates to Blender (+Z up, -Y front)."""
    return Vector((gx, -gz, gy))


def bl_box_dims(gw: float, gh: float, gd: float) -> tuple[float, float, float]:
    """Convert glTF (width X, height Y, depth Z) dimensions to Blender (X, Y, Z)."""
    return (gw, gd, gh)


def clear_scene() -> None:
    """Safely reset scene contents WITHOUT calling read_factory_settings()."""
    _IMAGE_CACHE.clear()
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh, do_unlink=True)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat, do_unlink=True)
    for img in list(bpy.data.images):
        bpy.data.images.remove(img, do_unlink=True)
    for light in list(bpy.data.lights):
        bpy.data.lights.remove(light, do_unlink=True)
    for cam in list(bpy.data.cameras):
        bpy.data.cameras.remove(cam, do_unlink=True)

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    for k in list(scene.keys()):
        if not k.startswith("_"):
            del scene[k]


def create_root(name: str = "NEXORA_ASSET_ROOT") -> bpy.types.Object:
    root = bpy.data.objects.new(name, None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.05
    bpy.context.scene.collection.objects.link(root)
    return root


def _load_image(filename: str, colorspace: str = "sRGB") -> bpy.types.Image:
    key = f"{filename}|{colorspace}"
    cached = _IMAGE_CACHE.get(key)
    if cached is not None and cached.name in bpy.data.images:
        return cached
    path = TEX_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Missing generated texture: {path}")
    img = bpy.data.images.load(str(path), check_existing=False)
    img.colorspace_settings.name = colorspace
    img.pack()
    _IMAGE_CACHE[key] = img
    return img


def make_textured_pbr(
    name: str,
    prefix: str,
    uv_scale: float = 1.0,
    alpha_mode: str = "OPAQUE",
    double_sided: bool = False,
) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.use_backface_culling = not double_sided
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # UV straight into Image Texture (NO Mapping node -> zero KHR_texture_transform, pure glTF 2.0 Core!)
    # Base Color (sRGB)
    img_col = _load_image(f"{prefix}_albedo.png", "sRGB")
    tex_col = nt.nodes.new("ShaderNodeTexImage")
    tex_col.image = img_col
    nt.links.new(tex_col.outputs["Color"], bsdf.inputs["Base Color"])
    if alpha_mode != "OPAQUE":
        nt.links.new(tex_col.outputs["Alpha"], bsdf.inputs["Alpha"])
        if hasattr(mat, "blend_method"):
            try:
                mat.blend_method = "CLIP" if alpha_mode == "MASK" else "BLEND"
            except Exception:
                pass
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"

    # ORM (Linear: R=AO, G=Roughness, B=Metallic) — glTF exporter automatically packs SeparateColor RGB!
    img_orm = _load_image(f"{prefix}_orm.png", "Non-Color")
    tex_orm = nt.nodes.new("ShaderNodeTexImage")
    tex_orm.image = img_orm
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.mode = "RGB"
    nt.links.new(tex_orm.outputs["Color"], sep.inputs["Color"])
    nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
    nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

    # Connect AO via glTF Settings node if available, else keep ORM R cleanly baked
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

    # Normal (Linear OpenGL +Y)
    img_nrm = _load_image(f"{prefix}_normal.png", "Non-Color")
    tex_nrm = nt.nodes.new("ShaderNodeTexImage")
    tex_nrm.image = img_nrm
    nrm_node = nt.nodes.new("ShaderNodeNormalMap")
    nrm_node.inputs["Strength"].default_value = 0.65 if alpha_mode != "OPAQUE" else 0.14
    nt.links.new(tex_nrm.outputs["Color"], nrm_node.inputs["Color"])
    nt.links.new(nrm_node.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def make_solid_pbr(
    name: str,
    rgba: tuple[float, float, float, float],
    metallic: float = 0.0,
    roughness: float = 0.45,
    emissive: tuple[float, float, float] | None = None,
    emissive_strength: float = 0.0,
    alpha: float = 1.0,
) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = rgba
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = max(0.20, roughness) if metallic < 0.95 else roughness
    if emissive is not None and emissive_strength > 0.0:
        bsdf.inputs["Emission Color"].default_value = (*emissive, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emissive_strength
    if alpha < 1.0:
        bsdf.inputs["Alpha"].default_value = alpha
    return mat


def make_label_material(name: str, image_file: str, roughness: float = 0.48, metallic: float = 0.10,
                        alpha_blend: bool = False) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    img = _load_image(image_file, "sRGB")
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.extension = "CLIP"
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    # Ensure Blender 5.3 WebP alpha mode works smoothly
    if alpha_blend:
        nt.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
        if hasattr(mat, "blend_method"):
            try:
                mat.blend_method = "BLEND"
            except Exception:
                pass
        if hasattr(mat, "surface_render_method"):
            mat.surface_render_method = "DITHERED"
    return mat


def build_shared_palette() -> dict[str, bpy.types.Material]:
    """Standard v3.1 material palette (strictly compact draw calls)."""
    return {
        "rack_frame": make_textured_pbr("MAT_RACK_FRAME", "rack_frame_dark", uv_scale=2.0),
        "rack_side": make_textured_pbr("MAT_RACK_SIDE", "rack_side_graphite", uv_scale=2.0),
        "galv_steel": make_textured_pbr("MAT_GALV_STEEL", "galv_steel", uv_scale=3.0),
        "hex_mesh": make_textured_pbr("MAT_HEX_MESH", "rack_hex_mesh", uv_scale=6.0, alpha_mode="MASK", double_sided=True),
        "rail_ruler": make_label_material("MAT_RAIL_RULER_42U", "rack_rail_42u.png", roughness=0.40, metallic=0.55),
        "cisco_face": make_textured_pbr("MAT_CISCO_FACE", "cisco_gunmetal", uv_scale=2.5),
        "cisco_body": make_textured_pbr("MAT_CISCO_BODY", "cisco_body", uv_scale=2.0),
        "cisco_accent": make_solid_pbr("MAT_CISCO_ACCENT", (0.0, 0.56, 0.72, 1.0), metallic=0.35, roughness=0.30),
        "h3c_face": make_textured_pbr("MAT_H3C_FACE", "h3c_silver", uv_scale=2.5),
        "h3c_body": make_textured_pbr("MAT_H3C_BODY", "h3c_body", uv_scale=2.0),
        "h3c_accent": make_solid_pbr("MAT_H3C_ACCENT", (0.72, 0.05, 0.08, 1.0), metallic=0.25, roughness=0.34),
        "port_shield": make_textured_pbr("MAT_PORT_SHIELD", "port_shield", uv_scale=4.0),
        "polymer_dark": make_textured_pbr("MAT_POLYMER_DARK", "polymer_dark", uv_scale=3.0),
        "cavity_dark": make_solid_pbr("MAT_CAVITY_DARK", (0.015, 0.022, 0.032, 1.0), metallic=0.08, roughness=0.82),
        "gold": make_solid_pbr("MAT_CONTACT_GOLD", (0.88, 0.62, 0.16, 1.0), metallic=0.92, roughness=0.26),
        "pdu_red": make_solid_pbr("MAT_PDU_RED", (0.70, 0.06, 0.06, 1.0), metallic=0.18, roughness=0.36),
        "pdu_blue": make_solid_pbr("MAT_PDU_BLUE", (0.04, 0.25, 0.72, 1.0), metallic=0.18, roughness=0.36),
        "amber_accent": make_solid_pbr("MAT_AMBER_ACCENT", (0.86, 0.45, 0.04, 1.0), metallic=0.20, roughness=0.35),
        "led_port_off": make_solid_pbr("MAT_LED_PORT_OFF", (0.06, 0.10, 0.14, 1.0), metallic=0.12, roughness=0.22),
        "led_status_off": make_solid_pbr("MAT_LED_STATUS_OFF", (0.05, 0.09, 0.13, 1.0), metallic=0.10, roughness=0.22),
        "screen_dark": make_solid_pbr("MAT_SCREEN_DARK", (0.015, 0.055, 0.085, 1.0), metallic=0.12, roughness=0.22,
                                      emissive=(0.04, 0.24, 0.36), emissive_strength=0.45),
    }


def box_uv_bm(bm: bmesh.types.BMesh, scale: float = 4.0) -> None:
    """Assign deterministic cubic box projection UVs (TEXCOORD_0) in meters."""
    uv_layer = bm.loops.layers.uv.verify()
    for f in bm.faces:
        n = f.normal
        ax, ay, az = abs(n.x), abs(n.y), abs(n.z)
        for loop in f.loops:
            co = loop.vert.co
            if az >= ax and az >= ay:
                loop[uv_layer].uv = (co.x * scale, co.y * scale)
            elif ax >= ay:
                loop[uv_layer].uv = (co.y * scale, co.z * scale)
            else:
                loop[uv_layer].uv = (co.x * scale, co.z * scale)


def _finalize_bm_obj(name: str, bm: bmesh.types.BMesh, mat: bpy.types.Material,
                     parent: bpy.types.Object | None, bevel_w: float = 0.0,
                     bevel_segs: int = 2, weighted_normal: bool = True,
                     uv_scale: float = 4.0) -> bpy.types.Object:
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if bevel_w > 0.0 and len(bm.edges) > 0:
        sharp_edges = [e for e in bm.edges if len(e.link_faces) == 2 and e.calc_face_angle(0.0) > math.radians(32)]
        if sharp_edges:
            bmesh.ops.bevel(
                bm,
                geom=sharp_edges,
                offset=bevel_w,
                segments=bevel_segs,
                profile=0.5,
                affect="EDGES",
                clamp_overlap=True,
            )
    box_uv_bm(bm, scale=uv_scale)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    # Mathematically flat normals on box faces (>=32 deg sharp) so bevel strips never warp flat sheet metal!
    mesh.polygons.foreach_set("use_smooth", [False] * len(mesh.polygons))
    if mat is not None:
        mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    if weighted_normal and bevel_segs >= 2:
        mod = obj.modifiers.new("WeightedNormal", "WEIGHTED_NORMAL")
        mod.keep_sharp = True
        mod.weight = 50
    return obj


def add_box(name: str, w: float, h: float, d: float, gx: float, gy: float, gz: float,
            mat: bpy.types.Material, parent: bpy.types.Object | None = None,
            bevel: float = 0.001, bevel_segs: int = 2, uv_scale: float = 4.0,
            weighted_normal: bool = True) -> bpy.types.Object:
    """Create a box specified in glTF dims (w=X, h=Y, d=Z) and glTF center (gx, gy, gz)."""
    bm = bmesh.new()
    bx, by, bz = bl_box_dims(w, h, d)
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((bx, by, bz, 1.0)))
    obj = _finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=bevel_segs,
                           weighted_normal=weighted_normal, uv_scale=uv_scale)
    obj.location = bl_pos(gx, gy, gz)
    return obj


def add_cylinder(name: str, radius: float, length: float, gx: float, gy: float, gz: float,
                 axis: str, mat: bpy.types.Material, parent: bpy.types.Object | None = None,
                 segments: int = 16, bevel: float = 0.0, uv_scale: float = 6.0) -> bpy.types.Object:
    """axis is in glTF space: 'X', 'Y', or 'Z'."""
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=False,
        segments=segments,
        radius1=radius,
        radius2=radius,
        depth=length,
    )
    if axis == "Z":
        # Blender Z-axis cylinder -> Blender Y-axis (glTF Z)
        bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    elif axis == "X":
        bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "Y"))
    obj = _finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=1,
                           weighted_normal=True, uv_scale=uv_scale)
    obj.location = bl_pos(gx, gy, gz)
    return obj


def add_quad_label(name: str, w: float, h: float, gx: float, gy: float, gz: float,
                   mat: bpy.types.Material, parent: bpy.types.Object | None = None,
                   facing: str = "+Z") -> bpy.types.Object:
    """Create a UV [0,1] non-mirrored quad facing '+Z' (front) or '-Z' (rear)."""
    bm = bmesh.new()
    hw, hh = w * 0.5, h * 0.5
    if facing == "+Z":
        # In Blender, front is -Y; normal points toward -Y
        v0 = bm.verts.new((-hw, 0.0, -hh))
        v1 = bm.verts.new((+hw, 0.0, -hh))
        v2 = bm.verts.new((+hw, 0.0, +hh))
        v3 = bm.verts.new((-hw, 0.0, +hh))
    else:
        # Facing -Z (Blender +Y)
        v0 = bm.verts.new((+hw, 0.0, -hh))
        v1 = bm.verts.new((-hw, 0.0, -hh))
        v2 = bm.verts.new((-hw, 0.0, +hh))
        v3 = bm.verts.new((+hw, 0.0, +hh))
    face = bm.faces.new((v0, v1, v2, v3))
    uv_layer = bm.loops.layers.uv.verify()
    uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    for loop, uv in zip(face.loops, uvs):
        loop[uv_layer].uv = uv
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    obj.location = bl_pos(gx, gy, gz)
    return obj


def add_frame_ring_bm(bm: bmesh.types.BMesh, cx: float, cy: float, cz: float,
                      outer_w: float, outer_h: float, inner_w: float, inner_h: float,
                      depth: float, facing: str = "+Z") -> None:
    """Append a real 3D recessed frame (solid outer rim + beveled inner throat walls)."""
    sign = -1.0 if facing == "+Z" else 1.0  # Blender Y direction toward viewer
    y_back = cy - sign * (depth * 0.5)
    y_front = cy + sign * (depth * 0.5)
    ow, oh = outer_w * 0.5, outer_h * 0.5
    iw, ih = inner_w * 0.5, inner_h * 0.5

    # Build 4 solid wall slabs (top, bottom, left, right) -> zero flipped normals, true solid cavity rim
    bar_t = (outer_h - inner_h) * 0.5
    bar_w = (outer_w - inner_w) * 0.5
    slabs = [
        (cx, (y_front + y_back) * 0.5, cz + ih + bar_t * 0.5, outer_w, depth, bar_t),
        (cx, (y_front + y_back) * 0.5, cz - ih - bar_t * 0.5, outer_w, depth, bar_t),
        (cx - iw - bar_w * 0.5, (y_front + y_back) * 0.5, cz, bar_w, depth, inner_h),
        (cx + iw + bar_w * 0.5, (y_front + y_back) * 0.5, cz, bar_w, depth, inner_h),
    ]
    for sx, sy, sz, sw, sd, sh in slabs:
        mat = Matrix.Translation((sx, sy, sz)) @ Matrix.Diagonal((sw, sd, sh, 1.0))
        bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def add_box_to_bm(bm: bmesh.types.BMesh, gw: float, gh: float, gd: float,
                  gx: float, gy: float, gz: float) -> None:
    pos = bl_pos(gx, gy, gz)
    bx, by, bz = bl_box_dims(gw, gh, gd)
    mat = Matrix.Translation(pos) @ Matrix.Diagonal((bx, by, bz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=mat)


def add_connector_to_bm(
    shield_bm: bmesh.types.BMesh,
    cavity_bm: bmesh.types.BMesh,
    resin_bm: bmesh.types.BMesh,
    gold_bm: bmesh.types.BMesh,
    kind: str,
    gx: float, gy: float, gz_face: float,
    w: float, h: float, depth: float = 0.0085,
    latch_top: bool = False,
    facing: str = "+Z",
) -> None:
    """Append an authentic recessed connector cage (RJ45 / SFP / SFP28 / QSFP28 / C14 / StackWise)."""
    s = 1.0 if facing == "+Z" else -1.0
    p = bl_pos(gx, gy, gz_face)
    wall = 0.00075 if kind in ("sfp", "sfp28", "rj45") else 0.00095
    iw, ih = max(0.002, w - 2.0 * wall), max(0.002, h - 2.0 * wall)

    # Shielded outer cage + raised lip protruding 3.6mm past panel face so socket cavity reads DEEP BLACK!
    lip_d = 0.0040
    add_frame_ring_bm(shield_bm, p.x, p.y - s * (lip_d * 0.5 - 0.0002), p.z,
                      w, h, iw, ih, lip_d, facing=facing)
    # Recessed dark back quad strictly OUTSIDE solid bezel plate (+0.4mm past gz_face, deep inside outer lip! 2 tris vs 12!)
    uv_c = cavity_bm.loops.layers.uv.verify()
    cp = bl_pos(gx, gy, gz_face + s * 0.0004)
    chw, chh = (iw + 0.0004) * 0.5, (ih + 0.0004) * 0.5
    if facing == "+Z":
        cvs = [cavity_bm.verts.new((cp.x - chw, cp.y, cp.z - chh)), cavity_bm.verts.new((cp.x + chw, cp.y, cp.z - chh)),
               cavity_bm.verts.new((cp.x + chw, cp.y, cp.z + chh)), cavity_bm.verts.new((cp.x - chw, cp.y, cp.z + chh))]
    else:
        cvs = [cavity_bm.verts.new((cp.x + chw, cp.y, cp.z - chh)), cavity_bm.verts.new((cp.x - chw, cp.y, cp.z - chh)),
               cavity_bm.verts.new((cp.x - chw, cp.y, cp.z + chh)), cavity_bm.verts.new((cp.x + chw, cp.y, cp.z + chh))]
    cf = cavity_bm.faces.new(cvs)
    for lp, uv in zip(cf.loops, [(0, 0), (1, 0), (1, 1), (0, 1)]):
        lp[uv_c].uv = uv

    ls = 1.0 if latch_top else -1.0
    if kind == "rj45":
        # Latch key slot + lean 8-pin gold contact row sitting cleanly inside dark throat
        add_box_to_bm(resin_bm, iw * 0.42, ih * 0.24, 0.0014, gx, gy + ls * ih * 0.30, gz_face + s * 0.0012)
        uv_g = gold_bm.loops.layers.uv.verify()
        pin_z = gz_face + s * 0.0016
        pin_y = gy - ls * ih * 0.24
        pin_h = ih * 0.30
        for i in range(8):
            px = gx + (i - 3.5) * (iw * 0.78 / 7.0)
            hw = 0.00026
            hh = pin_h * 0.5
            p = bl_pos(px, pin_y, pin_z)
            if facing == "+Z":
                vs = [gold_bm.verts.new((p.x - hw, p.y, p.z - hh)), gold_bm.verts.new((p.x + hw, p.y, p.z - hh)),
                      gold_bm.verts.new((p.x + hw, p.y, p.z + hh)), gold_bm.verts.new((p.x - hw, p.y, p.z + hh))]
            else:
                vs = [gold_bm.verts.new((p.x + hw, p.y, p.z - hh)), gold_bm.verts.new((p.x - hw, p.y, p.z - hh)),
                      gold_bm.verts.new((p.x - hw, p.y, p.z + hh)), gold_bm.verts.new((p.x + hw, p.y, p.z + hh))]
            f = gold_bm.faces.new(vs)
            for lp, uv in zip(f.loops, [(0, 0), (1, 0), (1, 1), (0, 1)]):
                lp[uv_g].uv = uv
    elif kind in ("sfp", "sfp28", "qsfp28"):
        # Inner molded guide tongue + gold optical/elec edge contact bar inside dark throat
        add_box_to_bm(resin_bm, iw - 0.0014, 0.0014, 0.0016, gx, gy - ls * ih * 0.16, gz_face + s * 0.0014)
        add_box_to_bm(gold_bm, iw * 0.56, 0.00055, 0.0012, gx, gy - ls * ih * 0.04, gz_face + s * 0.0016)
    elif kind == "c14":
        # IEC C14 dark throat with 3 brass pins (top earth, bottom L/N) clearly seated in recess
        for px, py in [(0.0, 0.0035), (-0.0068, -0.0028), (0.0068, -0.0028)]:
            add_box_to_bm(gold_bm, 0.0022, 0.0042, 0.0034, gx + px, gy + py, gz_face + s * 0.0021)
    elif kind == "stack":
        # Cisco StackWise-480 high-density keyed twin-row connector inside dark recess
        add_box_to_bm(resin_bm, iw * 0.80, ih * 0.24, 0.0018, gx, gy, gz_face + s * 0.0015)
        for i in range(6):
            px = gx + (i - 2.5) * (iw * 0.68 / 5.0)
            add_box_to_bm(gold_bm, 0.0007, 0.0012, 0.0018, px, gy + ih * 0.18, gz_face + s * 0.0016)
            add_box_to_bm(gold_bm, 0.0007, 0.0012, 0.0018, px, gy - ih * 0.18, gz_face + s * 0.0016)
    elif kind == "usb":
        add_box_to_bm(resin_bm, iw * 0.78, ih * 0.30, 0.0018, gx, gy - ih * 0.16, gz_face + s * 0.0015)


def add_fan_to_objects(
    name_prefix: str,
    gx: float, gy: float, gz: float,
    radius: float, axis: str,
    mat_blade: bpy.types.Material,
    mat_hub: bpy.types.Material,
    mat_guard: bpy.types.Material,
    mat_cavity: bpy.types.Material,
    parent: bpy.types.Object,
    blades: int = 7,
    with_guard: bool = True,
) -> bpy.types.Object:
    """Create a real 3D curved-blade axial fan with rotating ROT_FAN_* node & wire guard."""
    # Recessed dark shroud
    rot_empty = bpy.data.objects.new(name_prefix, None)
    rot_empty.empty_display_type = "ARROWS"
    rot_empty.empty_display_size = radius * 0.5
    rot_empty.parent = parent
    rot_empty.location = bl_pos(gx, gy, gz)
    bpy.context.scene.collection.objects.link(rot_empty)

    # Dark back cavity disc
    add_cylinder(f"GEO_{name_prefix}_SHROUD", radius * 0.98, 0.004, gx, gy, gz, axis,
                 mat_cavity, parent=parent, segments=24)

    # Pitched curved blades merged into one mesh under ROT_FAN_*
    bm = bmesh.new()
    for i in range(blades):
        ang = i * math.tau / blades
        blade_len = radius * 0.72
        blade_w = radius * 0.30
        bmat = (
            Matrix.Rotation(ang, 4, "Z")
            @ Matrix.Translation((radius * 0.54, 0.0, 0.0))
            @ Matrix.Rotation(math.radians(28), 4, "X")
            @ Matrix.Diagonal((blade_len, blade_w, max(0.0012, radius * 0.03), 1.0))
        )
        bmesh.ops.create_cube(bm, size=1.0, matrix=bmat)
    if axis == "Z":
        bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    elif axis == "X":
        bmesh.ops.rotate(bm, verts=bm.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "Y"))
    elif axis == "Y":
        pass  # Blender Z == glTF Y
    blade_obj = _finalize_bm_obj(f"GEO_{name_prefix}_BLADES", bm, mat_blade, rot_empty, bevel_w=0.0, uv_scale=8.0)

    # Center hub
    bm_h = bmesh.new()
    bmesh.ops.create_cone(bm_h, cap_ends=True, cap_tris=False, segments=16,
                          radius1=radius * 0.25, radius2=radius * 0.22, depth=max(0.005, radius * 0.14))
    if axis == "Z":
        bmesh.ops.rotate(bm_h, verts=bm_h.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
    _finalize_bm_obj(f"GEO_{name_prefix}_HUB", bm_h, mat_hub, rot_empty, bevel_w=0.0, uv_scale=8.0)

    # Concentric steel wire guard
    if with_guard:
        bm_g = bmesh.new()
        sign = 1.0 if axis == "Y" else -1.0
        for rfrac in (0.44, 0.70, 0.96):
            r = radius * rfrac
            segs = 14
            thick = max(0.0008, radius * 0.022)
            for k in range(segs):
                a0 = k * math.tau / segs
                a1 = (k + 1) * math.tau / segs
                mx, my = math.cos((a0 + a1) * 0.5) * r, math.sin((a0 + a1) * 0.5) * r
                seg_len = 2.0 * r * math.sin(math.pi / segs)
                sm = (
                    Matrix.Translation((mx, my, sign * max(0.004, radius * 0.09)))
                    @ Matrix.Rotation((a0 + a1) * 0.5 + math.pi * 0.5, 4, "Z")
                    @ Matrix.Diagonal((seg_len, thick, thick, 1.0))
                )
                bmesh.ops.create_cube(bm_g, size=1.0, matrix=sm)
        # Crossbars
        for ang in (0.0, math.pi * 0.5):
            cm = (
                Matrix.Translation((0.0, 0.0, sign * max(0.0045, radius * 0.095)))
                @ Matrix.Rotation(ang, 4, "Z")
                @ Matrix.Diagonal((radius * 2.0, max(0.001, radius * 0.028), max(0.001, radius * 0.025), 1.0))
            )
            bmesh.ops.create_cube(bm_g, size=1.0, matrix=cm)
        if axis == "Z":
            bmesh.ops.rotate(bm_g, verts=bm_g.verts, matrix=Matrix.Rotation(math.pi / 2, 3, "X"))
        g_obj = _finalize_bm_obj(f"GEO_{name_prefix}_GUARD", bm_g, mat_guard, parent, bevel_w=0.0, uv_scale=8.0)
        g_obj.location = bl_pos(gx, gy, gz)
    return rot_empty


def add_anchor(name: str, gx: float, gy: float, gz: float, parent: bpy.types.Object,
               extras: dict | None = None, facing: str = "+Z") -> bpy.types.Object:
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = "ARROWS"
    empty.empty_display_size = 0.014
    empty.parent = parent
    empty.location = bl_pos(gx, gy, gz)
    if facing == "-Z":
        # Rotate 180 deg around Blender Z (= glTF Y) so local +Z faces rear (-Z)
        empty.rotation_euler = (0.0, 0.0, math.pi)
    bpy.context.scene.collection.objects.link(empty)
    if extras:
        for k, v in extras.items():
            empty[k] = v
    return empty


def add_led(name: str, gx: float, gy: float, gz: float, w: float, h: float, d: float,
            mat: bpy.types.Material, parent: bpy.types.Object, extras: dict) -> bpy.types.Object:
    obj = add_box(name, w, h, d, gx, gy, gz, mat, parent=parent, bevel=0.0,
                  weighted_normal=False, uv_scale=10.0)
    for k, v in extras.items():
        obj[k] = v
    return obj


def add_screw(bm_metal: bmesh.types.BMesh, bm_slot: bmesh.types.BMesh,
              gx: float, gy: float, gz: float, radius: float = 0.0032, facing: str = "+Z") -> None:
    s = 1.0 if facing == "+Z" else -1.0
    p = bl_pos(gx, gy, gz)
    mat = Matrix.Translation(p) @ Matrix.Rotation(math.pi / 2, 4, "X")
    bmesh.ops.create_cone(bm_metal, cap_ends=True, cap_tris=False, segments=12,
                          radius1=radius, radius2=radius * 0.9, depth=0.0022, matrix=mat)
    # Recessed cross slot (Torx/Phillips groove)
    add_box_to_bm(bm_slot, radius * 1.15, radius * 0.24, 0.0008, gx, gy, gz + s * 0.0012)
    add_box_to_bm(bm_slot, radius * 0.24, radius * 1.15, 0.0008, gx, gy, gz + s * 0.0012)


def set_scene_extras(extras: dict) -> None:
    scene = bpy.context.scene
    for k, v in extras.items():
        scene[k] = v


def batch_apply_all_modifiers_and_transforms(root: bpy.types.Object) -> None:
    """Apply modifiers cleanly on mesh children (preserving Empty anchor hierarchies)."""
    bpy.ops.object.select_all(action="DESELECT")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in list(bpy.data.objects):
        if obj.type != "MESH" or not obj.modifiers:
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        new_mesh = bpy.data.meshes.new_from_object(eval_obj)
        old_mesh = obj.data
        old_name = old_mesh.name
        obj.modifiers.clear()
        obj.data = new_mesh
        if old_mesh.users == 0:
            bpy.data.meshes.remove(old_mesh)
        new_mesh.name = old_name


def save_blend(rel_path: str) -> Path:
    out = SRC_BLEND_DIR / rel_path
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out))
    return out


def compute_gltf_bbox(root: bpy.types.Object) -> tuple[list[float], list[float], list[float]]:
    """Return (min_xyz, max_xyz, dims_xyz) in glTF (+Y up, +Z front) coordinates."""
    deps = bpy.context.evaluated_depsgraph_get()
    xs, ys, zs = [], [], []
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        ev = obj.evaluated_get(deps)
        mw = ev.matrix_world
        for corner in ev.bound_box:
            wc = mw @ Vector(corner)
            # Blender (bx, by, bz) -> glTF (bx, bz, -by)
            xs.append(wc.x)
            ys.append(wc.z)
            zs.append(-wc.y)
    mn = [round(min(xs), 5), round(min(ys), 5), round(min(zs), 5)]
    mx = [round(max(xs), 5), round(max(ys), 5), round(max(zs), 5)]
    dm = [round(mx[i] - mn[i], 5) for i in range(3)]
    return mn, mx, dm


def export_glb(rel_name: str, extra_out_dirs: Iterable[Path] = (BUILD_GLB_DIR, PUBLIC_GLB_DIR)) -> tuple[list[Path], list[float], list[float], list[float]]:
    """Export uncompressed glTF 2.0 binary (.glb) with +Y up, +Z front, embedded WebP PBR textures & extras.

    Returns (paths, bbox_min, bbox_max, bbox_dims) in glTF space for exact LOD silhouette parity.
    """
    batch_apply_all_modifiers_and_transforms(bpy.data.objects["NEXORA_ASSET_ROOT"])
    # Sync exact evaluated dimensionsM and ensure assetVersion is always present!
    mn, mx, exact_dims = compute_gltf_bbox(bpy.data.objects["NEXORA_ASSET_ROOT"])
    if "dimensionsM" in bpy.context.scene:
        bpy.context.scene["dimensionsM"] = exact_dims
    if "assetVersion" not in bpy.context.scene:
        bpy.context.scene["assetVersion"] = "3.1.0"
    paths: list[Path] = []
    first: Path | None = None
    for d in extra_out_dirs:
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
                export_image_quality=82,
                export_draco_mesh_compression_enable=False,
                use_selection=False,
            )
            first = p
        else:
            p.write_bytes(first.read_bytes())
        paths.append(p)
    return paths, mn, mx, exact_dims


def export_lod_proxy_glb(rel_name: str, tier: str, dims_m: tuple[float, float, float],
                         center_gltf: tuple[float, float, float], color_rgba: tuple[float, float, float, float],
                         scene_extras: dict, front_label: str | None = None,
                         sub_boxes: list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float, float]]] | None = None) -> None:
    """Export crisp ultra-light LOD1 (<=2 mats, <=1200/3000 tris) or LOD2 (1 mat, <=300 tris) matching EXACT LOD0 bbox."""
    clear_scene()
    root = create_root()
    mat = make_solid_pbr(f"MAT_{tier}_MAIN", color_rgba, metallic=0.45, roughness=0.44)
    w, h, d = dims_m
    cx, cy, cz = center_gltf
    bm = bmesh.new()
    add_box_to_bm(bm, w, h, d, cx, cy, cz)
    _finalize_bm_obj(f"GEO_{tier}_SHELL", bm, mat, root, bevel_w=0.0, weighted_normal=False, uv_scale=2.0)
    if tier == "LOD1":
        if front_label:
            # Keep strictly <=2 static mats: shell + front badge quad (replaces separate accent mat!)
            mat_l = make_label_material(f"MAT_{tier}_FACE", front_label, roughness=0.42, metallic=0.25)
            add_quad_label(f"GEO_{tier}_BADGE", min(w * 0.62, 0.28), min(h * 0.62, 0.036),
                           cx, cy, cz + d * 0.5 + 0.0004, mat_l, parent=root, facing="+Z")
        elif sub_boxes:
            bm_d = bmesh.new()
            for (bw, bh, bd), (bx, by, bz), _ in sub_boxes:
                add_box_to_bm(bm_d, bw, bh, bd, bx, by, bz)
            mat_d = make_solid_pbr(f"MAT_{tier}_ACCENT", sub_boxes[0][2], metallic=0.55, roughness=0.38)
            _finalize_bm_obj(f"GEO_{tier}_DETAIL", bm_d, mat_d, root, bevel_w=0.0, weighted_normal=False, uv_scale=3.0)

    lod_extras = dict(scene_extras)
    lod_extras["lodTier"] = tier
    set_scene_extras(lod_extras)
    sub = "lod1" if tier == "LOD1" else "lod2"
    export_glb(f"{sub}/{rel_name}")


def setup_studio_render(width: int = 800, height: int = 600, samples: int = 24,
                        transparent: bool = False, bg_rgb: tuple[float, float, float] = (0.14, 0.17, 0.21)) -> None:
    """Headless-safe ray-traced Cycles CPU studio setup (avoids laptop Vulkan/OpenGL EEVEE stalls)."""
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.transparent_max_bounces = 4
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA" if transparent else "RGB"
    scene.render.film_transparent = transparent
    scene.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in scene.view_settings.bl_rna.properties["view_transform"].enum_items] else "Standard"
    scene.view_settings.exposure = -0.35

    world = scene.world or bpy.data.worlds.new("StudioWorld")
    scene.world = world
    if hasattr(world, "use_nodes") and not world.use_nodes:
        world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (*bg_rgb, 1.0)
        bg.inputs["Strength"].default_value = 1.05 if not transparent else 1.3

    # Remove old lights/cams
    for o in list(bpy.data.objects):
        if o.type in ("LIGHT", "CAMERA"):
            bpy.data.objects.remove(o, do_unlink=True)


def add_three_point_lights(target: tuple[float, float, float], span: float) -> None:
    tgt = bl_pos(*target)
    specs = [
        ("KeyLight", "AREA", (span * 1.6, -span * 2.2, span * 1.3), 18.0 * (span ** 2) + 3.0, (1.0, 0.98, 0.95), span * 2.4),
        ("FillLight", "AREA", (-span * 2.2, -span * 1.4, span * 0.9), 12.0 * (span ** 2) + 2.2, (0.86, 0.92, 1.0), span * 2.6),
        ("RimLight", "AREA", (0.2 * span, span * 2.2, span * 1.4), 13.0 * (span ** 2) + 2.5, (0.90, 0.95, 1.0), span * 2.2),
        ("RearFill", "AREA", (-span * 1.2, span * 2.2, span * 0.7), 11.0 * (span ** 2) + 2.0, (0.96, 0.98, 1.0), span * 2.4),
    ]
    for name, ltype, loc, energy, color, size in specs:
        ldata = bpy.data.lights.new(name, type=ltype)
        ldata.energy = energy
        ldata.color = color
        ldata.size = size
        lobj = bpy.data.objects.new(name, ldata)
        lobj.location = tgt + Vector(loc)
        direction = tgt - lobj.location
        lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        bpy.context.scene.collection.objects.link(lobj)


def render_view(out_path: Path, cam_gltf: tuple[float, float, float], tgt_gltf: tuple[float, float, float],
                ortho_scale: float | None = None, lens: float = 50.0) -> Path:
    cam_data = bpy.data.cameras.new("RenderCam")
    if ortho_scale is not None:
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = ortho_scale
    else:
        cam_data.type = "PERSP"
        cam_data.lens = lens
    cam_data.clip_start = 0.005
    cam_data.clip_end = 50.0
    cam_obj = bpy.data.objects.new("RenderCam", cam_data)
    cam_obj.location = bl_pos(*cam_gltf)
    direction = bl_pos(*tgt_gltf) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    out_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.context.scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(cam_obj, do_unlink=True)
    bpy.data.cameras.remove(cam_data, do_unlink=True)
    return out_path


def render_asset_thumbnails_png(asset_key: str, center_gltf: tuple[float, float, float],
                                dims_m: tuple[float, float, float], tmp_dir: Path,
                                include_rear: bool = True) -> dict[str, Path]:
    """Render front/rear ortho (transparent) + 45-deg thumb PNGs for WebP conversion."""
    w, h, d = dims_m
    cx, cy, cz = center_gltf
    span = max(w, h, d)
    out: dict[str, Path] = {}

    setup_studio_render(768, max(256, int(768 * min(1.4, max(0.28, h / max(w, 0.01))))), samples=8, transparent=True)
    add_three_point_lights(center_gltf, max(0.45, span))
    ortho_w = max(w * 1.12, h * 1.12)
    out["front"] = render_view(tmp_dir / f"{asset_key}_front.png", (cx, cy, cz + d * 1.8 + 0.6), center_gltf, ortho_scale=ortho_w)
    if include_rear:
        out["rear"] = render_view(tmp_dir / f"{asset_key}_rear.png", (cx, cy, cz - d * 1.8 - 0.6), center_gltf, ortho_scale=ortho_w)

    setup_studio_render(512, 512, samples=8, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
    add_three_point_lights(center_gltf, max(0.45, span))
    dist = max(0.42, span * 1.85)
    out["thumb"] = render_view(tmp_dir / f"{asset_key}_thumb.png",
                               (cx + dist * 0.62, cy + dist * 0.36, cz + dist * 0.78), center_gltf, lens=50.0)
    return out
