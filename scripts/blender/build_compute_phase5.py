"""Build Phase 5 Compute, Storage, Blade Chassis & Compute FRU assets (16 distinct v3.1 models).

Covers docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §8.1, §2.2, §4.4, §11, §13:
  1. Independent Vendor 2U Servers (5 distinct industrial designs, dimensionStatus="pending_verification"):
       - dell_poweredge_r750_2u        (silver/black honeycomb bezel + Dell blue accent + 8x bays)
       - hpe_proliant_dl380_2u         (charcoal + HPE emerald green trim + 24x SFF bay layout)
       - huawei_fusionserver_2288h_2u  (metallic grey + Huawei crimson trim + 8x bays)
       - inspur_nf5280m6_2u            (slate/blue-grey curved handles + Inspur styling + split PSUs)
       - lenovo_thinksystem_sr650_2u   (matte black + Lenovo crimson slash accent + 8x bays)
  2. Generic Compute / Storage / Blade Chassis (6 registry draft entries, dimensionStatus="generic_standard"):
       - rack__1u__6   (1U server, 4x bays)
       - rack__2u__3   (2U server, 8x bays)
       - rack__4u_gpu  (4U GPU server w/ high-airflow front mesh + 8x NVMe bays + 4x PSU)
       - rack__8u      (8U blade chassis w/ BLADE_SLOT_01..08_ANCHOR + HMI + 4x PSU)
       - rack__2u__4   (2U storage w/ 12x LFF bays + CTRL_A/B + 2x PSU)
       - rack__4u__2   (4U high-density storage w/ 24x LFF bays + CTRL_A/B + 2x PSU)
  3. Compute FRUs (5, mountReference="anchor_origin", <= 60 KiB each, <= 1,500 tris, LOD0 only):
       - fru_drive_caddy_sff   (2.5" SFF caddy w/ STATUS_LED_DISK)
       - fru_drive_caddy_lff   (3.5" LFF caddy w/ STATUS_LED_DISK)
       - fru_drive_caddy_blank (universal airflow drive blank)
       - fru_blade_compute     (vertical compute blade w/ dual ejector levers + KVM + LEDs)
       - fru_server_psu        (CRPS hot-swap server PSU w/ POWER_INLET_1_ANCHOR + STATUS_LED_PWR)

Design & budget notes:
  - Self-contained: generates compact 512px (hosts) / 256px (FRUs) WebP-friendly PBR textures via
    Blender's bundled numpy (never touches common.py, assets/catalog/*, src/*, or backend/*).
  - Compact output: target <= 4.5 MB total across all 16 assets (LOD0/1/2 + WebP thumbs).
  - NEVER calls bpy.ops.wm.read_factory_settings().
  - Uses Cycles CPU for all WebP thumbnail/preview renders.

Usage:
  "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background ^
      --python scripts/blender/build_compute_phase5.py -- [--only k1,k2] [--skip-thumbs] [--validate-blend] [--preview-dir <dir>]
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

TEX_CACHE_DIR = C.SRC_BLEND_DIR / "_compute_phase5_tex"
BLEND_OUT_DIR = C.SRC_BLEND_DIR / "compute"

_IMG_CACHE: dict[str, bpy.types.Image] = {}


# ---------------------------------------------------------------------------
# Color & Procedural PBR Texture Helpers (strictly inside luma [#1B222C, #DCE2E8])
# ---------------------------------------------------------------------------

def _srgb_to_lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb(r: int, g: int, b: int) -> tuple[float, float, float, float]:
    return (_srgb_to_lin(r / 255.0), _srgb_to_lin(g / 255.0), _srgb_to_lin(b / 255.0), 1.0)


def _save_np_image(name: str, arr_rgba: np.ndarray, colorspace: str = "sRGB",
                   out_path: Path | None = None) -> bpy.types.Image:
    h, w, _ = arr_rgba.shape
    img = bpy.data.images.new(name, width=w, height=h, alpha=False, float_buffer=False)
    img.colorspace_settings.name = colorspace
    flat = np.flipud(arr_rgba).astype(np.float32).ravel()
    img.pixels.foreach_set(flat)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.filepath_raw = str(out_path)
        img.file_format = "PNG"
        img.save()
    img.pack()
    return img


def _ensure_pbr_textures(prefix: str, rgb255: tuple[int, int, int], roughness: float,
                         metallic: float, size: int = 512, seed: int = 1,
                         brushed: bool = True) -> tuple[bpy.types.Image, bpy.types.Image, bpy.types.Image]:
    """Generate compact 512px (or 256px for FRUs) brushed-metal / matte-coat PBR maps."""
    TEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p_alb = TEX_CACHE_DIR / f"{prefix}_{size}_albedo.png"
    p_orm = TEX_CACHE_DIR / f"{prefix}_{size}_orm.png"
    p_nrm = TEX_CACHE_DIR / f"{prefix}_nrm64.png"

    ca = _IMG_CACHE.get(f"{prefix}_{size}_a")
    co = _IMG_CACHE.get(f"{prefix}_{size}_o")
    cn = _IMG_CACHE.get(f"{prefix}_n")
    if ca and co and cn:
        if ca.name in bpy.data.images and co.name in bpy.data.images and cn.name in bpy.data.images:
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
            row_n = rng.normal(0.0, 0.016, size=(size, 1))
            fine = rng.normal(0.0, 0.006, size=(size, size))
            n = np.clip(row_n + fine, -0.045, 0.045)
        else:
            n = np.clip(rng.normal(0.0, 0.010, size=(size, size)), -0.035, 0.035)

        base = np.array(rgb255, dtype=np.float32) / 255.0
        alb = np.ones((size, size, 4), dtype=np.float32)
        for ch in range(3):
            alb[:, :, ch] = np.clip(base[ch] * (1.0 + n), 34 / 255.0, 222 / 255.0)
        img_a = _save_np_image(f"IMG_{prefix}_{size}_ALB", alb, "sRGB", p_alb)

        orm = np.ones((size, size, 4), dtype=np.float32)
        orm[:, :, 0] = np.clip(0.95 + n * 0.4, 0.88, 1.0)
        orm[:, :, 1] = np.clip(roughness - n * 0.4, 0.26, 0.86)
        orm[:, :, 2] = np.clip(metallic, 0.0, 1.0)
        img_o = _save_np_image(f"IMG_{prefix}_{size}_ORM", orm, "Non-Color", p_orm)

        nrm = np.empty((64, 64, 4), dtype=np.float32)
        nrm[:, :, 0] = 0.5
        nrm[:, :, 1] = 0.5
        nrm[:, :, 2] = 1.0
        nrm[:, :, 3] = 1.0
        img_n = _save_np_image(f"IMG_{prefix}_NRM", nrm, "Non-Color", p_nrm)

    _IMG_CACHE[f"{prefix}_{size}_a"] = img_a
    _IMG_CACHE[f"{prefix}_{size}_o"] = img_o
    _IMG_CACHE[f"{prefix}_n"] = img_n
    return img_a, img_o, img_n


def make_pbr_mat(name: str, prefix: str, rgb255: tuple[int, int, int],
                 roughness: float = 0.44, metallic: float = 0.52,
                 size: int = 512, seed: int = 1, brushed: bool = True) -> bpy.types.Material:
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    img_a, img_o, img_n = _ensure_pbr_textures(prefix, rgb255, roughness, metallic,
                                               size=size, seed=seed, brushed=brushed)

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


def clear_scene_all() -> None:
    _IMG_CACHE.clear()
    C.clear_scene()


# ---------------------------------------------------------------------------
# Compact Low-Poly Geometry Helpers (glTF +Y up, +Z front)
# ---------------------------------------------------------------------------

def _nominal_h(height_u: int) -> float:
    return round(height_u * C.U_M - 0.0009, 5)


def _bm_box(bm: bmesh.types.BMesh, gw: float, gh: float, gd: float,
            gx: float, gy: float, gz: float) -> None:
    C.add_box_to_bm(bm, gw, gh, gd, gx, gy, gz)


def _bm_cyl(bm: bmesh.types.BMesh, radius: float, length: float,
            gx: float, gy: float, gz: float, axis: str = "Z", segs: int = 10) -> None:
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
               uv_scale: float = 2.2) -> bpy.types.Object | None:
    if len(bm.verts) == 0:
        bm.free()
        return None
    return C._finalize_bm_obj(name, bm, mat, parent, bevel_w=bevel, bevel_segs=bevel_segs,
                              weighted_normal=(bevel_segs >= 2), uv_scale=uv_scale)


def _add_recessed_bay(bm_frame: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                      bm_trim: bmesh.types.BMesh | None, bm_accent: bmesh.types.BMesh | None,
                      cx: float, cy: float, gz_front: float, bw: float, bh: float,
                      depth: float = 0.008, latch_side: str = "left",
                      vertical: bool = False) -> None:
    """Compact recessed drive/module bay visual: dark cavity back + thin rim + latch detail."""
    # Recessed dark backplate sitting just in front of solid body wall (low tri count, clean contrast)
    _bm_box(bm_dark, bw - 0.0024, bh - 0.0024, 0.003, cx, cy, gz_front - depth * 0.25)
    # Four perimeter divider rails protruding slightly forward
    rim_t = 0.0016
    _bm_box(bm_frame, bw, rim_t, depth, cx, cy + bh * 0.5 - rim_t * 0.5, gz_front)
    _bm_box(bm_frame, bw, rim_t, depth, cx, cy - bh * 0.5 + rim_t * 0.5, gz_front)
    _bm_box(bm_frame, rim_t, bh - rim_t * 2, depth, cx - bw * 0.5 + rim_t * 0.5, cy, gz_front)
    _bm_box(bm_frame, rim_t, bh - rim_t * 2, depth, cx + bw * 0.5 - rim_t * 0.5, cy, gz_front)
    if bm_trim is not None:
        if vertical:
            _bm_box(bm_trim, bw * 0.56, bh * 0.62, 0.0025, cx, cy + bh * 0.06, gz_front + 0.0020)
            if bm_accent is not None:
                _bm_box(bm_accent, bw * 0.44, bh * 0.14, 0.0035, cx, cy - bh * 0.30, gz_front + 0.0032)
        else:
            sx = -1.0 if latch_side == "left" else 1.0
            # Vent bar across caddy front
            _bm_box(bm_trim, bw * 0.60, bh * 0.46, 0.0025, cx - sx * bw * 0.10, cy, gz_front + 0.0020)
            # Release latch tab
            if bm_accent is not None:
                _bm_box(bm_accent, bw * 0.16, bh * 0.58, 0.0040, cx + sx * bw * 0.34, cy, gz_front + 0.0032)


def _add_rear_psu_bay(bm_frame: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                      bm_accent: bmesh.types.BMesh,
                      cx: float, cy: float, gz_rear: float, pw: float, ph: float) -> None:
    """Recessed rear hot-swap PSU bay with C14 socket cavity, pull handle & release latch."""
    # Rear faces -Z
    _bm_box(bm_dark, pw - 0.003, ph - 0.003, 0.004, cx, cy, gz_rear + 0.002)
    rim = 0.0022
    _bm_box(bm_frame, pw, rim, 0.007, cx, cy + ph * 0.5 - rim * 0.5, gz_rear - 0.001)
    _bm_box(bm_frame, pw, rim, 0.007, cx, cy - ph * 0.5 + rim * 0.5, gz_rear - 0.001)
    _bm_box(bm_frame, rim, ph - rim * 2, 0.007, cx - pw * 0.5 + rim * 0.5, cy, gz_rear - 0.001)
    _bm_box(bm_frame, rim, ph - rim * 2, 0.007, cx + pw * 0.5 - rim * 0.5, cy, gz_rear - 0.001)
    # C14 shroud + wire bail handle + release tab
    _bm_box(bm_frame, 0.028, 0.020, 0.006, cx - pw * 0.18, cy, gz_rear - 0.0035)
    _bm_box(bm_dark, 0.022, 0.014, 0.004, cx - pw * 0.18, cy, gz_rear - 0.0052)
    _bm_box(bm_frame, pw * 0.34, 0.004, 0.010, cx + pw * 0.22, cy - ph * 0.18, gz_rear - 0.006)
    _bm_box(bm_accent, 0.009, ph * 0.54, 0.007, cx + pw * 0.38, cy, gz_rear - 0.004)


def _add_rear_pcie_cage(bm_frame: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                        cx: float, cy: float, gz_rear: float, w: float, h: float, slots: int = 3) -> None:
    """Compact rear PCIe riser expansion cage with horizontal bracket bars."""
    _bm_box(bm_dark, w, h, 0.004, cx, cy, gz_rear + 0.002)
    step = h / max(slots, 1)
    for i in range(slots + 1):
        sy = cy - h * 0.5 + i * step
        _bm_box(bm_frame, w + 0.002, 0.0022, 0.006, cx, sy, gz_rear - 0.001)
    for sx in (-1, 1):
        _bm_box(bm_frame, 0.0024, h, 0.006, cx + sx * w * 0.5, cy, gz_rear - 0.001)


def _add_rear_mgmt_block(bm_frame: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                         cx: float, cy: float, gz_rear: float, root: bpy.types.Object) -> None:
    """Dedicated BMC/iDRAC/iLO/iBMC management RJ45 + dual USB + VGA block + anchor."""
    _bm_box(bm_frame, 0.058, 0.028, 0.005, cx, cy, gz_rear - 0.0015)
    # RJ45 MGMT cavity
    _bm_box(bm_dark, 0.014, 0.012, 0.004, cx - 0.016, cy + 0.003, gz_rear - 0.0032)
    # Dual USB
    _bm_box(bm_dark, 0.014, 0.006, 0.004, cx + 0.004, cy + 0.006, gz_rear - 0.0032)
    _bm_box(bm_dark, 0.014, 0.006, 0.004, cx + 0.004, cy - 0.004, gz_rear - 0.0032)
    # VGA shell
    _bm_box(bm_dark, 0.018, 0.010, 0.004, cx + 0.022, cy, gz_rear - 0.0032)
    C.add_anchor(
        "PORT_ANCHOR_REAR_MGMT_1", cx - 0.016, cy + 0.003, gz_rear - 0.004, root,
        extras={
            "component_type": "port_anchor",
            "slot": 0,
            "subslot": 0,
            "port_index": 1,
            "media": "mgmt_rj45",
            "connection_face": "rear",
            "plug_insert_depth_m": 0.008,
        },
        facing="-Z",
    )


def _add_drive_bay_anchor(root: bpy.types.Object, idx: int, gx: float, gy: float, gz: float,
                          bw: float, bh: float, bd: float, fru_kind: str = "sff",
                          orientation: str = "horizontal") -> None:
    default_fru = "fru_drive_caddy_sff" if fru_kind == "sff" else "fru_drive_caddy_lff"
    accepted = (["drive_caddy_sff", "drive_caddy_blank"] if fru_kind == "sff"
                else ["drive_caddy_lff", "drive_caddy_blank"])
    C.add_anchor(
        f"DRIVE_BAY_{idx:02d}_ANCHOR", gx, gy, gz, root,
        extras={
            "component_type": "slot_anchor",
            "slot_id": f"DRIVE_BAY_{idx:02d}",
            "slot_number": idx,
            "slot_kind": "drive_bay",
            "orientation": orientation,
            "connection_face": "front",
            "slot_dims_m": [round(bw, 4), round(bh, 4), round(bd, 4)],
            "accepted_fru_types": accepted,
            "default_fru_key": default_fru,
        },
        facing="+Z",
    )


def _add_psu_and_inlet_anchors(root: bpy.types.Object, idx: int, gx: float, gy: float, gz_rear: float,
                               pw: float, ph: float, pd: float, mat_led: bpy.types.Material) -> None:
    feed = "A" if idx % 2 == 1 else "B"
    C.add_anchor(
        f"PSU_{idx}_ANCHOR", gx, gy, gz_rear, root,
        extras={
            "component_type": "slot_anchor",
            "slot_id": f"PSU_{idx}",
            "slot_number": idx,
            "slot_kind": "psu",
            "orientation": "horizontal",
            "connection_face": "rear",
            "slot_dims_m": [round(pw, 4), round(ph, 4), round(pd, 4)],
            "accepted_fru_types": ["server_psu"],
            "default_fru_key": "fru_server_psu",
        },
        facing="-Z",
    )
    C.add_anchor(
        f"POWER_INLET_PSU{idx}_ANCHOR", gx - pw * 0.18, gy, gz_rear - 0.005, root,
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
        f"STATUS_LED_PWR_PSU{idx}", gx + pw * 0.24, gy + ph * 0.24, gz_rear - 0.003,
        0.005, 0.004, 0.003, mat_led, root,
        {
            "component_type": "status_led",
            "led_channel": "power",
            "module_id": f"PSU_{idx}",
            "connection_face": "rear",
        },
    )


def _add_rear_pcie_and_ocp_anchors(root: bpy.types.Object, gz_rear: float,
                                   risers: list[tuple[int, float, float, float, float]],
                                   ocp_pos: tuple[float, float, float, float] | None = None) -> None:
    for idx, rx, ry, rw, rh in risers:
        C.add_anchor(
            f"PCIE_RISER_{idx}_ANCHOR", rx, ry, gz_rear, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": f"PCIE_RISER_{idx}",
                "slot_number": idx,
                "slot_kind": "pcie",
                "orientation": "horizontal",
                "connection_face": "rear",
                "slot_dims_m": [round(rw, 4), round(rh, 4), 0.190],
                "accepted_fru_types": [],
            },
            facing="-Z",
        )
    if ocp_pos is not None:
        ox, oy, ow, oh = ocp_pos
        C.add_anchor(
            "OCP_NIC_ANCHOR", ox, oy, gz_rear, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": "OCP_NIC",
                "slot_number": 1,
                "slot_kind": "ocp_nic",
                "orientation": "horizontal",
                "connection_face": "rear",
                "slot_dims_m": [round(ow, 4), round(oh, 4), 0.115],
                "accepted_fru_types": [],
            },
            facing="-Z",
        )


def _add_standard_rack_ears(bm_ear: bmesh.types.BMesh, bm_dark: bmesh.types.BMesh,
                            height_u: int, h: float, body_w: float, fz_ear: float,
                            ear_depth: float = 0.006, handle_style: str = "straight",
                            handle_protrude: float = 0.016) -> None:
    """19-inch rack ears reaching EXACT 0.4826m outer width and strictly within [-h/2, +h/2]."""
    ear_w = (C.EAR_OUTER_W - body_w) * 0.5
    ear_h = h - 0.0012
    for s in (-1, 1):
        ex = s * (body_w * 0.5 + ear_w * 0.5)
        # Main ear flange
        _bm_box(bm_ear, ear_w, ear_h, ear_depth, ex, 0.0, fz_ear)
        # Side return bracket along chassis flank
        _bm_box(bm_ear, 0.0024, ear_h - 0.004, 0.055, s * (body_w * 0.5 + 0.0012), 0.0, fz_ear - 0.028)
        # Mounting screw holes (compact octagonal caps)
        for u in range(height_u):
            uy = (u - (height_u - 1) * 0.5) * C.U_M
            if abs(uy) + 0.012 > ear_h * 0.49:
                continue
            for dy in (-0.011, 0.011):
                _bm_box(bm_dark, 0.0055, 0.0042, ear_depth + 0.0012,
                        s * (C.HOLE_SPACING_X * 0.5), uy + dy, fz_ear + 0.0004)
        # Distinct grab handle geometry per vendor/form
        hx = s * (body_w * 0.5 + ear_w * 0.46)
        hh = min(ear_h - 0.008, max(0.028, ear_h * 0.78))
        if handle_style == "dell_angled":
            # Sculpted outer shoulder ear with stepped lip & thumbscrew knob
            _bm_box(bm_ear, ear_w * 0.85, ear_h * 0.92, handle_protrude, ex, 0.0, fz_ear + handle_protrude * 0.5)
            _bm_box(bm_dark, ear_w * 0.45, ear_h * 0.62, handle_protrude * 0.55,
                    ex + s * 0.002, 0.0, fz_ear + handle_protrude * 0.65)
        elif handle_style == "hpe_thumb":
            # HPE charcoal vertical thumb-release corner ears with central grip notch
            _bm_box(bm_dark, ear_w * 0.92, ear_h * 0.94, handle_protrude, ex, 0.0, fz_ear + handle_protrude * 0.5)
            _bm_box(bm_ear, ear_w * 0.34, ear_h * 0.50, 0.004, ex - s * 0.003, 0.0, fz_ear + handle_protrude + 0.001)
        elif handle_style == "huawei_bevel":
            # Huawei metallic chamfered ear pillar with twin horizontal ribs
            _bm_box(bm_ear, ear_w * 0.90, ear_h * 0.94, handle_protrude, ex, 0.0, fz_ear + handle_protrude * 0.5)
            for ry in (-ear_h * 0.24, ear_h * 0.24):
                _bm_box(bm_dark, ear_w * 0.62, 0.006, 0.004, ex, ry, fz_ear + handle_protrude + 0.001)
        elif handle_style == "inspur_curved":
            # Inspur slate-blue-grey tall stand-off bar handles
            _bm_box(bm_ear, 0.0075, hh, 0.006, hx, 0.0, fz_ear + handle_protrude)
            for ty in (-hh * 0.44, hh * 0.44):
                _bm_box(bm_ear, 0.0075, 0.008, handle_protrude, hx, ty, fz_ear + handle_protrude * 0.5)
            _bm_box(bm_dark, 0.005, hh * 0.60, 0.004, hx, 0.0, fz_ear + handle_protrude + 0.002)
        elif handle_style == "lenovo_stealth":
            # Lenovo matte black low-profile recessed release latch ears
            _bm_box(bm_dark, ear_w * 0.88, ear_h * 0.92, handle_protrude * 0.85, ex, 0.0, fz_ear + handle_protrude * 0.42)
            _bm_box(bm_ear, ear_w * 0.50, ear_h * 0.26, 0.005, ex, -ear_h * 0.24, fz_ear + handle_protrude * 0.85)
        else:
            # Standard D-loop industrial grab handles
            _bm_box(bm_ear, 0.006, hh, 0.005, hx, 0.0, fz_ear + handle_protrude)
            for ty in (-hh * 0.45, hh * 0.45):
                _bm_box(bm_ear, 0.006, 0.007, handle_protrude, hx, ty, fz_ear + handle_protrude * 0.5)


def _center_and_validate_host(root: bpy.types.Object, expected_h: float, asset_key: str) -> tuple[list[float], list[float], list[float]]:
    """Center X/Y/Z strictly at origin for center_full_depth and verify height/width tolerances."""
    bpy.context.view_layer.update()
    mn, mx, dims = C.compute_gltf_bbox(root)
    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5
    if abs(cx) > 0.0002 or abs(cy) > 0.0002 or abs(cz) > 0.0002:
        # glTF (gx, gy, gz) -> Blender (gx, -gz, gy)
        shift_bl = Vector((-cx, cz, -cy))
        for child in root.children:
            child.location += shift_bl
        bpy.context.view_layer.update()
        mn, mx, dims = C.compute_gltf_bbox(root)
    if abs(dims[1] - expected_h) > 0.0009:
        raise ValueError(f"{asset_key}: bbox height {dims[1]:.5f} != expected {expected_h:.5f}")
    if dims[0] > 0.4832:
        raise ValueError(f"{asset_key}: bbox width {dims[0]:.5f} > 0.4826m")
    return mn, mx, dims


# ---------------------------------------------------------------------------
# Export + Cycles CPU WebP Thumbnail + LOD1/LOD2 Pipeline
# ---------------------------------------------------------------------------

def _export_glb_compact(rel_name: str, quality: int = 74) -> tuple[Path, Path]:
    """Export uncompressed glTF 2.0 GLB with compact embedded WebP textures to both build & public."""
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
    return paths[0], paths[1]


def _count_scene_tris() -> int:
    total = 0
    for o in bpy.data.objects:
        if o.type == "MESH":
            for p in o.data.polygons:
                total += max(1, len(p.vertices) - 2)
    return total


def _finalize_host_asset(
    asset_key: str,
    root: bpy.types.Object,
    height_u: int,
    extras_base: dict[str, Any],
    lod1_body_rgba: tuple[float, float, float, float],
    lod1_accent_rgba: tuple[float, float, float, float],
    skip_thumbs: bool = False,
    preview_dir: Path | None = None,
) -> dict[str, Any]:
    expected_h = _nominal_h(height_u)
    C.batch_apply_all_modifiers_and_transforms(root)
    mn, mx, exact_dims = _center_and_validate_host(root, expected_h, asset_key)

    w, h, d = exact_dims
    fz_front = mx[2]
    fz_rear = mn[2]
    focus_zones = {
        "leds": {"center": [round(w * 0.36, 4), round(h * 0.12, 4), round(fz_front, 4)], "face": "front", "distanceM": 0.22},
        "ports": {"center": [0.0, 0.0, round(fz_front, 4)], "face": "front", "distanceM": round(max(0.32, h * 2.2), 4)},
        "uplinks": {"center": [round(w * 0.10, 4), 0.0, round(fz_rear, 4)], "face": "rear", "distanceM": 0.28},
        "psu": {"center": [round(-w * 0.26, 4), 0.0, round(fz_rear, 4)], "face": "rear", "distanceM": 0.26},
    }
    scene_extras = dict(extras_base)
    scene_extras.update({
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": exact_dims,
        "mountReference": "center_full_depth",
        "railFaceZ": C.RAIL_FACE_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "focusZones": focus_zones,
        "rackvisionSilkscreen": [round(-w * 0.30, 4), round(h * 0.34, 4), round(fz_front, 4), 0.11, 0.012],
    })
    C.set_scene_extras(scene_extras)
    C.save_blend(f"compute/{asset_key}.blend")

    _, pub_lod0 = _export_glb_compact(f"{asset_key}.glb", quality=74)
    tris = _count_scene_tris()
    size_lod0 = pub_lod0.stat().st_size

    cx = (mn[0] + mx[0]) * 0.5
    cy = (mn[1] + mx[1]) * 0.5
    cz = (mn[2] + mx[2]) * 0.5

    # Cycles CPU WebP thumbnails (front, rear, 512x512 hero thumb)
    thumb_bytes = 0
    if not skip_thumbs:
        C.THUMB_DIR.mkdir(parents=True, exist_ok=True)
        span = max(w, h, d)
        ortho_w = 512
        ortho_h = max(128, int(ortho_w * min(1.0, max(0.24, h / max(w, 0.01)))))

        C.setup_studio_render(ortho_w, ortho_h, samples=8, transparent=True)
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 76
        C.add_three_point_lights((cx, cy, cz), max(0.65, span))
        pf = C.render_view(C.THUMB_DIR / f"{asset_key}_front.webp",
                           (cx, cy, cz + d * 1.8 + 0.8), (cx, cy, cz), ortho_scale=w * 1.08)
        pr = C.render_view(C.THUMB_DIR / f"{asset_key}_rear.webp",
                           (cx, cy, cz - d * 1.8 - 0.8), (cx, cy, cz), ortho_scale=w * 1.08)

        C.setup_studio_render(512, 512, samples=10, transparent=False, bg_rgb=(0.11, 0.14, 0.18))
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 75
        C.add_three_point_lights((cx, cy, cz), max(0.75, span))
        dist = max(1.32, span * 1.92)
        pt = C.render_view(C.THUMB_DIR / f"{asset_key}_thumb.webp",
                           (cx + dist * 0.52, cy + dist * 0.34, cz + dist * 0.78), (cx, cy, cz), lens=45.0)
        thumb_bytes = pf.stat().st_size + pr.stat().st_size + pt.stat().st_size

        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            (preview_dir / f"{asset_key}_thumb.webp").write_bytes(pt.read_bytes())

    # LOD1 (2 solid mats, exact bbox) and LOD2 (1 solid mat, exact bbox)
    dims_t = (w, h, d)
    sub_boxes = [
        ((w * 0.86, h * 0.16, 0.008), (cx, cy + h * 0.32, mx[2] - 0.004), lod1_accent_rgba),
        ((w * 0.82, h * 0.42, 0.006), (cx, cy - h * 0.08, mx[2] - 0.003), lod1_accent_rgba),
    ]
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD1", dims_t, (cx, cy, cz),
                           lod1_body_rgba, scene_extras, sub_boxes=sub_boxes)
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD2", dims_t, (cx, cy, cz),
                           lod1_body_rgba, scene_extras)

    size_lod1 = (C.PUBLIC_GLB_DIR / "lod1" / f"{asset_key}.glb").stat().st_size
    size_lod2 = (C.PUBLIC_GLB_DIR / "lod2" / f"{asset_key}.glb").stat().st_size
    total_kb = round((size_lod0 + size_lod1 + size_lod2 + thumb_bytes) / 1024.0, 1)
    return {
        "key": asset_key,
        "kind": "host",
        "dims": [round(x, 4) for x in exact_dims],
        "tris": tris,
        "lod0_kb": round(size_lod0 / 1024.0, 1),
        "lod1_kb": round(size_lod1 / 1024.0, 1),
        "lod2_kb": round(size_lod2 / 1024.0, 1),
        "thumb_kb": round(thumb_bytes / 1024.0, 1),
        "total_kb": total_kb,
    }


def _finalize_fru_asset(
    asset_key: str,
    root: bpy.types.Object,
    extras_base: dict[str, Any],
    preview_dir: Path | None = None,
) -> dict[str, Any]:
    C.batch_apply_all_modifiers_and_transforms(root)
    bpy.context.view_layer.update()
    mn, mx, exact_dims = C.compute_gltf_bbox(root)

    # Validate anchor_origin contract strictly
    if mn[0] > 0.001 or mx[0] < -0.001 or mn[1] > 0.001 or mx[1] < -0.001:
        raise ValueError(f"{asset_key}: origin (0,0) outside FRU XY {mn}..{mx}")
    if mx[2] < -0.001 or mx[2] > 0.058 or mn[2] >= 0.0:
        raise ValueError(f"{asset_key}: anchor_origin Z bounds invalid: [{mn[2]}, {mx[2]}]")

    scene_extras = dict(extras_base)
    scene_extras.update({
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "lodTier": "LOD0",
        "heightU": 0,
        "widthClass": "module",
        "dimensionsM": exact_dims,
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "generic_standard",
    })
    C.set_scene_extras(scene_extras)
    C.save_blend(f"compute/{asset_key}.blend")

    _, pub_lod0 = _export_glb_compact(f"{asset_key}.glb", quality=72)
    tris = _count_scene_tris()
    size_lod0 = pub_lod0.stat().st_size

    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
        cx = (mn[0] + mx[0]) * 0.5
        cy = (mn[1] + mx[1]) * 0.5
        cz = (mn[2] + mx[2]) * 0.5
        span = max(exact_dims)
        C.setup_studio_render(512, 512, samples=8, transparent=False, bg_rgb=(0.12, 0.15, 0.19))
        bpy.context.scene.render.image_settings.file_format = "WEBP"
        bpy.context.scene.render.image_settings.quality = 76
        C.add_three_point_lights((cx, cy, cz), max(0.25, span * 1.4))
        dist = max(0.32, span * 2.15)
        C.render_view(preview_dir / f"{asset_key}_thumb.webp",
                      (cx + dist * 0.52, cy + dist * 0.34, cz + dist * 0.78), (cx, cy, cz), lens=46.0)

    return {
        "key": asset_key,
        "kind": "fru",
        "dims": [round(x, 4) for x in exact_dims],
        "tris": tris,
        "lod0_kb": round(size_lod0 / 1024.0, 1),
        "lod1_kb": 0.0,
        "lod2_kb": 0.0,
        "thumb_kb": 0.0,
        "total_kb": round(size_lod0 / 1024.0, 1),
    }


# ---------------------------------------------------------------------------
# 1. FIVE INDEPENDENT VENDOR 2U SERVERS (DISTINCT INDUSTRIAL DESIGNS)
# ---------------------------------------------------------------------------

def build_dell_r750(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """Dell PowerEdge R750 (2U): iconic silver/black honeycomb-ribbed bezel + Dell blue accent."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)  # 0.0880m
    body_w = 0.440
    body_d = 0.740
    fz = body_d * 0.5
    rz = -body_d * 0.5

    # <= 5 static mats + 1 LED mat
    mat_body = make_pbr_mat("MAT_DELL_BODY", "dell_silver_steel", (152, 160, 170), roughness=0.40, metallic=0.68, seed=11)
    mat_bezel = C.make_solid_pbr("MAT_DELL_BEZEL", _rgb(44, 50, 58), metallic=0.25, roughness=0.48)
    mat_silver = C.make_solid_pbr("MAT_DELL_HONEYCOMB", _rgb(186, 194, 202), metallic=0.72, roughness=0.34)
    mat_blue = C.make_solid_pbr("MAT_DELL_BLUE", _rgb(26, 128, 212), metallic=0.22, roughness=0.32)
    mat_scr = C.make_solid_pbr("MAT_DELL_OLED", _rgb(24, 54, 78), metallic=0.12, roughness=0.26,
                               emissive=(0.06, 0.34, 0.56), emissive_strength=0.60)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_silv = bmesh.new()
    bm_blue = bmesh.new()

    # Main brushed steel chassis + stepped top/bottom bezel frame
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.018, 0.0, 0.0, -0.009)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.014, 0.0, 0.0, fz - 0.007)

    # Signature Dell honeycomb-style diagonal/stepped silver front grille surround & bays
    # Top/bottom brushed silver bezel lips
    _bm_box(bm_silv, body_w - 0.012, 0.0065, 0.009, 0.0, h * 0.5 - 0.004, fz + 0.003)
    _bm_box(bm_silv, body_w - 0.012, 0.0065, 0.009, 0.0, -h * 0.5 + 0.004, fz + 0.003)
    # Iconic center oval emblem pill + Dell blue horizontal accent stripe on left control ear
    _bm_box(bm_silv, 0.056, 0.020, 0.005, 0.0, 0.0, fz + 0.008)
    _bm_box(bm_blue, 0.044, 0.006, 0.004, 0.0, 0.0, fz + 0.010)
    # Left & right angled Dell Quick-Sync control ears with blue trim bars
    _add_standard_rack_ears(bm_silv, bm_dark, 2, h, body_w, fz - 0.004, handle_style="dell_angled", handle_protrude=0.017)
    _bm_box(bm_blue, 0.006, h * 0.62, 0.004, -body_w * 0.5 - 0.009, 0.0, fz + 0.015)
    _bm_box(bm_blue, 0.006, h * 0.62, 0.004, body_w * 0.5 + 0.009, 0.0, fz + 0.015)

    # 8x front drive bays (2 rows x 4 cols) with silver hex-ribbed divider rails
    bay_area_w = 0.376
    bw = bay_area_w / 4.0 - 0.005
    bh = (h - 0.018) / 2.0 - 0.003
    idx = 1
    for row in (1, 0):
        by = (row - 0.5) * (bh + 0.004)
        for col in range(4):
            bx = -bay_area_w * 0.5 + (col + 0.5) * (bay_area_w / 4.0) - 0.014
            _add_recessed_bay(bm_silv, bm_dark, bm_body, bm_blue, bx, by, fz + 0.002, bw, bh,
                              depth=0.007, latch_side="left")
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    # Right front diagnostic pod (mini LCD + power/ID buttons + USB)
    pod_x = body_w * 0.5 - 0.017
    C.add_quad_label("HMI_SCREEN_MAIN", 0.022, 0.016, pod_x, 0.016, fz + 0.006, mat_scr, parent=root, facing="+Z")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.024, 0.008, pod_x, -0.026, fz + 0.006, mat_blue, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", pod_x - 0.004, -0.004, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_ID", pod_x + 0.005, -0.004, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "id", "module_id": "SYS", "connection_face": "front"})

    # Rear layout (Dell signature: Dual PSUs stacked/side-by-side on left, center PCIe risers, right OCP+iDRAC)
    _add_rear_psu_bay(bm_silv, bm_dark, bm_blue, -0.172, 0.0, rz, 0.076, 0.042)
    _add_rear_psu_bay(bm_silv, bm_dark, bm_blue, -0.092, 0.0, rz, 0.076, 0.042)
    _add_psu_and_inlet_anchors(root, 1, -0.172, 0.0, rz, 0.076, 0.042, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.092, 0.0, rz, 0.076, 0.042, 0.210, mat_led)

    _add_rear_pcie_cage(bm_silv, bm_dark, 0.032, 0.004, rz, 0.130, 0.068, slots=3)
    _add_rear_pcie_cage(bm_silv, bm_dark, 0.160, 0.016, rz, 0.098, 0.042, slots=2)
    _add_rear_mgmt_block(bm_silv, bm_dark, 0.160, -0.022, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, 0.032, 0.004, 0.130, 0.068), (2, 0.160, 0.016, 0.098, 0.042)],
        ocp_pos=(0.032, -0.032, 0.076, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_bezel, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_SILVER", bm_silv, mat_silver, root, bevel=0.0008, bevel_segs=1)
    _finish_bm("GEO_ACCENT_BLUE", bm_blue, mat_blue, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "dell_poweredge_r750_2u", root, 2,
        {"vendor": "dell", "family": "PowerEdge R750", "category": "server", "dimensionStatus": "pending_verification"},
        _rgb(138, 146, 156), _rgb(26, 128, 212), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_hpe_dl380(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """HPE ProLiant DL380 (2U): charcoal chassis + HPE emerald green trim + 24x SFF vertical bays."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.442
    body_d = 0.720
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_HPE_CHARCOAL", "hpe_charcoal", (56, 62, 70), roughness=0.48, metallic=0.46, seed=22)
    mat_dark = C.make_solid_pbr("MAT_HPE_DARK", _rgb(36, 42, 50), metallic=0.22, roughness=0.56)
    mat_metal = C.make_solid_pbr("MAT_HPE_STEEL", _rgb(142, 150, 158), metallic=0.68, roughness=0.36)
    mat_green = C.make_solid_pbr("MAT_HPE_GREEN", _rgb(22, 174, 128), metallic=0.20, roughness=0.32)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_metal = bmesh.new()
    bm_green = bmesh.new()

    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.016, 0.0, 0.0, -0.008)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.014, 0.0, 0.0, fz - 0.007)

    # Signature HPE green bottom accent bar & right ear vertical emerald accent
    _bm_box(bm_green, body_w - 0.010, 0.0045, 0.005, 0.0, -h * 0.5 + 0.003, fz + 0.005)
    _bm_box(bm_green, 0.005, h * 0.70, 0.005, body_w * 0.5 + 0.008, 0.0, fz + 0.014)
    _add_standard_rack_ears(bm_metal, bm_dark, 2, h, body_w, fz - 0.004, handle_style="hpe_thumb", handle_protrude=0.016)

    # 3 distinct 8-bay SFF drive cages = 24x vertical 2.5" SFF bays (DRIVE_BAY_01..24_ANCHOR)
    # Compact geometry: cage divider frames + 24 slim vertical caddy faces with green release dots
    cage_w = 0.122
    cage_gap = 0.008
    start_x = -0.194
    bay_h = h - 0.018
    idx = 1
    for cage in range(3):
        cx_cage = start_x + cage * (cage_w + cage_gap) + cage_w * 0.5
        # Cage outer frame
        _bm_box(bm_metal, cage_w + 0.004, 0.0026, 0.007, cx_cage, bay_h * 0.5 + 0.002, fz + 0.002)
        _bm_box(bm_metal, cage_w + 0.004, 0.0026, 0.007, cx_cage, -bay_h * 0.5 - 0.001, fz + 0.002)
        _bm_box(bm_dark, cage_w, bay_h, 0.003, cx_cage, 0.001, fz - 0.0005)
        slot_w = cage_w / 8.0
        for s in range(8):
            bx = cx_cage - cage_w * 0.5 + (s + 0.5) * slot_w
            # Lean vertical SFF caddy front bar + green release dot (only 2 boxes per bay -> stays ultra-low poly!)
            _bm_box(bm_body, slot_w - 0.0024, bay_h - 0.004, 0.004, bx, 0.001, fz + 0.0025)
            _bm_box(bm_green, slot_w * 0.45, 0.007, 0.004, bx, -bay_h * 0.34, fz + 0.0042)
            _add_drive_bay_anchor(root, idx, bx, 0.001, fz + 0.004, slot_w - 0.001, bay_h, 0.125,
                                  fru_kind="sff", orientation="vertical")
            idx += 1

    # Right front HPE iLO service strip + pull-out serial tag + badge
    px = body_w * 0.5 - 0.015
    _bm_box(bm_metal, 0.022, h - 0.014, 0.005, px, 0.001, fz + 0.002)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.020, 0.010, px, 0.026, fz + 0.0055, mat_green, parent=root, facing="+Z")
    C.add_led("STATUS_LED_HEALTH", px - 0.004, 0.006, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "health", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_UID", px + 0.005, 0.006, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "id", "module_id": "SYS", "connection_face": "front"})

    # Rear layout (HPE signature: Flex Slot PSUs on RIGHT side, triple PCIe risers across left/center)
    _add_rear_psu_bay(bm_metal, bm_dark, bm_green, 0.168, 0.0, rz, 0.072, 0.042)
    _add_rear_psu_bay(bm_metal, bm_dark, bm_green, 0.092, 0.0, rz, 0.072, 0.042)
    _add_psu_and_inlet_anchors(root, 1, 0.168, 0.0, rz, 0.072, 0.042, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, 0.092, 0.0, rz, 0.072, 0.042, 0.210, mat_led)

    _add_rear_pcie_cage(bm_metal, bm_dark, -0.150, 0.004, rz, 0.120, 0.068, slots=3)
    _add_rear_pcie_cage(bm_metal, bm_dark, -0.020, 0.016, rz, 0.120, 0.042, slots=2)
    _add_rear_mgmt_block(bm_metal, bm_dark, -0.020, -0.022, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, -0.150, 0.004, 0.120, 0.068), (2, -0.020, 0.016, 0.120, 0.042)],
        ocp_pos=(0.010, -0.030, 0.076, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_CAGE_STEEL", bm_metal, mat_metal, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT_GREEN", bm_green, mat_green, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "hpe_proliant_dl380_2u", root, 2,
        {"vendor": "hpe", "family": "ProLiant DL380", "category": "server", "dimensionStatus": "pending_verification"},
        _rgb(64, 70, 78), _rgb(22, 174, 128), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_huawei_2288h(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """Huawei FusionServer 2288H (2U): metallic titanium-grey + Huawei crimson red trim + 8x bays."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.442
    body_d = 0.760
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_HW_TITANIUM", "hw_titanium_grey", (134, 142, 152), roughness=0.42, metallic=0.64, seed=33)
    mat_dark = C.make_solid_pbr("MAT_HW_DARK", _rgb(42, 48, 56), metallic=0.28, roughness=0.50)
    mat_silv = C.make_solid_pbr("MAT_HW_SILVER", _rgb(176, 182, 190), metallic=0.70, roughness=0.34)
    mat_red = C.make_solid_pbr("MAT_HW_RED", _rgb(198, 34, 42), metallic=0.22, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_silv = bmesh.new()
    bm_red = bmesh.new()

    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.018, 0.0, 0.0, -0.009)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.016, 0.0, 0.0, fz - 0.008)

    # Signature Huawei brushed titanium top brow bar + thin crimson accent across upper bezel & ear triggers
    _bm_box(bm_silv, body_w - 0.004, 0.009, 0.008, 0.0, h * 0.5 - 0.005, fz + 0.002)
    _bm_box(bm_red, body_w * 0.42, 0.0032, 0.004, -body_w * 0.25, h * 0.5 - 0.005, fz + 0.006)
    _add_standard_rack_ears(bm_silv, bm_dark, 2, h, body_w, fz - 0.004, handle_style="huawei_bevel", handle_protrude=0.016)
    # Red ear latch accents on both left & right ears
    for s in (-1, 1):
        _bm_box(bm_red, 0.009, 0.012, 0.005, s * (body_w * 0.5 + 0.009), 0.0, fz + 0.014)

    # 8x front drive bays (2 rows x 4 cols) shifted slightly left for right iBMC telemetry panel
    area_w = 0.368
    bw = area_w / 4.0 - 0.005
    bh = (h - 0.022) / 2.0 - 0.003
    idx = 1
    for row in (1, 0):
        by = -0.004 + (row - 0.5) * (bh + 0.004)
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0) - 0.016
            _add_recessed_bay(bm_silv, bm_dark, bm_body, bm_red, bx, by, fz + 0.002, bw, bh,
                              depth=0.007, latch_side="right")
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    # Right vertical iBMC control strip
    px = body_w * 0.5 - 0.020
    _bm_box(bm_silv, 0.028, h - 0.014, 0.006, px, -0.002, fz + 0.003)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.024, 0.009, px, 0.026, fz + 0.007, mat_red, parent=root, facing="+Z")
    C.add_led("STATUS_LED_HEALTH", px - 0.006, 0.006, fz + 0.007, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "health", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_UID", px + 0.005, 0.006, fz + 0.007, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "id", "module_id": "SYS", "connection_face": "front"})

    # Rear layout: Dual Platinum PSUs stacked vertically on right-center + symmetric left/right PCIe risers
    _add_rear_psu_bay(bm_silv, bm_dark, bm_red, 0.165, 0.021, rz, 0.078, 0.036)
    _add_rear_psu_bay(bm_silv, bm_dark, bm_red, 0.165, -0.021, rz, 0.078, 0.036)
    _add_psu_and_inlet_anchors(root, 1, 0.165, 0.021, rz, 0.078, 0.036, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, 0.165, -0.021, rz, 0.078, 0.036, 0.210, mat_led)

    _add_rear_pcie_cage(bm_silv, bm_dark, -0.145, 0.004, rz, 0.124, 0.068, slots=3)
    _add_rear_pcie_cage(bm_silv, bm_dark, 0.005, 0.015, rz, 0.132, 0.044, slots=2)
    _add_rear_mgmt_block(bm_silv, bm_dark, 0.005, -0.022, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, -0.145, 0.004, 0.124, 0.068), (2, 0.005, 0.015, 0.132, 0.044)],
        ocp_pos=(0.078, -0.026, 0.074, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_SILVER", bm_silv, mat_silv, root, bevel=0.0008, bevel_segs=1)
    _finish_bm("GEO_ACCENT_RED", bm_red, mat_red, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "huawei_fusionserver_2288h_2u", root, 2,
        {"vendor": "huawei", "family": "FusionServer 2288H", "category": "server", "dimensionStatus": "pending_verification"},
        _rgb(138, 146, 156), _rgb(198, 34, 42), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_inspur_nf5280m6(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """Inspur NF5280M6 (2U): slate-steel + blue-grey stand-off handles + split left/right PSUs."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.440
    body_d = 0.770
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_INSPUR_SLATE", "inspur_slate", (74, 86, 102), roughness=0.44, metallic=0.58, seed=44)
    mat_dark = C.make_solid_pbr("MAT_INSPUR_DARK", _rgb(38, 44, 54), metallic=0.25, roughness=0.54)
    mat_handle = C.make_solid_pbr("MAT_INSPUR_BLUEGREY", _rgb(104, 126, 152), metallic=0.56, roughness=0.38)
    mat_cyan = C.make_solid_pbr("MAT_INSPUR_CYAN", _rgb(30, 146, 214), metallic=0.24, roughness=0.32)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_hdl = bmesh.new()
    bm_cyan = bmesh.new()

    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.018, 0.0, 0.0, -0.009)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.016, 0.0, 0.0, fz - 0.008)

    # Signature Inspur curved stand-off blue-grey handles + vertical cyan ear bars + top intake vent strip
    _add_standard_rack_ears(bm_hdl, bm_dark, 2, h, body_w, fz - 0.004, handle_style="inspur_curved", handle_protrude=0.019)
    for s in (-1, 1):
        _bm_box(bm_cyan, 0.004, h * 0.76, 0.005, s * (body_w * 0.5 - 0.004), 0.0, fz + 0.004)
    # Upper geometric cooling vent ribbon
    for k in range(14):
        vx = -0.175 + k * 0.027
        _bm_box(bm_hdl, 0.016, 0.006, 0.005, vx, h * 0.5 - 0.007, fz + 0.003)

    # 8x front drive bays (2 rows x 4 cols) below upper vent ribbon
    area_w = 0.376
    bw = area_w / 4.0 - 0.005
    bh = (h - 0.024) / 2.0 - 0.003
    idx = 1
    for row in (1, 0):
        by = -0.005 + (row - 0.5) * (bh + 0.004)
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0) - 0.010
            _add_recessed_bay(bm_hdl, bm_dark, bm_body, bm_cyan, bx, by, fz + 0.002, bw, bh,
                              depth=0.007, latch_side="left")
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    px = body_w * 0.5 - 0.016
    C.add_quad_label("BADGE_PLATE_BRAND", 0.020, 0.009, px, 0.024, fz + 0.006, mat_cyan, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", px - 0.004, 0.002, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_UID", px + 0.005, 0.002, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "id", "module_id": "SYS", "connection_face": "front"})

    # Rear layout (Inspur signature: split symmetric far-left PSU1 and far-right PSU2 with center PCIe bank!)
    _add_rear_psu_bay(bm_hdl, bm_dark, bm_cyan, -0.174, 0.0, rz, 0.074, 0.044)
    _add_rear_psu_bay(bm_hdl, bm_dark, bm_cyan, 0.174, 0.0, rz, 0.074, 0.044)
    _add_psu_and_inlet_anchors(root, 1, -0.174, 0.0, rz, 0.074, 0.044, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, 0.174, 0.0, rz, 0.074, 0.044, 0.210, mat_led)

    _add_rear_pcie_cage(bm_hdl, bm_dark, -0.056, 0.012, rz, 0.126, 0.050, slots=2)
    _add_rear_pcie_cage(bm_hdl, bm_dark, 0.072, 0.012, rz, 0.112, 0.050, slots=2)
    _add_rear_mgmt_block(bm_hdl, bm_dark, 0.008, -0.026, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, -0.056, 0.012, 0.126, 0.050), (2, 0.072, 0.012, 0.112, 0.050)],
        ocp_pos=(-0.078, -0.026, 0.076, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_HANDLES_BLUEGREY", bm_hdl, mat_handle, root, bevel=0.0008, bevel_segs=1)
    _finish_bm("GEO_ACCENT_CYAN", bm_cyan, mat_cyan, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "inspur_nf5280m6_2u", root, 2,
        {"vendor": "inspur", "family": "NF5280M6", "category": "server", "dimensionStatus": "pending_verification"},
        _rgb(76, 88, 104), _rgb(30, 146, 214), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_lenovo_sr650(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """Lenovo ThinkSystem SR650 (2U): matte obsidian black + Lenovo crimson slash accent + 8x bays."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.440
    body_d = 0.750
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_LENOVO_BLACK", "lenovo_matte_black", (44, 48, 56), roughness=0.54, metallic=0.38, seed=55, brushed=False)
    mat_dark = C.make_solid_pbr("MAT_LENOVO_DARK", _rgb(34, 38, 46), metallic=0.20, roughness=0.60)
    mat_steel = C.make_solid_pbr("MAT_LENOVO_TRIM", _rgb(108, 114, 124), metallic=0.64, roughness=0.38)
    mat_crimson = C.make_solid_pbr("MAT_LENOVO_CRIMSON", _rgb(206, 28, 38), metallic=0.20, roughness=0.32)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body = bmesh.new()
    bm_dark = bmesh.new()
    bm_steel = bmesh.new()
    bm_red = bmesh.new()

    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.016, 0.0, 0.0, -0.008)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.015, 0.0, 0.0, fz - 0.0075)

    # Signature Lenovo matte stealth ears + bold crimson ThinkSystem corner badge & ear accents
    _add_standard_rack_ears(bm_steel, bm_dark, 2, h, body_w, fz - 0.004, handle_style="lenovo_stealth", handle_protrude=0.015)
    _bm_box(bm_red, 0.016, 0.022, 0.005, body_w * 0.5 + 0.008, h * 0.24, fz + 0.013)
    _bm_box(bm_red, 0.012, 0.008, 0.005, -body_w * 0.5 - 0.008, -h * 0.24, fz + 0.013)
    # Recessed horizontal perimeter grooves along top & bottom of matte black fascia
    _bm_box(bm_steel, body_w - 0.016, 0.0026, 0.006, 0.0, h * 0.5 - 0.003, fz + 0.003)
    _bm_box(bm_steel, body_w - 0.016, 0.0026, 0.006, 0.0, -h * 0.5 + 0.003, fz + 0.003)

    # 8x recessed matte black bays with steel cage frames & crimson-dot release levers
    area_w = 0.372
    bw = area_w / 4.0 - 0.005
    bh = (h - 0.018) / 2.0 - 0.003
    idx = 1
    for row in (1, 0):
        by = (row - 0.5) * (bh + 0.004)
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0) - 0.014
            _add_recessed_bay(bm_steel, bm_dark, bm_body, bm_red, bx, by, fz + 0.002, bw, bh,
                              depth=0.008, latch_side="right")
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    # Right front XClarity diagnostic tab & LEDs
    px = body_w * 0.5 - 0.018
    _bm_box(bm_dark, 0.024, h - 0.014, 0.006, px, 0.0, fz + 0.003)
    C.add_quad_label("BADGE_PLATE_BRAND", 0.022, 0.010, px, -0.024, fz + 0.007, mat_crimson, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", px - 0.004, 0.012, fz + 0.007, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_ID", px + 0.005, 0.012, fz + 0.007, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "id", "module_id": "SYS", "connection_face": "front"})

    # Rear layout: Dual bottom-left hot-swap PSUs + wide 3-riser upper/right PCIe bank
    _add_rear_psu_bay(bm_steel, bm_dark, bm_red, -0.174, -0.018, rz, 0.074, 0.040)
    _add_rear_psu_bay(bm_steel, bm_dark, bm_red, -0.096, -0.018, rz, 0.074, 0.040)
    _add_psu_and_inlet_anchors(root, 1, -0.174, -0.018, rz, 0.074, 0.040, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.096, -0.018, rz, 0.074, 0.040, 0.210, mat_led)

    _add_rear_pcie_cage(bm_steel, bm_dark, -0.134, 0.022, rz, 0.148, 0.032, slots=2)
    _add_rear_pcie_cage(bm_steel, bm_dark, 0.036, 0.008, rz, 0.136, 0.060, slots=3)
    _add_rear_pcie_cage(bm_steel, bm_dark, 0.164, 0.016, rz, 0.096, 0.044, slots=2)
    _add_rear_mgmt_block(bm_steel, bm_dark, 0.164, -0.022, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, 0.036, 0.008, 0.136, 0.060), (2, 0.164, 0.016, 0.096, 0.044)],
        ocp_pos=(0.036, -0.032, 0.076, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_TRIM", bm_steel, mat_steel, root, bevel=0.0008, bevel_segs=1)
    _finish_bm("GEO_ACCENT_CRIMSON", bm_red, mat_crimson, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "lenovo_thinksystem_sr650_2u", root, 2,
        {"vendor": "lenovo", "family": "ThinkSystem SR650", "category": "server", "dimensionStatus": "pending_verification"},
        _rgb(48, 52, 60), _rgb(206, 28, 38), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


# ---------------------------------------------------------------------------
# 2. SIX GENERIC COMPUTE / STORAGE / BLADE CHASSIS ENTRIES
# ---------------------------------------------------------------------------

def build_generic_1u_server(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__1u__6: Generic 1U rack server with 4x front LFF bays & dual rear PSUs."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(1)  # 0.04355m
    body_w = 0.440
    body_d = 0.680
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_GEN_SRV_BODY", "gen_srv_body", (72, 78, 88), roughness=0.46, metallic=0.52, seed=61)
    mat_dark = C.make_solid_pbr("MAT_GEN_DARK", _rgb(38, 44, 52), metallic=0.22, roughness=0.56)
    mat_trim = C.make_solid_pbr("MAT_GEN_STEEL", _rgb(148, 156, 166), metallic=0.68, roughness=0.36)
    mat_accent = C.make_solid_pbr("MAT_GEN_AMBER", _rgb(206, 134, 34), metallic=0.22, roughness=0.36)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_trim, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.014, 0.0, 0.0, -0.007)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.012, 0.0, 0.0, fz - 0.006)
    _add_standard_rack_ears(bm_trim, bm_dark, 1, h, body_w, fz - 0.003, handle_style="straight", handle_protrude=0.014)

    # 4x horizontal 3.5" LFF bays
    area_w = 0.376
    bw = area_w / 4.0 - 0.005
    bh = h - 0.010
    for col in range(4):
        bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0) - 0.014
        _add_recessed_bay(bm_trim, bm_dark, bm_body, bm_acc, bx, 0.0, fz + 0.002, bw, bh, depth=0.006)
        _add_drive_bay_anchor(root, col + 1, bx, 0.0, fz + 0.004, bw, bh, 0.165, fru_kind="lff")

    px = body_w * 0.5 - 0.016
    C.add_quad_label("BADGE_PLATE_BRAND", 0.022, 0.008, px, 0.010, fz + 0.005, mat_accent, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", px - 0.004, -0.006, fz + 0.005, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})

    # Rear: 2x slim 1U PSUs + 1x LP PCIe + MGMT
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.172, 0.0, rz, 0.072, 0.032)
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.096, 0.0, rz, 0.072, 0.032)
    _add_psu_and_inlet_anchors(root, 1, -0.172, 0.0, rz, 0.072, 0.032, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.096, 0.0, rz, 0.072, 0.032, 0.210, mat_led)
    _add_rear_pcie_cage(bm_trim, bm_dark, 0.044, 0.0, rz, 0.140, 0.030, slots=1)
    _add_rear_mgmt_block(bm_trim, bm_dark, 0.162, 0.0, rz, root)
    _add_rear_pcie_and_ocp_anchors(root, rz, [(1, 0.044, 0.0, 0.140, 0.030)], ocp_pos=(0.044, -0.012, 0.076, 0.016))

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.001, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_TRIM", bm_trim, mat_trim, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT", bm_acc, mat_accent, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__1u__6", root, 1,
        {"vendor": "generic", "family": "Generic 1U Rack Server", "category": "server", "dimensionStatus": "generic_standard"},
        _rgb(76, 82, 92), _rgb(206, 134, 34), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_generic_2u_server(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__2u__3: Generic 2U rack server with 8x bays & dual rear PSUs."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.440
    body_d = 0.720
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_GEN_2U_BODY", "gen_2u_body", (76, 82, 92), roughness=0.46, metallic=0.52, seed=62)
    mat_dark = C.make_solid_pbr("MAT_GEN_DARK", _rgb(38, 44, 52), metallic=0.22, roughness=0.56)
    mat_trim = C.make_solid_pbr("MAT_GEN_STEEL", _rgb(154, 162, 172), metallic=0.68, roughness=0.36)
    mat_accent = C.make_solid_pbr("MAT_GEN_AMBER", _rgb(206, 134, 34), metallic=0.22, roughness=0.36)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_trim, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.016, 0.0, 0.0, -0.008)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.014, 0.0, 0.0, fz - 0.007)
    _add_standard_rack_ears(bm_trim, bm_dark, 2, h, body_w, fz - 0.004, handle_style="straight", handle_protrude=0.015)

    area_w = 0.372
    bw = area_w / 4.0 - 0.005
    bh = (h - 0.016) / 2.0 - 0.003
    idx = 1
    for row in (1, 0):
        by = (row - 0.5) * (bh + 0.004)
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0) - 0.014
            _add_recessed_bay(bm_trim, bm_dark, bm_body, bm_acc, bx, by, fz + 0.002, bw, bh, depth=0.007)
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    px = body_w * 0.5 - 0.018
    C.add_quad_label("BADGE_PLATE_BRAND", 0.022, 0.009, px, 0.024, fz + 0.006, mat_accent, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", px - 0.004, 0.004, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})

    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.172, 0.0, rz, 0.074, 0.042)
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.094, 0.0, rz, 0.074, 0.042)
    _add_psu_and_inlet_anchors(root, 1, -0.172, 0.0, rz, 0.074, 0.042, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.094, 0.0, rz, 0.074, 0.042, 0.210, mat_led)
    _add_rear_pcie_cage(bm_trim, bm_dark, 0.036, 0.006, rz, 0.132, 0.064, slots=3)
    _add_rear_pcie_cage(bm_trim, bm_dark, 0.162, 0.016, rz, 0.098, 0.042, slots=2)
    _add_rear_mgmt_block(bm_trim, bm_dark, 0.162, -0.022, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, 0.036, 0.006, 0.132, 0.064), (2, 0.162, 0.016, 0.098, 0.042)],
        ocp_pos=(0.036, -0.032, 0.076, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_TRIM", bm_trim, mat_trim, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT", bm_acc, mat_accent, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__2u__3", root, 2,
        {"vendor": "generic", "family": "Generic 2U Rack Server", "category": "server", "dimensionStatus": "generic_standard"},
        _rgb(80, 86, 96), _rgb(206, 134, 34), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_generic_4u_gpu(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__4u_gpu: Generic 4U GPU server with high-airflow front mesh + 8x NVMe SFF bays + 4x PSU."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(4)  # 0.1769m
    body_w = 0.442
    body_d = 0.820
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_GPU_BODY", "gen_gpu_body", (58, 64, 74), roughness=0.44, metallic=0.56, seed=63)
    mat_dark = C.make_solid_pbr("MAT_GPU_DARK", _rgb(34, 40, 48), metallic=0.22, roughness=0.58)
    mat_mesh = C.make_solid_pbr("MAT_GPU_MESH", _rgb(122, 132, 144), metallic=0.72, roughness=0.34)
    mat_teal = C.make_solid_pbr("MAT_GPU_TEAL", _rgb(28, 168, 178), metallic=0.24, roughness=0.32)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_mesh, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.020, 0.0, 0.0, -0.010)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.018, 0.0, 0.0, fz - 0.009)
    _add_standard_rack_ears(bm_mesh, bm_dark, 4, h, body_w, fz - 0.005, handle_style="straight", handle_protrude=0.020)

    # Upper 3U high-airflow GPU intake grille: recessed dark plenum + crisp ribbed airflow louver grid
    mesh_h = 0.110
    mesh_cy = 0.024
    mesh_w = body_w - 0.028
    _bm_box(bm_dark, mesh_w, mesh_h, 0.006, 0.0, mesh_cy, fz - 0.001)
    # Perimeter chamfer bezel + horizontal louver slats + vertical stiffeners (ultra-clean low-poly mesh read)
    _bm_box(bm_mesh, mesh_w + 0.006, 0.004, 0.009, 0.0, mesh_cy + mesh_h * 0.5, fz + 0.003)
    _bm_box(bm_mesh, mesh_w + 0.006, 0.004, 0.009, 0.0, mesh_cy - mesh_h * 0.5, fz + 0.003)
    for r in range(9):
        sy = mesh_cy - mesh_h * 0.44 + r * (mesh_h * 0.88 / 8.0)
        _bm_box(bm_mesh, mesh_w - 0.004, 0.0026, 0.008, 0.0, sy, fz + 0.0035)
    for c in range(7):
        sx = -mesh_w * 0.44 + c * (mesh_w * 0.88 / 6.0)
        _bm_box(bm_mesh, 0.0028, mesh_h - 0.004, 0.007, sx, mesh_cy, fz + 0.0025)
    # GPU accent telemetry stripe separating intake plenum from lower NVMe drive row
    _bm_box(bm_acc, mesh_w, 0.0045, 0.006, 0.0, -0.036, fz + 0.005)

    # Lower 1U row: 8x NVMe 2.5" SFF bays (DRIVE_BAY_01..08_ANCHOR)
    bay_y = -0.062
    bay_h = 0.038
    bay_area_w = 0.376
    slot_w = bay_area_w / 8.0
    for i in range(8):
        bx = -bay_area_w * 0.5 + (i + 0.5) * slot_w - 0.012
        _add_recessed_bay(bm_mesh, bm_dark, bm_body, bm_acc, bx, bay_y, fz + 0.002,
                          slot_w - 0.003, bay_h, depth=0.007, vertical=True)
        _add_drive_bay_anchor(root, i + 1, bx, bay_y, fz + 0.004, slot_w - 0.002, bay_h, 0.125,
                              fru_kind="sff", orientation="vertical")

    px = body_w * 0.5 - 0.018
    C.add_quad_label("BADGE_PLATE_BRAND", 0.026, 0.010, px, bay_y + 0.009, fz + 0.006, mat_teal, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", px - 0.005, bay_y - 0.008, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "SYS", "connection_face": "front"})
    C.add_led("STATUS_LED_THERM", px + 0.005, bay_y - 0.008, fz + 0.006, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "thermal", "module_id": "GPU", "connection_face": "front"})

    # Rear: Quad redundant 2000W+ CRPS PSUs across bottom + 8-slot GPU exhaust & PCIe risers above
    for p_idx in range(4):
        p_x = -0.156 + p_idx * 0.082
        _add_rear_psu_bay(bm_mesh, bm_dark, bm_acc, p_x, -0.062, rz, 0.074, 0.042)
        _add_psu_and_inlet_anchors(root, p_idx + 1, p_x, -0.062, rz, 0.074, 0.042, 0.210, mat_led)

    _add_rear_pcie_cage(bm_mesh, bm_dark, -0.108, 0.026, rz, 0.194, 0.104, slots=4)
    _add_rear_pcie_cage(bm_mesh, bm_dark, 0.108, 0.026, rz, 0.194, 0.104, slots=4)
    _add_rear_mgmt_block(bm_mesh, bm_dark, 0.168, -0.062, rz, root)
    _add_rear_pcie_and_ocp_anchors(
        root, rz,
        [(1, -0.108, 0.026, 0.194, 0.104), (2, 0.108, 0.026, 0.194, 0.104)],
        ocp_pos=(0.168, -0.036, 0.074, 0.018),
    )

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0014, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_AIRFLOW_MESH", bm_mesh, mat_mesh, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT_TEAL", bm_acc, mat_teal, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__4u_gpu", root, 4,
        {"vendor": "generic", "family": "Generic 4U GPU Server", "category": "server", "dimensionStatus": "generic_standard"},
        _rgb(64, 70, 80), _rgb(28, 168, 178), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_generic_8u_blade_chassis(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__8u: Generic 8U Blade Server Chassis with BLADE_SLOT_01..08_ANCHOR + HMI + 4x PSU."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(8)  # 0.3547m
    body_w = 0.442
    body_d = 0.820
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_BLADE_CHASSIS", "gen_blade_chassis", (66, 72, 82), roughness=0.45, metallic=0.56, seed=64)
    mat_dark = C.make_solid_pbr("MAT_BLADE_DARK", _rgb(34, 40, 48), metallic=0.22, roughness=0.58)
    mat_steel = C.make_solid_pbr("MAT_BLADE_STEEL", _rgb(154, 162, 172), metallic=0.70, roughness=0.36)
    mat_accent = C.make_solid_pbr("MAT_BLADE_BLUE", _rgb(42, 134, 214), metallic=0.24, roughness=0.32)
    mat_scr = C.make_solid_pbr("MAT_BLADE_HMI", _rgb(22, 50, 74), metallic=0.12, roughness=0.26,
                               emissive=(0.06, 0.32, 0.52), emissive_strength=0.60)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_steel, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.020, 0.0, 0.0, -0.010)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.018, 0.0, 0.0, fz - 0.009)
    _add_standard_rack_ears(bm_steel, bm_dark, 8, h, body_w, fz - 0.005, handle_style="straight", handle_protrude=0.022)

    # Top chassis management brow (0.044m tall): embedded LCD HMI + accent strip + LEDs
    brow_y = h * 0.5 - 0.024
    _bm_box(bm_steel, body_w - 0.008, 0.036, 0.010, 0.0, brow_y, fz + 0.003)
    _bm_box(bm_acc, body_w - 0.014, 0.004, 0.005, 0.0, brow_y - 0.018, fz + 0.006)
    C.add_quad_label("HMI_SCREEN_MAIN", 0.088, 0.024, -0.135, brow_y, fz + 0.009, mat_scr, parent=root, facing="+Z")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.064, 0.016, 0.145, brow_y, fz + 0.009, mat_accent, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", 0.062, brow_y + 0.004, fz + 0.009, 0.008, 0.006, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "CHASSIS", "connection_face": "front"})
    C.add_led("STATUS_LED_ALARM", 0.078, brow_y + 0.004, fz + 0.009, 0.008, 0.006, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "alarm", "module_id": "CHASSIS", "connection_face": "front"})

    # 8x Vertical Full-Height Blade Slots (BLADE_SLOT_01..08_ANCHOR) across main enclosure cavity
    bay_area_w = body_w - 0.020
    bay_h = h - 0.056
    bay_cy = -0.020
    slot_w = bay_area_w / 8.0
    _bm_box(bm_dark, bay_area_w, bay_h, 0.006, 0.0, bay_cy, fz - 0.002)
    # Horizontal top/bottom midplane structural shelves
    _bm_box(bm_steel, bay_area_w + 0.004, 0.005, 0.012, 0.0, bay_cy + bay_h * 0.5 + 0.002, fz + 0.002)
    _bm_box(bm_steel, bay_area_w + 0.004, 0.005, 0.012, 0.0, bay_cy - bay_h * 0.5 - 0.002, fz + 0.002)
    for i in range(9):
        gx = -bay_area_w * 0.5 + i * slot_w
        _bm_box(bm_steel, 0.0026, bay_h, 0.012, gx, bay_cy, fz + 0.002)
    for i in range(8):
        bx = -bay_area_w * 0.5 + (i + 0.5) * slot_w
        # Subtle internal backplane guide bar + front slot index indicator
        _bm_box(bm_acc, slot_w * 0.55, 0.004, 0.004, bx, bay_cy + bay_h * 0.5 + 0.003, fz + 0.008)
        C.add_anchor(
            f"BLADE_SLOT_{i + 1:02d}_ANCHOR", bx, bay_cy, fz + 0.003, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": f"BLADE_SLOT_{i + 1:02d}",
                "slot_number": i + 1,
                "slot_kind": "blade",
                "orientation": "vertical",
                "connection_face": "front",
                "slot_dims_m": [round(slot_w - 0.003, 4), round(bay_h - 0.004, 4), 0.500],
                "accepted_fru_types": ["blade_compute"],
                "default_fru_key": "fru_blade_compute",
            },
            facing="+Z",
        )

    # Rear: Upper 4x interconnect fabric module bays + middle fan exhaust louvers + lower 4x PSUs
    for m in range(4):
        my = 0.132 - m * 0.036
        _bm_box(bm_dark, 0.360, 0.030, 0.005, 0.0, my, rz + 0.001)
        _bm_box(bm_steel, 0.366, 0.003, 0.007, 0.0, my + 0.016, rz - 0.001)
        _bm_box(bm_acc, 0.012, 0.022, 0.006, -0.172, my, rz - 0.003)
    # Middle dual blower exhaust grilles
    for fx in (-0.105, 0.105):
        _bm_box(bm_dark, 0.180, 0.072, 0.005, fx, -0.044, rz + 0.001)
        for r in range(5):
            _bm_box(bm_steel, 0.174, 0.003, 0.006, fx, -0.072 + r * 0.014, rz - 0.002)
    # Lower 4x hot-swap PSUs
    for p_idx in range(4):
        px = -0.144 + p_idx * 0.096
        _add_rear_psu_bay(bm_steel, bm_dark, bm_acc, px, -0.132, rz, 0.084, 0.052)
        _add_psu_and_inlet_anchors(root, p_idx + 1, px, -0.132, rz, 0.084, 0.052, 0.240, mat_led)

    _add_rear_mgmt_block(bm_steel, bm_dark, 0.0, -0.044, rz, root)

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0015, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_FRAME_STEEL", bm_steel, mat_steel, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT_BLUE", bm_acc, mat_accent, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__8u", root, 8,
        {"vendor": "generic", "family": "Generic 8U Blade Chassis", "category": "blade_chassis", "dimensionStatus": "generic_standard"},
        _rgb(70, 76, 86), _rgb(42, 134, 214), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_generic_2u_storage(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__2u__4: Generic 2U Storage Array with 12x 3.5" LFF bays (3x4) + dual controllers."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(2)
    body_w = 0.442
    body_d = 0.700
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_STOR2U_BODY", "gen_stor2u_body", (68, 76, 86), roughness=0.46, metallic=0.54, seed=65)
    mat_dark = C.make_solid_pbr("MAT_STOR2U_DARK", _rgb(36, 42, 50), metallic=0.22, roughness=0.56)
    mat_trim = C.make_solid_pbr("MAT_STOR2U_STEEL", _rgb(156, 164, 174), metallic=0.68, roughness=0.36)
    mat_cyan = C.make_solid_pbr("MAT_STOR2U_CYAN", _rgb(38, 152, 206), metallic=0.22, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_trim, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.016, 0.0, 0.0, -0.008)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.014, 0.0, 0.0, fz - 0.007)
    _add_standard_rack_ears(bm_trim, bm_dark, 2, h, body_w, fz - 0.004, handle_style="straight", handle_protrude=0.015)

    # 12x 3.5" LFF bays in 3 rows x 4 cols filling the full front face
    area_w = body_w - 0.016
    area_h = h - 0.010
    bw = area_w / 4.0 - 0.004
    bh = area_h / 3.0 - 0.0025
    idx = 1
    for row in (2, 1, 0):
        by = -area_h * 0.5 + (row + 0.5) * (area_h / 3.0)
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * (area_w / 4.0)
            _add_recessed_bay(bm_trim, bm_dark, bm_body, bm_acc, bx, by, fz + 0.002, bw, bh, depth=0.007)
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, bw, bh, 0.165, fru_kind="lff")
            idx += 1

    # Slim left ear status indicators
    ex = -body_w * 0.5 - 0.010
    C.add_quad_label("BADGE_PLATE_BRAND", 0.014, 0.022, ex, 0.020, fz + 0.004, mat_cyan, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", ex, -0.012, fz + 0.005, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "ARRAY", "connection_face": "front"})

    # Rear: Dual Active-Active Storage Controllers (CTRL_A / CTRL_B) stacked on right + Dual PSUs on left
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.172, 0.021, rz, 0.076, 0.036)
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.172, -0.021, rz, 0.076, 0.036)
    _add_psu_and_inlet_anchors(root, 1, -0.172, 0.021, rz, 0.076, 0.036, 0.210, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.172, -0.021, rz, 0.076, 0.036, 0.210, mat_led)

    for c_idx, (cname, cy) in enumerate([("CTRL_A", 0.021), ("CTRL_B", -0.021)], start=1):
        _bm_box(bm_dark, 0.296, 0.034, 0.005, 0.044, cy, rz + 0.001)
        _bm_box(bm_trim, 0.300, 0.0028, 0.007, 0.044, cy + 0.018, rz - 0.001)
        _bm_box(bm_trim, 0.300, 0.0028, 0.007, 0.044, cy - 0.018, rz - 0.001)
        _bm_box(bm_acc, 0.012, 0.026, 0.007, 0.186, cy, rz - 0.003)
        C.add_anchor(
            f"{cname}_ANCHOR", 0.044, cy, rz, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": cname,
                "slot_number": c_idx,
                "slot_kind": "ctrl",
                "orientation": "horizontal",
                "connection_face": "rear",
                "slot_dims_m": [0.296, 0.036, 0.260],
                "accepted_fru_types": [],
            },
            facing="-Z",
        )
    _add_rear_mgmt_block(bm_trim, bm_dark, -0.056, 0.021, rz, root)

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0012, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_TRIM", bm_trim, mat_trim, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT_CYAN", bm_acc, mat_cyan, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__2u__4", root, 2,
        {"vendor": "generic", "family": "Generic 2U Storage Array", "category": "storage", "dimensionStatus": "generic_standard"},
        _rgb(72, 80, 90), _rgb(38, 152, 206), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


