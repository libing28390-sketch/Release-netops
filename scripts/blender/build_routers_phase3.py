"""Build Phase 3 Router family (10 distinct assets, LOD0/1/2 + Cycles CPU WebP thumbnails).

Assets (docs/plans/rackvision_3d_blender_asset_and_slot_spec.md §7.3, §2.2, §4.4, §11, §13):
  Cisco:
    1. cisco_isr_4300_1u        (1U, NIM_01..03 + SMX_01 bay + fixed GE/SFP + dual PSU)
    2. cisco_asr_1001x_1u       (1U, SPA_BAY + fixed GE/SFP+ + dual PSU)
  Huawei:
    3. huawei_ar6200_1u         (1U, SIC_01..02 + WSIC_01..02 + red accent + dual PSU)
    4. huawei_ne40e_chassis_8u  (8U core chassis shell, MPU/LPU/SFU/PSU/FAN anchors)
  H3C:
    5. h3c_msr3600_1u           (1U, HIM_01 + MIM_01 + SIC_01..02 + brushed silver faceplate)
    6. h3c_cr16000_chassis_8u   (8U core chassis shell, MPU/LPU/SFU/PSU/FAN anchors)
  Ruijie:
    7. ruijie_rsr30_1u          (1U, blue-grey angled vent styling + expansion bays)
  Generic:
    8. generic_router_1u        (1U, neutral dark-grey standard router)
    9. generic_router_2u        (2U, neutral dark-grey multi-U router)
   10. generic_router_4u        (4U, neutral dark-grey modular router)

Run via Blender 5.3.1:
  "C:\\Program Files\\Blender Foundation\\Blender 5.3\\blender.exe" --background ^
      --python scripts/blender/build_routers_phase3.py -- [--no-thumbs] [--preview-dir <dir>]
"""

from __future__ import annotations

import math
import random
import struct
import sys
import zlib
from pathlib import Path

import bmesh
import bpy

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import common as C

RAIL_Z = C.RAIL_FACE_Z  # 0.420m


# ---------------------------------------------------------------------------
# Pure-stdlib PNG generator for vendor PBR textures missing from base v3 set
# ---------------------------------------------------------------------------
def _write_png_rgb(path: Path, width: int, height: int, rows: list[bytes]) -> None:
    def chunk(ctype: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + r for r in rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)


def ensure_vendor_textures() -> None:
    """Ensure extra vendor brushed-metal PBR sets exist under assets/source/textures/v3/."""
    specs = [
        # (prefix, base_rgb, rough_base, metal_val, seed, contrast)
        ("huawei_charcoal", (58, 64, 74), 0.42, 0.72, 101, 0.045),
        ("ruijie_bluegrey", (52, 74, 98), 0.44, 0.65, 202, 0.050),
        ("generic_dark", (68, 74, 82), 0.48, 0.52, 303, 0.040),
    ]
    size = 128
    for prefix, (br, bg, bb), rough_base, metal_val, seed, contrast in specs:
        albedo_p = C.TEX_DIR / f"{prefix}_albedo.png"
        orm_p = C.TEX_DIR / f"{prefix}_orm.png"
        nrm_p = C.TEX_DIR / f"{prefix}_normal.png"
        if albedo_p.exists() and orm_p.exists() and nrm_p.exists():
            continue
        rng = random.Random(seed)
        a_rows: list[bytes] = []
        o_rows: list[bytes] = []
        m_byte = max(0, min(255, int(metal_val * 255)))
        for _ in range(size):
            row_shift = rng.gauss(0.0, 0.45)
            ar = bytearray(size * 3)
            orr = bytearray(size * 3)
            for x in range(size):
                fn = max(-1.0, min(1.0, row_shift + rng.gauss(0.0, 0.14)))
                mul = 1.0 + fn * contrast
                ar[x * 3] = max(32, min(215, int(br * mul)))
                ar[x * 3 + 1] = max(38, min(220, int(bg * mul)))
                ar[x * 3 + 2] = max(46, min(226, int(bb * mul)))
                r_byte = max(86, min(210, int((rough_base - fn * 0.025) * 255)))
                orr[x * 3] = 248
                orr[x * 3 + 1] = r_byte
                orr[x * 3 + 2] = m_byte
            a_rows.append(bytes(ar))
            o_rows.append(bytes(orr))
        _write_png_rgb(albedo_p, size, size, a_rows)
        _write_png_rgb(orm_p, size, size, o_rows)
        flat_row = bytes([128, 128, 255] * 64)
        _write_png_rgb(nrm_p, 64, 64, [flat_row] * 64)


def make_router_palette() -> dict[str, bpy.types.Material]:
    """Compact PBR palette keeping box routers <= 5 static mats and chassis <= 6."""
    ensure_vendor_textures()
    pal = C.build_shared_palette()
    pal["huawei_face"] = C.make_textured_pbr("MAT_HUAWEI_FACE", "huawei_charcoal", uv_scale=2.5)
    pal["huawei_accent"] = C.make_solid_pbr("MAT_HUAWEI_ACCENT", (0.76, 0.07, 0.10, 1.0), metallic=0.22, roughness=0.34)
    pal["ruijie_face"] = C.make_textured_pbr("MAT_RUIJIE_FACE", "ruijie_bluegrey", uv_scale=2.5)
    pal["ruijie_accent"] = C.make_solid_pbr("MAT_RUIJIE_ACCENT", (0.08, 0.48, 0.88, 1.0), metallic=0.28, roughness=0.30)
    pal["generic_face"] = C.make_textured_pbr("MAT_GENERIC_FACE", "generic_dark", uv_scale=2.5)
    pal["generic_accent"] = C.make_solid_pbr("MAT_GENERIC_ACCENT", (0.82, 0.52, 0.08, 1.0), metallic=0.24, roughness=0.36)
    return pal


# ---------------------------------------------------------------------------
# Reusable geometry helpers (strictly +Y up, +Z front, mountReference=front_rail)
# ---------------------------------------------------------------------------
def _nominal_h(height_u: int) -> float:
    return height_u * C.U_M - 0.0009


def _build_box_router_shell(
    root: bpy.types.Object,
    height_u: int,
    body_w: float,
    body_d: float,
    bezel_d: float,
    mat_face: bpy.types.Material,
    mat_shield: bpy.types.Material,
    mat_cavity: bpy.types.Material,
    vent_style: str = "straight",
) -> tuple[float, float, float]:
    """Build 1U/2U/4U front-rail router shell.

    Ear inner face strictly at Z = +0.420m; outer width EXACTLY 0.4826m;
    height EXACTLY height_u * 0.04445 - 0.0009.
    Returns (h, front_z, rear_z).
    """
    h = _nominal_h(height_u)
    rz = RAIL_Z - body_d
    fz = RAIL_Z + bezel_d

    bm_body = bmesh.new()
    bm_shield = bmesh.new()
    bm_cav = bmesh.new()

    # Main enclosure behind RAIL_Z
    C.add_box_to_bm(bm_body, body_w, h - 0.0012, body_d, 0.0, -0.0002, RAIL_Z - body_d * 0.5)
    # Front bezel plate
    C.add_box_to_bm(bm_body, body_w + 0.002, h - 0.0002, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)

    # 19" Rack ears (EXACT 0.4826m outer width, inner face at Z = +0.420m)
    ear_w = (C.EAR_OUTER_W - body_w) * 0.5
    for s in (-1, 1):
        ex = s * (body_w * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_shield, ear_w, h - 0.0006, 0.0048, ex, 0.0, RAIL_Z + 0.0024)
        # Side return flange
        C.add_box_to_bm(bm_shield, 0.0024, h - 0.003, 0.068, s * (body_w * 0.5 + 0.0012), 0.0, RAIL_Z - 0.034)
        # M6 rack screws
        for u in range(height_u):
            uy = (u - (height_u - 1) * 0.5) * C.U_M
            for dy in (-0.0125, 0.0125):
                C.add_screw(bm_shield, bm_cav, s * (C.HOLE_SPACING_X * 0.5), uy + dy, RAIL_Z + 0.0050,
                            radius=0.0035, facing="+Z")
        # Front grab handles (strictly <= RAIL_Z + bezel_d + 0.011 = 0.445 < 0.448)
        hx = s * (body_w * 0.5 + 0.0042)
        handle_h = min(h - 0.012, 0.032 * height_u if height_u <= 2 else 0.110)
        C.add_box_to_bm(bm_cav, 0.0048, handle_h, 0.0044, hx, 0.0, fz + 0.0078)
        for ty in (-handle_h * 0.42, handle_h * 0.42):
            C.add_box_to_bm(bm_shield, 0.0042, 0.004, 0.009, hx, ty, fz + 0.0030)

        # Side airflow vents
        vent_count = max(10, min(20, int((body_d - 0.12) / 0.018)))
        vent_h = max(0.022, h - 0.016)
        for i in range(vent_count):
            vz = RAIL_Z - 0.095 - i * 0.016
            if vz < rz + 0.04:
                break
            if vent_style == "angled":
                # Ruijie diagonal slotted intake styling
                for row in range(max(1, height_u)):
                    ry = (row - (height_u - 1) * 0.5) * (C.U_M * 0.9)
                    C.add_box_to_bm(bm_cav, 0.0020, 0.016, 0.0055, s * (body_w * 0.5 - 0.0004), ry, vz)
            else:
                C.add_box_to_bm(bm_cav, 0.0018, vent_h, 0.006, s * (body_w * 0.5 - 0.0004), 0.0, vz)

    # Rear panel plate slightly inset for zero z-fighting
    C.add_box_to_bm(bm_body, body_w - 0.006, h - 0.003, 0.004, 0.0, 0.0, rz + 0.0012)

    C._finalize_bm_obj("GEO_CHASSIS_BODY", bm_body, mat_face, root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_RACK_EARS", bm_shield, mat_shield, root, bevel_w=0.0006, bevel_segs=1, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SIDE_VENTS_HANDLES", bm_cav, mat_cavity, root, bevel_w=0.0, weighted_normal=False)
    return h, fz, rz


def _add_slot_bay(
    bm_cav: bmesh.types.BMesh,
    bm_shield: bmesh.types.BMesh,
    bm_acc: bmesh.types.BMesh | None,
    root: bpy.types.Object,
    slot_id: str,
    slot_num: int,
    slot_kind: str,
    cx: float,
    cy: float,
    fz: float,
    w: float,
    h: float,
    depth: float,
    accepted: list[str],
    default_fru: str,
    orientation: str = "horizontal",
    connection_face: str = "front",
) -> None:
    """Carve a realistic recessed modular bay with metal frame bezel & anchor."""
    # Recessed dark backplate inside chassis bezel
    C.add_box_to_bm(bm_cav, w, h, 0.004, cx, cy, fz - 0.0012)
    # Bezel rim around slot opening
    C.add_frame_ring_bm(bm_shield, cx, -(fz + 0.0004), cy, w + 0.004, h + 0.004, w, h, 0.0028, facing="+Z")
    # Thumbscrew bosses on left/right of bay
    if w >= 0.055 and h >= 0.018:
        for sx in (-1, 1):
            C.add_screw(bm_shield, bm_cav, cx + sx * (w * 0.5 + 0.0038), cy, fz + 0.0016,
                        radius=0.0022, facing="+Z")
    if bm_acc is not None:
        # Subtle colored latch/lock indicator dot near top-left corner of bay
        C.add_box_to_bm(bm_acc, min(0.012, w * 0.25), 0.0018, 0.0012, cx - w * 0.30, cy + h * 0.5 + 0.0026, fz + 0.0009)
    C.add_anchor(f"{slot_id}_ANCHOR", cx, cy, fz - 0.0018, root, {
        "component_type": "slot_anchor",
        "slot_id": slot_id,
        "slot_number": slot_num,
        "slot_kind": slot_kind,
        "orientation": orientation,
        "connection_face": connection_face,
        "slot_dims_m": [round(w, 4), round(h, 4), round(depth, 4)],
        "accepted_fru_types": accepted,
        "default_fru_key": default_fru,
    }, facing="+Z" if connection_face == "front" else "-Z")