def build_generic_4u_storage(skip_thumbs: bool = False, preview_dir: Path | None = None) -> dict[str, Any]:
    """rack__4u__2: Generic 4U High-Density Storage with 24x 3.5" LFF bays (6x4) + dual controllers."""
    clear_scene_all()
    root = C.create_root()
    h = _nominal_h(4)  # 0.1769m
    body_w = 0.442
    body_d = 0.780
    fz = body_d * 0.5
    rz = -body_d * 0.5

    mat_body = make_pbr_mat("MAT_STOR4U_BODY", "gen_stor4u_body", (62, 70, 80), roughness=0.46, metallic=0.54, seed=66)
    mat_dark = C.make_solid_pbr("MAT_STOR4U_DARK", _rgb(34, 40, 48), metallic=0.22, roughness=0.58)
    mat_trim = C.make_solid_pbr("MAT_STOR4U_STEEL", _rgb(152, 160, 170), metallic=0.68, roughness=0.36)
    mat_amber = C.make_solid_pbr("MAT_STOR4U_AMBER", _rgb(212, 146, 36), metallic=0.22, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_body, bm_dark, bm_trim, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_body, body_w, h - 0.0004, body_d - 0.018, 0.0, 0.0, -0.009)
    _bm_box(bm_dark, body_w + 0.002, h - 0.0008, 0.016, 0.0, 0.0, fz - 0.008)
    _add_standard_rack_ears(bm_trim, bm_dark, 4, h, body_w, fz - 0.005, handle_style="straight", handle_protrude=0.018)

    # 24x 3.5" LFF bays in 6 rows x 4 cols (lean grid + 24 caddy fronts -> stays <= 3,500 tris!)
    area_w = body_w - 0.018
    area_h = h - 0.012
    col_w = area_w / 4.0
    row_h = area_h / 6.0
    _bm_box(bm_dark, area_w, area_h, 0.004, 0.0, 0.0, fz - 0.001)
    # Shared horizontal/vertical bay cage grid dividers (saves huge tri count vs 24 separate 4-bar frames!)
    for r in range(7):
        ry = -area_h * 0.5 + r * row_h
        _bm_box(bm_trim, area_w + 0.003, 0.0022, 0.008, 0.0, ry, fz + 0.002)
    for c in range(5):
        cx_line = -area_w * 0.5 + c * col_w
        _bm_box(bm_trim, 0.0022, area_h, 0.008, cx_line, 0.0, fz + 0.002)

    idx = 1
    for row in range(5, -1, -1):
        by = -area_h * 0.5 + (row + 0.5) * row_h
        for col in range(4):
            bx = -area_w * 0.5 + (col + 0.5) * col_w
            _bm_box(bm_body, col_w - 0.014, row_h - 0.007, 0.0035, bx + 0.004, by, fz + 0.0028)
            _bm_box(bm_acc, 0.011, row_h - 0.009, 0.0045, bx - col_w * 0.38, by, fz + 0.0038)
            _add_drive_bay_anchor(root, idx, bx, by, fz + 0.004, col_w - 0.003, row_h - 0.003, 0.165, fru_kind="lff")
            idx += 1

    ex = -body_w * 0.5 - 0.010
    C.add_quad_label("BADGE_PLATE_BRAND", 0.014, 0.032, ex, 0.044, fz + 0.004, mat_amber, parent=root, facing="+Z")
    C.add_led("STATUS_LED_SYS", ex, -0.022, fz + 0.005, 0.005, 0.005, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "system", "module_id": "ARRAY", "connection_face": "front"})

    # Rear: Dual heavy controller canisters (upper) + Dual PSUs (lower-left) + Exhaust fans (lower-right)
    for c_idx, (cname, cy) in enumerate([("CTRL_A", 0.056), ("CTRL_B", 0.008)], start=1):
        _bm_box(bm_dark, 0.396, 0.040, 0.005, 0.0, cy, rz + 0.001)
        _bm_box(bm_trim, 0.400, 0.003, 0.007, 0.0, cy + 0.021, rz - 0.001)
        _bm_box(bm_acc, 0.014, 0.030, 0.007, 0.186, cy, rz - 0.003)
        C.add_anchor(
            f"{cname}_ANCHOR", 0.0, cy, rz, root,
            extras={
                "component_type": "slot_anchor",
                "slot_id": cname,
                "slot_number": c_idx,
                "slot_kind": "ctrl",
                "orientation": "horizontal",
                "connection_face": "rear",
                "slot_dims_m": [0.396, 0.042, 0.280],
                "accepted_fru_types": [],
            },
            facing="-Z",
        )

    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.158, -0.052, rz, 0.084, 0.054)
    _add_rear_psu_bay(bm_trim, bm_dark, bm_acc, -0.068, -0.052, rz, 0.084, 0.054)
    _add_psu_and_inlet_anchors(root, 1, -0.158, -0.052, rz, 0.084, 0.054, 0.240, mat_led)
    _add_psu_and_inlet_anchors(root, 2, -0.068, -0.052, rz, 0.084, 0.054, 0.240, mat_led)

    # Rear exhaust fan louvers on lower-right
    _bm_box(bm_dark, 0.200, 0.056, 0.005, 0.098, -0.052, rz + 0.001)
    for r in range(5):
        _bm_box(bm_trim, 0.194, 0.0028, 0.006, 0.098, -0.072 + r * 0.010, rz - 0.002)
    _add_rear_mgmt_block(bm_trim, bm_dark, -0.140, 0.056, rz, root)

    _finish_bm("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel=0.0014, bevel_segs=1)
    _finish_bm("GEO_BEZEL_DARK", bm_dark, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BEZEL_TRIM", bm_trim, mat_trim, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_ACCENT_AMBER", bm_acc, mat_amber, root, bevel=0.0, bevel_segs=1)

    return _finalize_host_asset(
        "rack__4u__2", root, 4,
        {"vendor": "generic", "family": "Generic 4U High-Density Storage", "category": "storage", "dimensionStatus": "generic_standard"},
        _rgb(66, 74, 84), _rgb(212, 146, 36), skip_thumbs=skip_thumbs, preview_dir=preview_dir,
    )


# ---------------------------------------------------------------------------
# 3. FIVE COMPUTE FRUs (mountReference="anchor_origin", <= 60 KiB, <= 1,500 tris)
# ---------------------------------------------------------------------------

def build_fru_drive_caddy_sff(preview_dir: Path | None = None) -> dict[str, Any]:
    """fru_drive_caddy_sff: 2.5" SFF hot-swap drive caddy w/ STATUS_LED_DISK."""
    clear_scene_all()
    root = C.create_root()
    w, h, d = 0.075, 0.016, 0.120

    mat_metal = make_pbr_mat("MAT_FRU_SFF_METAL", "fru_metal", (136, 144, 154), roughness=0.42, metallic=0.66, size=256, seed=71)
    mat_dark = C.make_solid_pbr("MAT_FRU_DARK", _rgb(38, 44, 52), metallic=0.22, roughness=0.54)
    mat_accent = C.make_solid_pbr("MAT_FRU_SFF_LATCH", _rgb(32, 148, 210), metallic=0.20, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_m, bm_d, bm_a = bmesh.new(), bmesh.new(), bmesh.new()
    # SFF drive body extending behind Z=0 lock plane
    _bm_box(bm_d, w - 0.006, h - 0.004, d - 0.012, 0.0, 0.0, -d * 0.5 - 0.002)
    # Metal side rails
    for sx in (-1, 1):
        _bm_box(bm_m, 0.0028, h - 0.002, d - 0.008, sx * (w * 0.5 - 0.0014), 0.0, -d * 0.5)
    # Front bezel plate sitting flush at Z=0..+0.007
    _bm_box(bm_d, w, h, 0.007, 0.0, 0.0, 0.0035)
    # Perforated airflow ribs on front bezel
    for i in range(4):
        _bm_box(bm_m, 0.007, h - 0.005, 0.004, -0.012 + i * 0.011, 0.0, 0.0075)
    # Pivoting release latch lever on left side protruding to +0.013
    _bm_box(bm_a, 0.013, h - 0.003, 0.007, -w * 0.5 + 0.009, 0.0, 0.0095)
    _bm_box(bm_m, 0.004, h - 0.004, 0.005, w * 0.5 - 0.006, 0.0, 0.008)

    C.add_led("STATUS_LED_DISK", w * 0.5 - 0.011, 0.0, 0.0085, 0.004, 0.003, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "disk", "module_id": "DISK", "connection_face": "front"})

    _finish_bm("GEO_CADDY_RAILS", bm_m, mat_metal, root, bevel=0.0004, bevel_segs=1)
    _finish_bm("GEO_CADDY_BODY", bm_d, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_CADDY_LATCH", bm_a, mat_accent, root, bevel=0.0, bevel_segs=1)

    return _finalize_fru_asset(
        "fru_drive_caddy_sff", root,
        {"vendor": "generic", "family": "Standard Compute FRU", "category": "fru_drive_caddy"},
        preview_dir=preview_dir,
    )


def build_fru_drive_caddy_lff(preview_dir: Path | None = None) -> dict[str, Any]:
    """fru_drive_caddy_lff: 3.5" LFF hot-swap drive caddy w/ STATUS_LED_DISK."""
    clear_scene_all()
    root = C.create_root()
    w, h, d = 0.106, 0.026, 0.158

    mat_metal = make_pbr_mat("MAT_FRU_LFF_METAL", "fru_metal", (136, 144, 154), roughness=0.42, metallic=0.66, size=256, seed=71)
    mat_dark = C.make_solid_pbr("MAT_FRU_DARK", _rgb(38, 44, 52), metallic=0.22, roughness=0.54)
    mat_accent = C.make_solid_pbr("MAT_FRU_LFF_LATCH", _rgb(208, 62, 42), metallic=0.20, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_m, bm_d, bm_a = bmesh.new(), bmesh.new(), bmesh.new()
    _bm_box(bm_d, w - 0.008, h - 0.005, d - 0.014, 0.0, 0.0, -d * 0.5 - 0.002)
    for sx in (-1, 1):
        _bm_box(bm_m, 0.0032, h - 0.002, d - 0.008, sx * (w * 0.5 - 0.0016), 0.0, -d * 0.5)
    # Front face + cooling grille bars
    _bm_box(bm_d, w, h, 0.008, 0.0, 0.0, 0.004)
    for i in range(5):
        _bm_box(bm_m, 0.009, h - 0.007, 0.005, -0.016 + i * 0.013, 0.0, 0.0085)
    # Heavy spring-loaded release lever + pull handle bar
    _bm_box(bm_a, 0.018, h - 0.005, 0.008, -w * 0.5 + 0.012, 0.0, 0.011)
    _bm_box(bm_m, w * 0.54, 0.004, 0.005, 0.008, -h * 0.34, 0.0115)

    C.add_led("STATUS_LED_DISK", w * 0.5 - 0.011, h * 0.16, 0.0095, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "disk", "module_id": "DISK", "connection_face": "front"})

    _finish_bm("GEO_CADDY_RAILS", bm_m, mat_metal, root, bevel=0.0005, bevel_segs=1)
    _finish_bm("GEO_CADDY_BODY", bm_d, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_CADDY_LATCH", bm_a, mat_accent, root, bevel=0.0, bevel_segs=1)

    return _finalize_fru_asset(
        "fru_drive_caddy_lff", root,
        {"vendor": "generic", "family": "Standard Compute FRU", "category": "fru_drive_caddy"},
        preview_dir=preview_dir,
    )


def build_fru_drive_caddy_blank(preview_dir: Path | None = None) -> dict[str, Any]:
    """fru_drive_caddy_blank: Universal drive bay airflow blank filler."""
    clear_scene_all()
    root = C.create_root()
    w, h, d = 0.106, 0.026, 0.108

    mat_poly = make_pbr_mat("MAT_FRU_BLANK_POLY", "fru_blank_poly", (54, 60, 68), roughness=0.58, metallic=0.16, size=256, seed=72, brushed=False)
    mat_dark = C.make_solid_pbr("MAT_FRU_BLANK_DARK", _rgb(38, 44, 52), metallic=0.14, roughness=0.62)

    bm_p, bm_d = bmesh.new(), bmesh.new()
    # Solid front baffle plate + recessed finger grip + internal side guide ribs
    _bm_box(bm_p, w, h, 0.008, 0.0, 0.0, 0.004)
    _bm_box(bm_d, w * 0.36, h * 0.42, 0.004, 0.0, 0.0, 0.0075)
    for sx in (-1, 1):
        _bm_box(bm_p, 0.004, h - 0.003, d - 0.008, sx * (w * 0.5 - 0.002), 0.0, -d * 0.5)
    # Cross airflow baffle stiffening web behind Z=0
    _bm_box(bm_d, w - 0.008, 0.0035, d - 0.016, 0.0, 0.0, -d * 0.5)

    _finish_bm("GEO_BLANK_BODY", bm_p, mat_poly, root, bevel=0.0005, bevel_segs=1)
    _finish_bm("GEO_BLANK_BAFFLE", bm_d, mat_dark, root, bevel=0.0, bevel_segs=1)

    return _finalize_fru_asset(
        "fru_drive_caddy_blank", root,
        {"vendor": "generic", "family": "Standard Compute FRU", "category": "fru_blank"},
        preview_dir=preview_dir,
    )


def build_fru_blade_compute(preview_dir: Path | None = None) -> dict[str, Any]:
    """fru_blade_compute: Vertical compute blade server FRU for 8U blade enclosure."""
    clear_scene_all()
    root = C.create_root()
    w, h, d = 0.050, 0.294, 0.490

    mat_steel = make_pbr_mat("MAT_FRU_BLADE_STEEL", "fru_blade_steel", (128, 136, 146), roughness=0.42, metallic=0.66, size=256, seed=73)
    mat_dark = C.make_solid_pbr("MAT_FRU_BLADE_DARK", _rgb(38, 44, 52), metallic=0.22, roughness=0.54)
    mat_blue = C.make_solid_pbr("MAT_FRU_BLADE_BLUE", _rgb(36, 138, 214), metallic=0.22, roughness=0.34)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_s, bm_d, bm_b = bmesh.new(), bmesh.new(), bmesh.new()
    # Enclosed steel compute blade sled extending behind Z=0
    _bm_box(bm_s, w - 0.002, h - 0.004, d - 0.016, 0.0, 0.0, -d * 0.5 - 0.002)
    # Front faceplate
    _bm_box(bm_d, w, h, 0.010, 0.0, 0.0, 0.005)
    # Twin front 2.5" NVMe drive bays stacked vertically
    for by in (0.048, -0.048):
        _bm_box(bm_s, w - 0.008, 0.082, 0.005, 0.0, by, 0.0105)
        _bm_box(bm_d, w - 0.014, 0.068, 0.004, 0.0, by, 0.0125)
        _bm_box(bm_b, w * 0.44, 0.010, 0.005, 0.0, by - 0.028, 0.0145)
    # Top & bottom pivoting ejector release handles protruding to +0.024
    for sy in (-1, 1):
        _bm_box(bm_s, w - 0.006, 0.018, 0.014, 0.0, sy * (h * 0.5 - 0.014), 0.015)
        _bm_box(bm_b, w * 0.48, 0.008, 0.007, 0.0, sy * (h * 0.5 - 0.014), 0.023)
    # Front diagnostic KVM/USB connector cavity
    _bm_box(bm_d, 0.018, 0.012, 0.005, 0.0, -0.108, 0.011)

    C.add_anchor(
        "PORT_ANCHOR_FRONT_KVM_1", 0.0, -0.108, 0.012, root,
        extras={
            "component_type": "port_anchor",
            "slot": 1,
            "subslot": 0,
            "port_index": 1,
            "media": "usb",
            "connection_face": "front",
            "plug_insert_depth_m": 0.006,
        },
        facing="+Z",
    )
    C.add_led("STATUS_LED_HEALTH", -0.010, 0.112, 0.012, 0.006, 0.005, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "health", "module_id": "BLADE", "connection_face": "front"})
    C.add_led("STATUS_LED_PWR_BLADE", 0.010, 0.112, 0.012, 0.006, 0.005, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "BLADE", "connection_face": "front"})

    _finish_bm("GEO_BLADE_STEEL", bm_s, mat_steel, root, bevel=0.0006, bevel_segs=1)
    _finish_bm("GEO_BLADE_BEZEL", bm_d, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_BLADE_ACCENT", bm_b, mat_blue, root, bevel=0.0, bevel_segs=1)

    return _finalize_fru_asset(
        "fru_blade_compute", root,
        {"vendor": "generic", "family": "Standard Compute FRU", "category": "fru_blade"},
        preview_dir=preview_dir,
    )


def build_fru_server_psu(preview_dir: Path | None = None) -> dict[str, Any]:
    """fru_server_psu: CRPS hot-swap server PSU w/ POWER_INLET_1_ANCHOR + STATUS_LED_PWR."""
    clear_scene_all()
    root = C.create_root()
    w, h, d = 0.074, 0.040, 0.205

    mat_galv = make_pbr_mat("MAT_FRU_PSU_GALV", "fru_psu_galv", (152, 158, 166), roughness=0.40, metallic=0.72, size=256, seed=74)
    mat_dark = C.make_solid_pbr("MAT_FRU_PSU_DARK", _rgb(36, 42, 50), metallic=0.22, roughness=0.56)
    mat_amber = C.make_solid_pbr("MAT_FRU_PSU_LATCH", _rgb(218, 122, 28), metallic=0.18, roughness=0.36)
    mat_gold = C.make_solid_pbr("MAT_FRU_PSU_PINS", _rgb(206, 162, 56), metallic=0.84, roughness=0.28)
    mat_led = C.make_solid_pbr("MAT_STATUS_LED_OFF", _rgb(40, 52, 64), metallic=0.10, roughness=0.28)

    bm_g, bm_d, bm_a, bm_pin = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Galvanized CRPS body extending behind Z=0 lock plane
    _bm_box(bm_g, w - 0.002, h - 0.002, d - 0.012, 0.0, 0.0, -d * 0.5 - 0.002)
    # Front (outward-facing) faceplate at Z=0..+0.006
    _bm_box(bm_g, w, h, 0.006, 0.0, 0.0, 0.003)
    # Recessed IEC C14 socket cavity + 3 brass pins on left half
    _bm_box(bm_d, 0.028, 0.020, 0.005, -0.014, 0.0, 0.006)
    for px, py in [(-0.014, 0.0038), (-0.0205, -0.0032), (-0.0075, -0.0032)]:
        _bm_box(bm_pin, 0.0022, 0.0044, 0.004, px, py, 0.0065)
    # Cooling exhaust vent bars on right side
    for r in range(3):
        _bm_box(bm_d, 0.020, 0.0032, 0.004, 0.014, -0.008 + r * 0.008, 0.006)
    # Curved wire/metal D-handle + bright orange thumb release latch protruding to +0.022
    _bm_box(bm_g, 0.026, 0.004, 0.004, 0.014, -0.012, 0.020)
    for sx in (0.002, 0.026):
        _bm_box(bm_g, 0.004, 0.004, 0.014, sx, -0.012, 0.012)
    _bm_box(bm_a, 0.009, 0.024, 0.011, 0.030, 0.002, 0.011)

    C.add_anchor(
        "POWER_INLET_1_ANCHOR", -0.014, 0.0, 0.007, root,
        extras={
            "component_type": "power_inlet_anchor",
            "psu_id": "PSU_1",
            "inlet_type": "c14",
            "feed_preference": "A",
            "connection_face": "rear",
        },
        facing="+Z",
    )
    C.add_led("STATUS_LED_PWR", 0.018, 0.012, 0.008, 0.005, 0.004, 0.003, mat_led, root,
              {"component_type": "status_led", "led_channel": "power", "module_id": "PSU_1", "connection_face": "rear"})

    _finish_bm("GEO_PSU_BODY", bm_g, mat_galv, root, bevel=0.0005, bevel_segs=1)
    _finish_bm("GEO_PSU_CAVITY", bm_d, mat_dark, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_PSU_LATCH", bm_a, mat_amber, root, bevel=0.0, bevel_segs=1)
    _finish_bm("GEO_PSU_PINS", bm_pin, mat_gold, root, bevel=0.0, bevel_segs=1)

    return _finalize_fru_asset(
        "fru_server_psu", root,
        {"vendor": "generic", "family": "Standard Compute FRU", "category": "fru_psu"},
        preview_dir=preview_dir,
    )


# ---------------------------------------------------------------------------
# .blend Source Gate Validator (mirrors scripts/blender/validate_blend.py)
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
            print("BLEND ERR:", e)
        return 1
    print(f"Validated {len(keys)} Phase 5 compute .blend files: PASS")
    return 0


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="", help="Comma-separated asset keys to build")
    p.add_argument("--skip-thumbs", action="store_true")
    p.add_argument("--validate-blend", action="store_true")
    p.add_argument("--preview-dir", default="", help="Optional directory to save preview thumbs")
    return p.parse_args(argv)


def main() -> None:
    args = parse_args()
    only = {s.strip() for s in args.only.split(",") if s.strip()}
    preview_dir = Path(args.preview_dir) if args.preview_dir else None

    host_tasks = [
        ("dell_poweredge_r750_2u", build_dell_r750),
        ("hpe_proliant_dl380_2u", build_hpe_dl380),
        ("huawei_fusionserver_2288h_2u", build_huawei_2288h),
        ("inspur_nf5280m6_2u", build_inspur_nf5280m6),
        ("lenovo_thinksystem_sr650_2u", build_lenovo_sr650),
        ("rack__1u__6", build_generic_1u_server),
        ("rack__2u__3", build_generic_2u_server),
        ("rack__4u_gpu", build_generic_4u_gpu),
        ("rack__8u", build_generic_8u_blade_chassis),
        ("rack__2u__4", build_generic_2u_storage),
        ("rack__4u__2", build_generic_4u_storage),
    ]
    fru_tasks = [
        ("fru_drive_caddy_sff", build_fru_drive_caddy_sff),
        ("fru_drive_caddy_lff", build_fru_drive_caddy_lff),
        ("fru_drive_caddy_blank", build_fru_drive_caddy_blank),
        ("fru_blade_compute", build_fru_blade_compute),
        ("fru_server_psu", build_fru_server_psu),
    ]

    results = []
    for key, fn in host_tasks:
        if only and key not in only:
            continue
        print(f"[build_compute_phase5] Building host {key}...")
        res = fn(skip_thumbs=args.skip_thumbs, preview_dir=preview_dir)
        results.append(res)
        print(
            f"  OK {key}: dims={res['dims']} tris={res['tris']} "
            f"LOD0={res['lod0_kb']}KB LOD1={res['lod1_kb']}KB LOD2={res['lod2_kb']}KB "
            f"thumbs={res['thumb_kb']}KB total={res['total_kb']}KB"
        )

    for key, fn in fru_tasks:
        if only and key not in only:
            continue
        print(f"[build_compute_phase5] Building FRU {key}...")
        res = fn(preview_dir=preview_dir)
        results.append(res)
        print(f"  OK {key}: dims={res['dims']} tris={res['tris']} LOD0={res['lod0_kb']}KB")

    tot_kb = sum(r["total_kb"] for r in results)
    print(f"\nBuilt {len(results)} Phase 5 compute assets. Total added (GLBs + LOD1/2 + WebP thumbs): {tot_kb / 1024:.2f} MB ({tot_kb:.1f} KB)")

    if args.validate_blend:
        rc = validate_generated_blends([r["key"] for r in results])
        if rc != 0:
            sys.exit(rc)


if __name__ == "__main__":
    main()