def _add_rear_dual_psu_and_fans(
    bm_shield: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_res: bmesh.types.BMesh,
    bm_gold: bmesh.types.BMesh,
    bm_acc: bmesh.types.BMesh,
    pal: dict[str, bpy.types.Material],
    root: bpy.types.Object,
    rz: float,
    psu_h: float,
    psu_y: float,
    psu_xs: tuple[float, ...],
    fan_xs: tuple[float, ...],
    fan_y: float,
    fan_r: float,
    inlet_type: str = "c14",
) -> None:
    """Add rear hot-swap PSU bays (with POWER_INLET_*_ANCHOR + LED) and rotating cooling fans."""
    for pi, px in enumerate(psu_xs, start=1):
        psu_w = 0.094 if len(psu_xs) <= 2 else 0.078
        C.add_frame_ring_bm(bm_shield, px, -(rz - 0.003), psu_y, psu_w + 0.004, psu_h + 0.004, psu_w, psu_h, 0.008, facing="-Z")
        C.add_box_to_bm(bm_cav, psu_w, psu_h, 0.004, px, psu_y, rz - 0.001)
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14",
                              px - 0.018, psu_y, rz - 0.0068, 0.026, min(0.018, psu_h * 0.62), depth=0.008, facing="-Z")
        C.add_box_to_bm(bm_acc if pi == 1 else bm_res, 0.028, 0.0045, 0.009, px + 0.020, psu_y - psu_h * 0.30, rz - 0.009)
        C.add_anchor(f"PSU_{pi}_ANCHOR", px, psu_y, rz - 0.002, root, {
            "component_type": "slot_anchor",
            "slot_id": f"PSU_{pi}",
            "slot_number": pi,
            "slot_kind": "psu",
            "orientation": "horizontal",
            "connection_face": "rear",
            "accepted_fru_types": ["std_psu_ac", "std_psu_dc"],
            "default_fru_key": "fru_std_psu_ac",
        }, facing="-Z")
        C.add_anchor(f"POWER_INLET_PSU{pi}_ANCHOR", px - 0.018, psu_y, rz - 0.0085, root, {
            "component_type": "power_inlet_anchor",
            "psu_id": f"PSU_{pi}",
            "inlet_type": inlet_type,
            "feed_preference": "A" if pi % 2 == 1 else "B",
            "connection_face": "rear",
        }, facing="-Z")
        C.add_led(f"STATUS_LED_PWR_PSU{pi}", px + 0.032, psu_y + psu_h * 0.28, rz - 0.0085,
                  0.0038, 0.0026, 0.002, pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": "power",
                      "module_id": f"PSU_{pi}",
                      "connection_face": "rear",
                  })

    for fi, fx in enumerate(fan_xs, start=1):
        C.add_fan_to_objects(f"ROT_FAN_0{fi}", fx, fan_y, rz - 0.003, fan_r, "Z",
                             pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)
        C.add_led(f"STATUS_LED_FAN_FAN{fi}", fx, fan_y - fan_r - 0.004, rz - 0.006,
                  0.0034, 0.0022, 0.002, pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": "fan",
                      "module_id": f"FAN_{fi}",
                      "connection_face": "rear",
                  })


def _add_angled_front_vents(bm_cav: bmesh.types.BMesh, bm_shield: bmesh.types.BMesh,
                            cx: float, cy: float, fz: float, w: float, h: float, count: int = 8) -> None:
    """Ruijie signature diagonal/angled front vent louver array."""
    C.add_box_to_bm(bm_cav, w, h, 0.0014, cx, cy, fz + 0.0002)
    step = w / max(1, count)
    for i in range(count):
        lx = cx - w * 0.5 + (i + 0.5) * step
        mat = bmesh.ops.create_cube(bm_shield, size=1.0)["verts"]
        for v in mat:
            v.co.x *= 0.0020
            v.co.y *= 0.0016
            v.co.z *= h * 0.92
            # Tilt louver by 24 deg in X-Z (Blender front view X-Z == glTF X-Y!)
            ang = math.radians(24)
            nx = v.co.x * math.cos(ang) - v.co.z * math.sin(ang)
            nz = v.co.x * math.sin(ang) + v.co.z * math.cos(ang)
            p = C.bl_pos(lx, cy, fz + 0.0009)
            v.co.x = p.x + nx
            v.co.y = p.y + v.co.y
            v.co.z = p.z + nz


def _add_straight_front_vents(bm_cav: bmesh.types.BMesh, bm_shield: bmesh.types.BMesh,
                              cx: float, cy: float, fz: float, w: float, h: float, count: int = 10) -> None:
    C.add_box_to_bm(bm_cav, w, h, 0.0014, cx, cy, fz + 0.0002)
    step = w / max(1, count)
    for i in range(count):
        lx = cx - w * 0.5 + (i + 0.5) * step
        C.add_box_to_bm(bm_shield, 0.0015, h * 0.90, 0.0012, lx, cy, fz + 0.0009)


def _add_fixed_rj45_sfp_row(
    bm_shield: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_res: bmesh.types.BMesh,
    bm_gold: bmesh.types.BMesh,
    pal: dict[str, bpy.types.Material],
    root: bpy.types.Object,
    start_x: float,
    cy: float,
    fz: float,
    rj45_cols: int,
    sfp_cols: int,
    slot_num: int = 0,
    start_port: int = 1,
    sfp_media: str = "sfp_plus",
    two_row: bool = True,
) -> float:
    """Place a neat equal-width bank of RJ45 + SFP cages with anchors & LEDs. Returns next x."""
    x = start_x
    port = start_port
    rj_pitch = 0.0146
    for col in range(rj45_cols):
        rows = (1, -1) if two_row else (0,)
        for ri, s in enumerate(rows):
            py = cy + s * 0.0066
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                  x, py, fz + 0.0006, 0.0130, 0.0108, depth=0.0085, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_{slot_num}_{port}", x, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": slot_num, "subslot": 0, "port_index": port,
                "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })
            C.add_led(f"PORT_LED_{slot_num}_{port}", x + 0.0036, py + (s if s != 0 else 1) * 0.0068, fz + 0.0014,
                      0.0024, 0.0016, 0.002, pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": slot_num, "subslot": 0,
                          "port_index": port, "connection_face": "front",
                      })
            port += 1
        x += rj_pitch
    if sfp_cols > 0:
        x += 0.004
        sfp_pitch = 0.0136
        for col in range(sfp_cols):
            rows = (1, -1) if two_row else (0,)
            for ri, s in enumerate(rows):
                py = cy + s * 0.0064
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                      x, py, fz + 0.0006, 0.0118, 0.0082, depth=0.009, latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_{slot_num}_{port}", x, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": slot_num, "subslot": 0, "port_index": port,
                    "media": sfp_media, "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_{slot_num}_{port}", x + 0.0028, py + (s if s != 0 else 1) * 0.0054, fz + 0.0014,
                          0.0024, 0.0016, 0.002, pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": slot_num, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })
                port += 1
            x += sfp_pitch
    return x


def _add_mgmt_cluster(
    bm_shield: bmesh.types.BMesh,
    bm_cav: bmesh.types.BMesh,
    bm_res: bmesh.types.BMesh,
    bm_gold: bmesh.types.BMesh,
    pal: dict[str, bpy.types.Material],
    root: bpy.types.Object,
    cx: float,
    cy: float,
    fz: float,
    with_aux: bool = False,
) -> None:
    """Console RJ45 + USB-A (+ optional AUX/MGMT RJ45) cluster."""
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", cx, cy + 0.006, fz + 0.0006, 0.0135, 0.011, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_CONSOLE", cx, cy + 0.006, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "usb", cx, cy - 0.008, fz + 0.0006, 0.0128, 0.0062, depth=0.007)
    if with_aux:
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", cx + 0.018, cy + 0.006, fz + 0.0006, 0.0135, 0.011, depth=0.008)
        C.add_anchor("PORT_ANCHOR_FRONT_0_MGMT", cx + 0.018, cy + 0.006, fz + 0.003, root, {
            "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 99,
            "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
        })


def _add_status_leds(pal: dict[str, bpy.types.Material], root: bpy.types.Object,
                     x: float, ys: list[tuple[str, float]], fz: float, horizontal: bool = False) -> None:
    for i, (ch, pos) in enumerate(ys):
        lx, ly = (pos, x) if horizontal else (x, pos)
        C.add_led(f"STATUS_LED_{ch}", lx, ly, fz + 0.0012, 0.0036, 0.0024, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": ch.lower(),
                      "connection_face": "front",
                  })


def _finalize_router_export(
    asset_key: str,
    vendor: str,
    family: str,
    category: str,
    height_u: int,
    body_d: float,
    airflow: str,
    dim_status: str,
    focus_zones: dict,
    silkscreen: list[float],
    lod_color: tuple[float, float, float, float],
    render_thumbs: bool,
    tmp_thumb_dir: Path,
    preview_dir: Path | None,
) -> dict:
    h = _nominal_h(height_u)
    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": vendor,
        "family": family,
        "category": category,
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": [C.EAR_OUTER_W, round(h, 5), body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": airflow,
        "dimensionStatus": dim_status,
        "focusZones": focus_zones,
        "rackvisionSilkscreen": silkscreen,
    }
    C.set_scene_extras(extras)
    C.save_blend(f"network/routers/{asset_key}.blend")

    _, mn, mx, exact_dims = C.export_glb(f"{asset_key}.glb")
    exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))

    if render_thumbs:
        C.render_asset_thumbnails_png(asset_key, exact_center, tuple(exact_dims), tmp_thumb_dir)
        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            src_thumb = tmp_thumb_dir / f"{asset_key}_thumb.png"
            if src_thumb.exists():
                (preview_dir / f"{asset_key}_thumb.png").write_bytes(src_thumb.read_bytes())

    # LOD1 (<=2 mats, <=1200/3000 tris) and LOD2 (1 mat, <=300 tris)
    accent_rgba = (min(1.0, lod_color[0] + 0.14), min(1.0, lod_color[1] + 0.14), min(1.0, lod_color[2] + 0.14), 1.0)
    w, hh, d = exact_dims
    cx, cy, cz = exact_center
    sub_boxes = [((w * 0.90, hh * 0.10, 0.002), (cx, cy + hh * 0.36, cz + d * 0.5 - 0.0005), accent_rgba)]
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD1", tuple(exact_dims), exact_center, lod_color, extras, sub_boxes=sub_boxes)
    C.export_lod_proxy_glb(f"{asset_key}.glb", "LOD2", tuple(exact_dims), exact_center, lod_color, extras)
    return {"asset_key": asset_key, "dims": exact_dims, "center": exact_center}


def _finalize_box_meshes(root: bpy.types.Object, bm_shield: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh,
                         bm_res: bmesh.types.BMesh, bm_gold: bmesh.types.BMesh, bm_acc: bmesh.types.BMesh,
                         pal: dict[str, bpy.types.Material], mat_acc: bpy.types.Material) -> None:
    """Merge box-router details into strictly 4 extra objects (total 5 static mats with GEO_CHASSIS_BODY)."""
    # Merge bm_res into bm_cav so resin & cavity share cavity_dark cleanly!
    tmp = bpy.data.meshes.new("_tmp_res")
    bm_res.to_mesh(tmp)
    bm_res.free()
    bm_cav.from_mesh(tmp)
    bpy.data.meshes.remove(tmp)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_VENDOR_ACCENT", bm_acc, mat_acc, root, bevel_w=0.0, weighted_normal=False)


# ---------------------------------------------------------------------------
# 1. Cisco ISR 4300 1U (NIM_01..03 + SMX_01 bay + fixed GE/SFP + dual PSU)
# ---------------------------------------------------------------------------
def build_cisco_isr_4300_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.439, 0.438, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["cisco_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Signature Cisco cyan vertical left bar + thin top accent stripe
    C.add_box_to_bm(bm_a, 0.0045, 0.036, 0.0022, -0.214, 0.0, fz + 0.001)
    C.add_box_to_bm(bm_a, 0.140, 0.0022, 0.0014, -0.140, h * 0.5 - 0.003, fz + 0.0008)

    _add_status_leds(pal, root, -0.203, [("SYST", 0.012), ("STAT", 0.004), ("ACT", -0.004), ("POE", -0.012)], fz)
    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.180, 0.0, fz, with_aux=True)

    # Fixed 3x GE RJ45 + 2x SFP combo (2 rows compact)
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.132, 0.0, fz, rj45_cols=2, sfp_cols=1, slot_num=0, start_port=1, sfp_media="sfp")

    # NIM_01..03 recessed expansion bays
    for i, nx in enumerate((-0.048, 0.022, 0.092), start=1):
        _add_slot_bay(bm_c, bm_s, bm_a, root, f"NIM_0{i}", i, "nim_ehwic",
                      nx, 0.0, fz, 0.060, 0.026, 0.110, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    # SMX_01 service module bay on right
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SMX_01", 4, "subslot",
                  0.172, 0.0, fz, 0.072, 0.030, 0.140, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.032, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.038, 0.0, 0.038), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["cisco_accent"])
    return _finalize_router_export(
        "cisco_isr_4300_1u", "cisco", "ISR 4300", "router", 1, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [-0.203, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [-0.115, 0.0, fz + 0.004], "face": "front", "distanceM": 0.22},
            "uplinks": {"center": [0.060, 0.0, fz + 0.004], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [-0.145, 0.018, fz + 0.001, 0.056, 0.0045], (0.18, 0.23, 0.29, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 2. Cisco ASR 1001-X 1U (SPA_BAY + fixed GE/SFP+ + dual PSU)
# ---------------------------------------------------------------------------
def build_cisco_asr_1001x_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.439, 0.460, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["cisco_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    C.add_box_to_bm(bm_a, 0.0045, 0.036, 0.0022, -0.214, 0.0, fz + 0.001)
    C.add_box_to_bm(bm_a, 0.160, 0.0022, 0.0014, 0.125, h * 0.5 - 0.003, fz + 0.0008)

    _add_status_leds(pal, root, -0.203, [("PWR", 0.012), ("STAT", 0.004), ("ACT", -0.004), ("ALRM", -0.012)], fz)
    # Prominent wide SPA_BAY on left-center
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SPA_BAY", 1, "subslot",
                  -0.112, 0.0, fz, 0.150, 0.028, 0.160, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")

    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.010, 0.0, fz, with_aux=True)
    # Fixed 6x GE RJ45 + 2x 10G SFP+ on right
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, 0.042, 0.0, fz, rj45_cols=3, sfp_cols=1, slot_num=0, start_port=1, sfp_media="sfp_plus")
    _add_straight_front_vents(bm_c, bm_s, 0.162, 0.0, fz, 0.088, 0.024, count=14)

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.033, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.056, -0.019, 0.019, 0.056), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["cisco_accent"])
    return _finalize_router_export(
        "cisco_asr_1001x_1u", "cisco", "ASR 1001-X", "router", 1, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [-0.203, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [0.072, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [-0.112, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [0.095, 0.018, fz + 0.001, 0.058, 0.0045], (0.17, 0.22, 0.28, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 3. Huawei AR6200 1U (SIC/WSIC slots + signature red accent)
# ---------------------------------------------------------------------------
def build_huawei_ar6200_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.442, 0.420, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["huawei_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Signature Huawei red vertical accent + thin lower edge bar
    C.add_box_to_bm(bm_a, 0.006, 0.034, 0.0024, -0.213, 0.0, fz + 0.001)
    C.add_box_to_bm(bm_a, 0.080, 0.0022, 0.0014, -0.170, -h * 0.5 + 0.003, fz + 0.0009)

    _add_status_leds(pal, root, -0.200, [("SYS", 0.012), ("PWR", 0.004), ("ALM", -0.004), ("RUN", -0.012)], fz)
    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.178, 0.0, fz, with_aux=False)

    # Fixed 10x GE RJ45 + 4x SFP+
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.148, 0.0, fz, rj45_cols=5, sfp_cols=2, slot_num=0, start_port=1, sfp_media="sfp_plus")

    # SIC_01..02 + WSIC_01..02 expansion bays
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_01", 1, "nim_ehwic",
                  -0.008, 0.0, fz, 0.052, 0.022, 0.100, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_02", 2, "nim_ehwic",
                  0.052, 0.0, fz, 0.052, 0.022, 0.100, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "WSIC_01", 3, "subslot",
                  0.130, 0.0, fz, 0.086, 0.024, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "WSIC_02", 4, "subslot",
                  0.194, 0.0, fz, 0.032, 0.024, 0.120, ["std_blank_slot"], "fru_std_blank_slot")

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.032, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.038, 0.0, 0.038), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["huawei_accent"])
    return _finalize_router_export(
        "huawei_ar6200_1u", "huawei", "NetEngine AR6200", "router", 1, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [-0.200, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [-0.095, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.095, 0.0, fz + 0.004], "face": "front", "distanceM": 0.26},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [-0.145, 0.018, fz + 0.001, 0.056, 0.0045], (0.24, 0.26, 0.30, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# Shared 8U core router chassis shell builder (Huawei NE40E & H3C CR16000)
# ---------------------------------------------------------------------------
def _build_core_router_chassis_8u(
    asset_key: str,
    vendor: str,
    family: str,
    body_key: str,
    face_key: str,
    accent_key: str,
    lod_color: tuple[float, float, float, float],
    render_thumbs: bool,
    tmp_dir: Path,
    preview_dir: Path | None,
) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    mat_body = pal[body_key]
    mat_face = pal[face_key]
    mat_accent = pal[accent_key]

    h = _nominal_h(8)  # 0.3547m
    body_w, body_d, bezel_d = 0.440, 0.480, 0.014
    rz = RAIL_Z - body_d
    fz = RAIL_Z + bezel_d

    bm_body = bmesh.new()
    bm_face = bmesh.new()
    bm_ear = bmesh.new()
    bm_cav = bmesh.new()
    bm_acc = bmesh.new()
    bm_gold = bmesh.new()

    wall = 0.012
    # Hollow chassis box with recessed dark midplane so empty bays show real depth
    C.add_box_to_bm(bm_body, body_w, wall, body_d, 0.0, h * 0.5 - wall * 0.5, RAIL_Z - body_d * 0.5)
    C.add_box_to_bm(bm_body, body_w, wall, body_d, 0.0, -h * 0.5 + wall * 0.5, RAIL_Z - body_d * 0.5)
    for s in (-1, 1):
        C.add_box_to_bm(bm_body, wall, h, body_d, s * (body_w * 0.5 - wall * 0.5), 0.0, RAIL_Z - body_d * 0.5)
    C.add_box_to_bm(bm_cav, body_w - 2 * wall, h - 2 * wall, 0.012, 0.0, 0.0, RAIL_Z - 0.165)
    C.add_box_to_bm(bm_body, body_w, h - 0.002, body_d - 0.175, 0.0, 0.0, rz + (body_d - 0.175) * 0.5)

    # Outer bezel frame & top brand header
    C.add_frame_ring_bm(bm_face, 0.0, -(RAIL_Z + bezel_d * 0.5), 0.0,
                        body_w + 0.003, h - 0.001, 0.412, h - 0.036, bezel_d, facing="+Z")
    C.add_box_to_bm(bm_face, body_w + 0.003, 0.024, bezel_d, 0.0, h * 0.5 - 0.012, RAIL_Z + bezel_d * 0.5)
    # Horizontal shelf separator between line cards and bottom PSU shelf
    C.add_box_to_bm(bm_face, body_w - 0.012, 0.008, 0.012, 0.0, -0.106, RAIL_Z + 0.006)
    # Vendor accent bar along header
    C.add_box_to_bm(bm_acc, 0.180, 0.0042, 0.0026, -0.112, h * 0.5 - 0.006, fz + 0.0014)

    # 19" Rack ears (EXACT 0.4826m outer width, inner face at Z = +0.420m)
    ear_w = (C.EAR_OUTER_W - body_w) * 0.5
    for s in (-1, 1):
        C.add_box_to_bm(bm_ear, ear_w, h - 0.001, 0.0055, s * (body_w * 0.5 + ear_w * 0.5), 0.0, RAIL_Z + 0.00275)
        for u in range(8):
            sy = (u - 3.5) * C.U_M
            C.add_screw(bm_ear, bm_cav, s * (C.HOLE_SPACING_X * 0.5), sy, RAIL_Z + 0.006, radius=0.0036, facing="+Z")

    # 6 horizontal card bays: MPU_A, MPU_B, LPU_01..04 (above PSU shelf)
    # Y range: +0.138 down to -0.088 => pitch 0.042m
    slot_defs = [
        ("MPU_A", 1, "mpu", ["std_network_mpu", "std_blank_slot"], "fru_std_network_mpu"),
        ("MPU_B", 2, "mpu", ["std_network_mpu", "std_blank_slot"], "fru_std_network_mpu"),
        ("LPU_01", 3, "lpu", ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_network_lpu_36xqsfp28", "std_blank_slot"], "fru_std_network_lpu_24xsfp28"),
        ("LPU_02", 4, "lpu", ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_network_lpu_36xqsfp28", "std_blank_slot"], "fru_std_network_lpu_36xqsfp28"),
        ("LPU_03", 5, "lpu", ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_network_lpu_36xqsfp28", "std_blank_slot"], "fru_std_blank_slot"),
        ("LPU_04", 6, "lpu", ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_network_lpu_36xqsfp28", "std_blank_slot"], "fru_std_blank_slot"),
    ]
    top_y = 0.126
    pitch = 0.0405
    for idx, (sid, snum, skind, accepted, def_fru) in enumerate(slot_defs):
        sy = top_y - idx * pitch
        if idx < len(slot_defs) - 1:
            C.add_box_to_bm(bm_ear, 0.412, 0.0028, 0.145, 0.0, sy - pitch * 0.5, RAIL_Z - 0.068)
        C.add_box_to_bm(bm_ear, 0.160, 0.011, 0.014, 0.0, sy, RAIL_Z - 0.152)
        C.add_anchor(f"{sid}_ANCHOR", 0.0, sy, RAIL_Z + 0.002, root, {
            "component_type": "slot_anchor",
            "slot_id": sid,
            "slot_number": snum,
            "slot_kind": skind,
            "orientation": "horizontal",
            "connection_face": "front",
            "slot_dims_m": [0.404, 0.036, 0.145],
            "accepted_fru_types": accepted,
            "default_fru_key": def_fru,
        })

    # Bottom front power shelf: PSU_1..4
    psu_y = -0.140
    psu_xs = (-0.1545, -0.0515, 0.0515, 0.1545)
    for pi, px in enumerate(psu_xs, start=1):
        if pi < 4:
            C.add_box_to_bm(bm_ear, 0.003, 0.054, 0.140, px + 0.0515, psu_y, RAIL_Z - 0.068)
        C.add_box_to_bm(bm_ear, 0.040, 0.014, 0.014, px, psu_y, RAIL_Z - 0.152)
        C.add_anchor(f"PSU_{pi}_ANCHOR", px, psu_y, RAIL_Z + 0.002, root, {
            "component_type": "slot_anchor",
            "slot_id": f"PSU_{pi}",
            "slot_number": pi,
            "slot_kind": "psu",
            "orientation": "horizontal",
            "connection_face": "front",
            "slot_dims_m": [0.096, 0.052, 0.140],
            "accepted_fru_types": ["std_psu_ac", "std_psu_dc"],
            "default_fru_key": "fru_std_psu_ac",
        })
        C.add_anchor(f"POWER_INLET_PSU{pi}_ANCHOR", px, psu_y, RAIL_Z + 0.006, root, {
            "component_type": "power_inlet_anchor",
            "psu_id": f"PSU_{pi}",
            "inlet_type": "c19",
            "feed_preference": "A" if pi <= 2 else "B",
            "connection_face": "front",
        })

    # Rear: SFU_01..02 switch fabric bays + 6 rotating fans in 2 trays (FAN_1, FAN_2)
    C.add_box_to_bm(bm_face, body_w - 0.008, h - 0.010, 0.008, 0.0, 0.0, rz - 0.004)
    for si, sy in enumerate((0.112, 0.064), start=1):
        C.add_frame_ring_bm(bm_ear, 0.0, -(rz - 0.008), sy, 0.360, 0.038, 0.348, 0.030, 0.006, facing="-Z")
        C.add_box_to_bm(bm_cav, 0.348, 0.030, 0.004, 0.0, sy, rz - 0.005)
        C.add_anchor(f"SFU_0{si}_ANCHOR", 0.0, sy, rz - 0.008, root, {
            "component_type": "slot_anchor",
            "slot_id": f"SFU_0{si}",
            "slot_number": si,
            "slot_kind": "sfu",
            "orientation": "horizontal",
            "connection_face": "rear",
            "slot_dims_m": [0.348, 0.030, 0.140],
            "accepted_fru_types": ["std_network_sfu", "std_blank_slot"],
            "default_fru_key": "fru_std_network_sfu",
        }, facing="-Z")

    for ti, ty in enumerate((-0.024, -0.106), start=1):
        C.add_anchor(f"FAN_{ti}_ANCHOR", 0.0, ty, rz - 0.008, root, {
            "component_type": "slot_anchor",
            "slot_id": f"FAN_{ti}",
            "slot_number": ti,
            "slot_kind": "fan",
            "orientation": "horizontal",
            "connection_face": "rear",
            "accepted_fru_types": ["std_fan_tray"],
            "default_fru_key": "fru_std_fan_tray",
        }, facing="-Z")
        for fi, fx in enumerate((-0.120, 0.0, 0.120), start=1):
            idx = (ti - 1) * 3 + fi
            C.add_fan_to_objects(f"ROT_FAN_0{idx}", fx, ty, rz - 0.009, 0.034, "Z",
                                 pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                                 parent=root, blades=7, with_guard=True)
        C.add_led(f"STATUS_LED_FAN_TRAY{ti}", 0.188, ty, rz - 0.010, 0.0055, 0.0036, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": "fan",
                      "module_id": f"FAN_TRAY_{ti}",
                      "connection_face": "rear",
                  })

    # Chassis front header status LEDs
    for ch, lx in [("SYS", 0.075), ("PWR", 0.100), ("FAN_CHASSIS", 0.125), ("ALM", 0.150), ("TEMP", 0.175)]:
        C.add_led(f"STATUS_LED_{ch}", lx, h * 0.5 - 0.012, fz + 0.0014, 0.005, 0.0036, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": "fan" if "FAN" in ch else ("alarm" if ch == "ALM" else ("power" if ch == "PWR" else "system")),
                      "module_id": ch,
                      "connection_face": "front",
                  })

    # Exactly 6 static materials on chassis
    C._finalize_bm_obj("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel_w=0.0018, bevel_segs=2, uv_scale=1.8)
    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0014, bevel_segs=2, uv_scale=2.0)
    C._finalize_bm_obj("GEO_RACK_EARS_GUIDES", bm_ear, pal["port_shield"], root, bevel_w=0.0008, bevel_segs=1, uv_scale=2.4)
    C._finalize_bm_obj("GEO_INNER_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_BRAND_ACCENT", bm_acc, mat_accent, root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_BACKPLANE_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)

    return _finalize_router_export(
        asset_key, vendor, family, "network_chassis", 8, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [0.125, h * 0.5 - 0.012, fz + 0.008], "face": "front", "distanceM": 0.18},
            "ports": {"center": [0.0, 0.024, fz + 0.008], "face": "front", "distanceM": 0.36},
            "uplinks": {"center": [0.0, 0.105, fz + 0.008], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, psu_y, fz + 0.008], "face": "front", "distanceM": 0.28},
        },
        [-0.140, h * 0.5 - 0.012, fz + 0.001, 0.120, 0.012], lod_color, render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 5. H3C MSR3600 1U (HIM/MIM/SIC bays + brushed silver faceplate)
# ---------------------------------------------------------------------------
def build_h3c_msr3600_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.440, 0.400, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["h3c_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Subtle H3C red left bar
    C.add_box_to_bm(bm_a, 0.004, 0.036, 0.0022, -0.214, 0.0, fz + 0.001)

    _add_status_leds(pal, root, -0.203, [("SYS", 0.012), ("PWR", 0.004), ("RUN", -0.004), ("ALM", -0.012)], fz)
    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.181, 0.0, fz, with_aux=False)
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.150, 0.0, fz, rj45_cols=4, sfp_cols=2, slot_num=0, start_port=1, sfp_media="sfp_plus")

    # HIM_01, MIM_01, SIC_01, SIC_02 bays
    _add_slot_bay(bm_c, bm_s, bm_a, root, "HIM_01", 1, "subslot",
                  -0.010, 0.0, fz, 0.068, 0.024, 0.110, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "MIM_01", 2, "subslot",
                  0.064, 0.0, fz, 0.064, 0.024, 0.110, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_01", 3, "nim_ehwic",
                  0.130, 0.0, fz, 0.048, 0.020, 0.095, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_02", 4, "nim_ehwic",
                  0.186, 0.0, fz, 0.048, 0.020, 0.095, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.032, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.038, 0.0, 0.038), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["h3c_accent"])
    return _finalize_router_export(
        "h3c_msr3600_1u", "h3c", "MSR3600", "router", 1, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [-0.203, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [-0.105, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.064, 0.0, fz + 0.004], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [-0.145, 0.018, fz + 0.001, 0.056, 0.0045], (0.50, 0.54, 0.59, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 7. Ruijie RSR30 1U (blue-grey angled vent styling + expansion bays)
# ---------------------------------------------------------------------------
def build_ruijie_rsr30_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.440, 0.400, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["ruijie_face"], pal["port_shield"], pal["cavity_dark"], vent_style="angled")

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Signature Ruijie bright blue indicator bar
    C.add_box_to_bm(bm_a, 0.005, 0.036, 0.0024, -0.214, 0.0, fz + 0.001)
    C.add_box_to_bm(bm_a, 0.418, 0.0018, 0.0012, 0.0, -h * 0.5 + 0.003, fz + 0.0008)

    _add_status_leds(pal, root, -0.203, [("SYS", 0.012), ("PWR", 0.004), ("LINK", -0.004), ("ALM", -0.012)], fz)
    # Distinctive angled vent louver cluster on left
    _add_angled_front_vents(bm_c, bm_s, -0.172, 0.0, fz, 0.042, 0.026, count=6)

    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.132, 0.0, fz, with_aux=False)
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.104, 0.0, fz, rj45_cols=4, sfp_cols=2, slot_num=0, start_port=1, sfp_media="sfp_plus")

    # Expansion bays: SIC_01, SIC_02, MIM_01
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_01", 1, "nim_ehwic",
                  0.036, 0.0, fz, 0.052, 0.022, 0.100, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "SIC_02", 2, "nim_ehwic",
                  0.098, 0.0, fz, 0.052, 0.022, 0.100, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "MIM_01", 3, "subslot",
                  0.170, 0.0, fz, 0.070, 0.026, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.032, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.038, 0.0, 0.038), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["ruijie_accent"])
    return _finalize_router_export(
        "ruijie_rsr30_1u", "ruijie", "RSR30", "router", 1, body_d, "front_to_back", "pending_verification",
        {
            "leds": {"center": [-0.203, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [-0.060, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.100, 0.0, fz + 0.004], "face": "front", "distanceM": 0.26},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [-0.145, 0.018, fz + 0.001, 0.056, 0.0045], (0.21, 0.30, 0.40, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 8. Generic Router 1U
# ---------------------------------------------------------------------------
def build_generic_router_1u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.440, 0.400, 0.014
    h, fz, rz = _build_box_router_shell(root, 1, body_w, body_d, bezel_d, pal["generic_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    C.add_box_to_bm(bm_a, 0.004, 0.032, 0.002, -0.214, 0.0, fz + 0.001)
    _add_status_leds(pal, root, -0.203, [("SYS", 0.012), ("PWR", 0.004), ("ALM", -0.004)], fz)
    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.180, 0.0, fz, with_aux=False)
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.148, 0.0, fz, rj45_cols=4, sfp_cols=2, slot_num=0, start_port=1, sfp_media="sfp_plus")

    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_01", 1, "nim_ehwic",
                  0.042, 0.0, fz, 0.072, 0.024, 0.110, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_02", 2, "nim_ehwic",
                  0.130, 0.0, fz, 0.072, 0.024, 0.110, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")
    _add_straight_front_vents(bm_c, bm_s, 0.194, 0.0, fz, 0.028, 0.024, count=5)

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.032, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.038, 0.0, 0.038), fan_y=0.0, fan_r=0.014)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["generic_accent"])
    return _finalize_router_export(
        "generic_router_1u", "generic", "Generic Router 1U", "router", 1, body_d, "front_to_back", "generic_standard",
        {
            "leds": {"center": [-0.203, 0.0, fz + 0.004], "face": "front", "distanceM": 0.14},
            "ports": {"center": [-0.105, 0.0, fz + 0.004], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.085, 0.0, fz + 0.004], "face": "front", "distanceM": 0.26},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        [-0.145, 0.018, fz + 0.001, 0.056, 0.0045], (0.27, 0.30, 0.34, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 9. Generic Router 2U (multi-U to eliminate stretching)
# ---------------------------------------------------------------------------
def build_generic_router_2u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.440, 0.450, 0.014
    h, fz, rz = _build_box_router_shell(root, 2, body_w, body_d, bezel_d, pal["generic_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    C.add_box_to_bm(bm_a, 0.0045, h - 0.014, 0.002, -0.214, 0.0, fz + 0.001)
    _add_status_leds(pal, root, -0.203, [("SYS", 0.022), ("PWR", 0.012), ("FAN", 0.002), ("ALM", -0.008)], fz)
    _add_mgmt_cluster(bm_s, bm_c, bm_r, bm_g, pal, root, -0.178, 0.016, fz, with_aux=True)
    _add_fixed_rj45_sfp_row(bm_s, bm_c, bm_r, bm_g, pal, root, -0.130, -0.018, fz, rj45_cols=6, sfp_cols=2, slot_num=0, start_port=1, sfp_media="sfp_plus")

    # 2x2 NIM expansion bay grid
    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_01", 1, "nim_ehwic",
                  0.056, 0.020, fz, 0.118, 0.028, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_02", 2, "nim_ehwic",
                  0.056, -0.020, fz, 0.118, 0.028, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_router_nim")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_03", 3, "nim_ehwic",
                  0.168, 0.020, fz, 0.082, 0.028, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")
    _add_slot_bay(bm_c, bm_s, bm_a, root, "NIM_04", 4, "nim_ehwic",
                  0.168, -0.020, fz, 0.082, 0.028, 0.120, ["std_router_nim", "std_blank_slot"], "fru_std_blank_slot")

    _add_straight_front_vents(bm_c, bm_s, -0.072, 0.020, fz, 0.110, 0.026, count=16)

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.052, psu_y=0.0, psu_xs=(-0.158, 0.158),
                                fan_xs=(-0.068, 0.0, 0.068), fan_y=0.0, fan_r=0.026)

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["generic_accent"])
    return _finalize_router_export(
        "generic_router_2u", "generic", "Generic Router 2U", "router", 2, body_d, "front_to_back", "generic_standard",
        {
            "leds": {"center": [-0.203, 0.010, fz + 0.004], "face": "front", "distanceM": 0.16},
            "ports": {"center": [-0.090, -0.018, fz + 0.004], "face": "front", "distanceM": 0.26},
            "uplinks": {"center": [0.110, 0.0, fz + 0.004], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.30},
        },
        [-0.145, 0.035, fz + 0.001, 0.060, 0.006], (0.27, 0.30, 0.34, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


# ---------------------------------------------------------------------------
# 10. Generic Router 4U (multi-U modular router)
# ---------------------------------------------------------------------------
def build_generic_router_4u(render_thumbs: bool, tmp_dir: Path, preview_dir: Path | None) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = make_router_palette()
    body_w, body_d, bezel_d = 0.440, 0.500, 0.014
    h, fz, rz = _build_box_router_shell(root, 4, body_w, body_d, bezel_d, pal["generic_face"], pal["port_shield"], pal["cavity_dark"])

    bm_s, bm_c, bm_r, bm_g, bm_a = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    C.add_box_to_bm(bm_a, 0.005, h - 0.018, 0.0022, -0.214, 0.0, fz + 0.001)
    C.add_box_to_bm(bm_a, 0.240, 0.0032, 0.0018, -0.070, h * 0.5 - 0.005, fz + 0.001)

    _add_status_leds(pal, root, h * 0.5 - 0.011, [("SYS", 0.115), ("PWR", 0.135), ("FAN", 0.155), ("ALM", 0.175)], fz, horizontal=True)

    # 2x MPU + 4x LPU horizontal modular bays (2x3 grid for balanced 4U density)
    bays = [
        ("MPU_A", 1, "mpu", -0.100, 0.048, 0.186, 0.032, ["std_network_mpu", "std_blank_slot"], "fru_std_network_mpu"),
        ("MPU_B", 2, "mpu", 0.100, 0.048, 0.186, 0.032, ["std_network_mpu", "std_blank_slot"], "fru_std_network_mpu"),
        ("LPU_01", 3, "lpu", -0.100, 0.004, 0.186, 0.034, ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_blank_slot"], "fru_std_network_lpu_24xsfp28"),
        ("LPU_02", 4, "lpu", 0.100, 0.004, 0.186, 0.034, ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_blank_slot"], "fru_std_network_lpu_48xrj45"),
        ("LPU_03", 5, "lpu", -0.100, -0.042, 0.186, 0.034, ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_blank_slot"], "fru_std_blank_slot"),
        ("LPU_04", 6, "lpu", 0.100, -0.042, 0.186, 0.034, ["std_network_lpu_48xrj45", "std_network_lpu_24xsfp28", "std_blank_slot"], "fru_std_blank_slot"),
    ]
    for sid, snum, skind, bx, by, bw, bh, acc, dfru in bays:
        _add_slot_bay(bm_c, bm_s, bm_a, root, sid, snum, skind, bx, by, fz, bw, bh, 0.150, acc, dfru)

    # Bottom airflow intake strip
    _add_straight_front_vents(bm_c, bm_s, 0.0, -0.072, fz, 0.386, 0.014, count=42)

    _add_rear_dual_psu_and_fans(bm_s, bm_c, bm_r, bm_g, bm_a, pal, root, rz,
                                psu_h=0.058, psu_y=-0.044, psu_xs=(-0.150, 0.150),
                                fan_xs=(-0.132, -0.044, 0.044, 0.132), fan_y=0.038, fan_r=0.036, inlet_type="c19")

    _finalize_box_meshes(root, bm_s, bm_c, bm_r, bm_g, bm_a, pal, pal["generic_accent"])
    return _finalize_router_export(
        "generic_router_4u", "generic", "Generic Router 4U", "router", 4, body_d, "front_to_back", "generic_standard",
        {
            "leds": {"center": [0.145, h * 0.5 - 0.011, fz + 0.006], "face": "front", "distanceM": 0.18},
            "ports": {"center": [0.0, 0.004, fz + 0.006], "face": "front", "distanceM": 0.32},
            "uplinks": {"center": [0.0, 0.048, fz + 0.006], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, -0.044, rz - 0.010], "face": "rear", "distanceM": 0.32},
        },
        [-0.145, h * 0.5 - 0.011, fz + 0.001, 0.080, 0.008], (0.27, 0.30, 0.34, 1.0), render_thumbs, tmp_dir, preview_dir,
    )


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    render_thumbs = "--no-thumbs" not in argv
    preview_dir: Path | None = None
    if "--preview-dir" in argv:
        idx = argv.index("--preview-dir")
        if idx + 1 < len(argv):
            preview_dir = Path(argv[idx + 1])

    tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp_routers"
    # Build all 10 Phase 3 router assets
    results = [
        build_cisco_isr_4300_1u(render_thumbs, tmp_dir, preview_dir),
        build_cisco_asr_1001x_1u(render_thumbs, tmp_dir, preview_dir),
        build_huawei_ar6200_1u(render_thumbs, tmp_dir, preview_dir),
        _build_core_router_chassis_8u(
            "huawei_ne40e_chassis_8u", "huawei", "NetEngine NE40E",
            "cisco_body", "huawei_face", "huawei_accent",
            (0.24, 0.26, 0.30, 1.0), render_thumbs, tmp_dir, preview_dir,
        ),
        build_h3c_msr3600_1u(render_thumbs, tmp_dir, preview_dir),
        _build_core_router_chassis_8u(
            "h3c_cr16000_chassis_8u", "h3c", "CR16000",
            "h3c_body", "h3c_face", "h3c_accent",
            (0.50, 0.54, 0.59, 1.0), render_thumbs, tmp_dir, preview_dir,
        ),
        build_ruijie_rsr30_1u(render_thumbs, tmp_dir, preview_dir),
        build_generic_router_1u(render_thumbs, tmp_dir, preview_dir),
        build_generic_router_2u(render_thumbs, tmp_dir, preview_dir),
        build_generic_router_4u(render_thumbs, tmp_dir, preview_dir),
    ]
    print(f"Built {len(results)} Phase 3 router assets:")
    for r in results:
        print(f"  - {r['asset_key']}: dims={r['dims']}")


if __name__ == "__main__":
    main()
