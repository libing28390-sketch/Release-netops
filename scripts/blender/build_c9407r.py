"""Build cisco_catalyst_9407r_chassis_10u.glb (EMPTY 10U chassis) + 6 modular FRUs:
  - fru_cisco_c9400_sup.glb    (Supervisor engine, Slots 3-4)
  - fru_cisco_c9400_lc48ux.glb (48x mGig RJ45 linecard)
  - fru_cisco_c9400_lc48s.glb  (48x SFP linecard)
  - fru_cisco_c9400_lc36cq.glb (36x 100G QSFP28 linecard)
  - fru_cisco_c9400_blank.glb  (Empty slot blanking panel)
  - fru_cisco_c9400_psu.glb    (3200W AC PSU bay module)

Fixes old duplicate STATUS_LED_FAN x5 bug: unique STATUS_LED_SYS, STATUS_LED_PWR,
STATUS_LED_FAN_CHASSIS, STATUS_LED_ALM, STATUS_LED_TEMP + rear STATUS_LED_FAN_TRAY1/2.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

CHASSIS_KEY = "cisco_catalyst_9407r_chassis_10u"
HEIGHT_U = 10
H_10U = HEIGHT_U * C.U_M - 0.0009  # 0.4436m
BODY_W = 0.439
BODY_D = 0.414
BEZEL_D = 0.014
RAIL_Z = C.RAIL_FACE_Z  # 0.420m
FRU_W = 0.410
FRU_H = 0.0446
FRU_FACE_D = 0.006
FRU_CARD_D = 0.140
PSU_W = 0.098
PSU_H = 0.056

SLOT_PITCH = 0.0488
SLOT_TOP_Y = 0.1755
SLOT_DEFAULTS = [
    (1, "lpu", "fru_cisco_c9400_lc48ux"),
    (2, "lpu", "fru_cisco_c9400_lc48s"),
    (3, "mpu", "fru_cisco_c9400_sup"),
    (4, "mpu", "fru_cisco_c9400_sup"),
    (5, "lpu", "fru_cisco_c9400_lc48s"),
    (6, "lpu", "fru_cisco_c9400_blank"),
    (7, "lpu", "fru_cisco_c9400_lc36cq"),
]
PSU_XS = [-0.1545, -0.0515, 0.0515, 0.1545]
PSU_Y = -0.180


def _fru_base_frame(root: bpy.types.Object, pal: dict[str, bpy.types.Material],
                    w: float, h: float, face_mat: bpy.types.Material,
                    accent_mat: bpy.types.Material) -> tuple[bmesh.types.BMesh, bmesh.types.BMesh, bmesh.types.BMesh, bmesh.types.BMesh]:
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    bm_face, bm_acc = bmesh.new(), bmesh.new()
    # Lock plane strictly at Z=0; faceplate extends Z=0..+0.006; card PCB extends -FRU_CARD_D..0 inside chassis!
    C.add_box_to_bm(bm_face, w, h, FRU_FACE_D, 0.0, 0.0, FRU_FACE_D * 0.5)
    C.add_box_to_bm(bm_res, w - 0.022, h - 0.008, FRU_CARD_D, 0.0, 0.0, -FRU_CARD_D * 0.5)
    # Twin pivot ejector levers & thumbscrews
    for s in (-1, 1):
        hx = s * (w * 0.5 - 0.008)
        C.add_box_to_bm(bm_res, 0.013, h - 0.004, 0.008, hx, 0.0, FRU_FACE_D + 0.004)
        C.add_box_to_bm(bm_acc, 0.008, h * 0.66, 0.009, hx, 0.0, FRU_FACE_D + 0.010)
        C.add_screw(bm_shield, bm_cav, s * (w * 0.5 - 0.021), 0.0, FRU_FACE_D + 0.001, radius=0.0032, facing="+Z")
    C._finalize_bm_obj("GEO_FRU_FACE", bm_face, face_mat, root, bevel_w=0.0012, bevel_segs=2)
    C._finalize_bm_obj("GEO_FRU_EJECTORS", bm_acc, pal["port_shield"], root, bevel_w=0.0008, bevel_segs=1)
    return bm_shield, bm_cav, bm_res, bm_gold


def _finish_fru(asset_key: str, category: str, w: float, h: float, d: float,
                bm_shield: bmesh.types.BMesh, bm_cav: bmesh.types.BMesh,
                bm_res: bmesh.types.BMesh, bm_gold: bmesh.types.BMesh,
                pal: dict[str, bpy.types.Material], root: bpy.types.Object,
                label_png: str | None = None, export: bool = True) -> None:
    C._finalize_bm_obj("GEO_FRU_SHIELD", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_FRU_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_FRU_RESIN", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_FRU_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "cisco",
        "family": "Catalyst 9400",
        "category": category,
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "module",
        "dimensionsM": [w, h, d],
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "side_to_side",
        "dimensionStatus": "verified_official",
    }
    C.set_scene_extras(extras)
    C.save_blend(f"network/fru/{asset_key}.blend")
    if export:
        C.export_glb(f"{asset_key}.glb")


def build_fru_sup(export: bool = True) -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    s, c, r, g = _fru_base_frame(root, pal, FRU_W, FRU_H, pal["galv_steel"], pal["cisco_accent"])
    # Status LEDs
    for ch, lx in [("SYS", -0.172), ("ACT", -0.160), ("STAT", -0.148)]:
        C.add_led(f"STATUS_LED_{ch}_SUP", lx, 0.0, FRU_FACE_D + 0.0012, 0.004, 0.003, 0.002,
                  pal["led_status_off"], root, {"component_type": "status_led", "led_channel": ch.lower(), "connection_face": "front"})
    # Console RJ45, MGMT RJ45, USB, 2x SFP+ uplinks
    for idx, (kind, px, media) in enumerate([
        ("rj45", -0.118, "console_rj45"),
        ("rj45", -0.094, "mgmt_rj45"),
        ("usb", -0.072, "usb"),
        ("sfp", -0.044, "sfp_plus"),
        ("sfp", -0.022, "sfp_plus"),
    ]):
        w_p = 0.014 if kind == "rj45" else 0.0124
        h_p = 0.0115 if kind == "rj45" else (0.0068 if kind == "usb" else 0.0086)
        C.add_connector_to_bm(s, c, r, g, kind, px, -0.002, FRU_FACE_D + 0.0006, w_p, h_p, depth=0.009)
        C.add_anchor(f"PORT_ANCHOR_FRONT_SUP_{idx + 1}", px, -0.002, FRU_FACE_D + 0.003, root, {
            "component_type": "port_anchor", "slot": 3, "subslot": 0, "port_index": idx + 1,
            "media": media, "connection_face": "front", "plug_insert_depth_m": 0.008,
        })
    # Ventilated grille panel on right side
    C.add_box_to_bm(c, 0.168, 0.024, 0.0016, 0.092, -0.002, FRU_FACE_D + 0.0004)
    for i in range(26):
        C.add_box_to_bm(s, 0.0016, 0.022, 0.0012, 0.012 + i * 0.0064, -0.002, FRU_FACE_D + 0.001)
    _finish_fru("fru_cisco_c9400_sup", "fru_mpu", FRU_W, FRU_H, FRU_CARD_D, s, c, r, g, pal, root, "silk_fru_sup.png", export)


def build_fru_lc_48(asset_key: str, kind: str, media: str, label_png: str, export: bool = True) -> None:
    """Build equal-width 48-port linecards (lc48ux RJ45 or lc48s SFP)."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    s, c, r, g = _fru_base_frame(root, pal, FRU_W, FRU_H, pal["cisco_body"], pal["cisco_accent"])
    C.add_led("STATUS_LED_LC", -0.174, 0.0, FRU_FACE_D + 0.0012, 0.004, 0.003, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "system", "connection_face": "front"})
    # 4 banks x 6 cols x 2 rows = 48 EQUAL-WIDTH ports!
    cw = 0.0130 if kind == "rj45" else 0.0114
    ch = 0.0108 if kind == "rj45" else 0.0080
    pitch = 0.0142 if kind == "rj45" else 0.0128
    bank_gap = 0.0075
    bank_span = 5 * pitch
    total_w = 4 * bank_span + 3 * bank_gap
    x0 = -total_w * 0.5 + 0.012
    for bi in range(4):
        bstart = x0 + bi * (bank_span + bank_gap)
        for col in range(6):
            px = bstart + col * pitch
            for ri, sign in enumerate((1, -1)):
                port = bi * 12 + col * 2 + ri + 1
                py = -0.002 + sign * (0.0076 if kind == "rj45" else 0.0066)
                C.add_connector_to_bm(s, c, r, g, kind, px, py, FRU_FACE_D + 0.0008, cw, ch, depth=0.009, latch_top=(sign < 0))
                C.add_anchor(f"PORT_ANCHOR_FRONT_LC_{port}", px, py, FRU_FACE_D + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": media, "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_LC_{port}", px, -0.002 + sign * 0.0156, FRU_FACE_D + 0.0012,
                          0.0026, 0.0016, 0.002, pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": 1, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })
    _finish_fru(asset_key, "fru_lpu", FRU_W, FRU_H, FRU_CARD_D, s, c, r, g, pal, root, label_png, export)


def build_fru_lc36cq(export: bool = True) -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    s, c, r, g = _fru_base_frame(root, pal, FRU_W, FRU_H, pal["cisco_body"], pal["amber_accent"])
    C.add_led("STATUS_LED_LC", -0.174, 0.0, FRU_FACE_D + 0.0012, 0.004, 0.003, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "system", "connection_face": "front"})
    # 18 cols x 2 rows = 36 EQUAL-WIDTH 100G QSFP28 cages (17.2mm each!)
    pitch = 0.0188
    x0 = -8.5 * pitch + 0.010
    for col in range(18):
        px = x0 + col * pitch
        for ri, sign in enumerate((1, -1)):
            port = col * 2 + ri + 1
            py = -0.002 + sign * 0.0070
            C.add_connector_to_bm(s, c, r, g, "qsfp28", px, py, FRU_FACE_D + 0.0008, 0.0170, 0.0082, depth=0.010, latch_top=(sign < 0))
            C.add_anchor(f"PORT_ANCHOR_FRONT_LC_{port}", px, py, FRU_FACE_D + 0.003, root, {
                "component_type": "port_anchor", "slot": 7, "subslot": 0, "port_index": port,
                "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
            })
            C.add_led(f"PORT_LED_LC_{port}", px, -0.002 + sign * 0.0148, FRU_FACE_D + 0.0012,
                      0.0030, 0.0016, 0.002, pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": 7, "subslot": 0,
                          "port_index": port, "connection_face": "front",
                      })
    _finish_fru("fru_cisco_c9400_lc36cq", "fru_lpu", FRU_W, FRU_H, FRU_CARD_D, s, c, r, g, pal, root, "silk_fru_lc36cq.png", export)


def build_fru_blank(export: bool = True) -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    s, c, r, g = _fru_base_frame(root, pal, FRU_W, FRU_H, pal["cisco_face"], pal["polymer_dark"])
    # Subtle stamped EMI louvers
    for i in range(44):
        C.add_box_to_bm(c, 0.004, 0.018, 0.001, -0.155 + i * 0.0072, 0.0, FRU_FACE_D + 0.0004)
    _finish_fru("fru_cisco_c9400_blank", "fru_blank", FRU_W, FRU_H, 0.030, s, c, r, g, pal, root, None, export)


def build_fru_psu(export: bool = True) -> None:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    s, c, r, g = _fru_base_frame(root, pal, PSU_W, PSU_H, pal["galv_steel"], pal["cisco_accent"])
    # IEC C19/C20-style front power inlet + fan grille + status LED
    C.add_connector_to_bm(s, c, r, g, "c14", -0.016, -0.004, FRU_FACE_D + 0.0008, 0.028, 0.020, depth=0.010)
    C.add_anchor("POWER_INLET_PSU_ANCHOR", -0.016, -0.004, FRU_FACE_D + 0.004, root, {
        "component_type": "power_inlet_anchor", "psu_id": "PSU_MOD",
        "inlet_type": "c19", "feed_preference": "A", "connection_face": "front",
    })
    C.add_led("STATUS_LED_PWR", 0.024, 0.014, FRU_FACE_D + 0.0015, 0.006, 0.004, 0.002,
              pal["led_status_off"], root, {"component_type": "status_led", "led_channel": "power", "connection_face": "front"})
    # Cooling vent slots
    for i in range(5):
        C.add_box_to_bm(c, 0.0032, 0.022, 0.001, 0.012 + i * 0.0052, -0.008, FRU_FACE_D + 0.0004)
    _finish_fru("fru_cisco_c9400_psu", "fru_psu", PSU_W, PSU_H, FRU_CARD_D, s, c, r, g, pal, root, "silk_fru_psu.png", export)


def build_c9407r_chassis(export: bool = True, render_thumbs: bool = False) -> dict:
    """Empty 10U Cisco Catalyst 9407R chassis with horizontal SLOT_01..07_ANCHOR + PSU_1..4_ANCHOR."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    bm_body, bm_face, bm_ear, bm_cav, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    rz = RAIL_Z - BODY_D
    fz = RAIL_Z + BEZEL_D

    # Hollow chassis body (top, bottom, left, right walls + midplane back so empty bays have REAL depth!)
    wall = 0.012
    C.add_box_to_bm(bm_body, BODY_W, wall, BODY_D, 0.0, H_10U * 0.5 - wall * 0.5, RAIL_Z - BODY_D * 0.5)
    C.add_box_to_bm(bm_body, BODY_W, wall, BODY_D, 0.0, -H_10U * 0.5 + wall * 0.5, RAIL_Z - BODY_D * 0.5)
    for side in (-1, 1):
        C.add_box_to_bm(bm_body, wall, H_10U, BODY_D, side * (BODY_W * 0.5 - wall * 0.5), 0.0, RAIL_Z - BODY_D * 0.5)
    # Recessed inner dark cavity midplane at Z = RAIL_Z - 0.165m (real card guides visible inside!)
    C.add_box_to_bm(bm_cav, BODY_W - 2 * wall, H_10U - 2 * wall, 0.012, 0.0, 0.0, RAIL_Z - 0.165)
    # Rear chassis housing block behind midplane
    C.add_box_to_bm(bm_body, BODY_W, H_10U - 0.002, BODY_D - 0.175, 0.0, 0.0, rz + (BODY_D - 0.175) * 0.5)

    # Outer front bezel frame wrapping the 7-slot opening & 4-PSU power shelf
    C.add_frame_ring_bm(bm_face, 0.0, -(RAIL_Z + BEZEL_D * 0.5), 0.0,
                        BODY_W + 0.003, H_10U - 0.001, FRU_W + 0.004, H_10U - 0.036, BEZEL_D, facing="+Z")
    # Solid header strip above Slot 1 for brand badge & unique chassis status LEDs
    C.add_box_to_bm(bm_face, BODY_W + 0.003, 0.024, BEZEL_D, 0.0, H_10U * 0.5 - 0.012, RAIL_Z + BEZEL_D * 0.5)
    # Horizontal bar separating Slot 7 from bottom Power Shelf
    C.add_box_to_bm(bm_face, BODY_W - 0.012, 0.008, 0.012, 0.0, -0.146, RAIL_Z + 0.006)
    # Subtle Cisco cyan top accent bar
    C.add_box_to_bm(bm_acc, 0.250, 0.004, 0.003, 0.08, H_10U * 0.5 - 0.006, fz + 0.0015)

    # 19" rack ears (outer width 0.4826m, rear inner face STRICTLY Z = +0.420m!)
    ear_w = (C.EAR_OUTER_W - BODY_W) * 0.5
    for s in (-1, 1):
        C.add_box_to_bm(bm_ear, ear_w, H_10U - 0.001, 0.0055, s * (BODY_W * 0.5 + ear_w * 0.5), 0.0, RAIL_Z + 0.00275)
        for u in range(HEIGHT_U):
            sy = (u - (HEIGHT_U - 1) * 0.5) * C.U_M
            C.add_screw(bm_ear, bm_cav, s * (C.HOLE_SPACING_X * 0.5), sy, RAIL_Z + 0.006, radius=0.0036, facing="+Z")

    # Slot guides & empty SLOT_01..07_ANCHOR (Slots 3-4 centered dual SUP!)
    for slot_num, kind, default_fru in SLOT_DEFAULTS:
        sy = SLOT_TOP_Y - (slot_num - 1) * SLOT_PITCH
        # Card divider flange between slots
        if slot_num < 7:
            C.add_box_to_bm(bm_ear, FRU_W + 0.004, 0.0028, 0.140, 0.0, sy - SLOT_PITCH * 0.5, RAIL_Z - 0.068)
        # Backplane connector strip deep inside empty slot cavity
        C.add_box_to_bm(bm_ear, 0.160, 0.012, 0.016, 0.0, sy, RAIL_Z - 0.152)
        C.add_anchor(f"SLOT_{slot_num:02d}_ANCHOR", 0.0, sy, RAIL_Z + 0.002, root, {
            "component_type": "slot_anchor",
            "slot_id": f"SLOT_{slot_num:02d}",
            "slot_number": slot_num,
            "slot_kind": kind,
            "orientation": "horizontal",
            "connection_face": "front",
            "slot_dims_m": [FRU_W, FRU_H, FRU_CARD_D],
            "accepted_fru_types": ["cisco_c9400_sup"] if kind == "mpu" else [
                "cisco_c9400_lc48ux", "cisco_c9400_lc48s", "cisco_c9400_lc36cq", "cisco_c9400_blank",
            ],
            "default_fru_key": default_fru,
        })

    # Bottom Power Shelf dividers & PSU_1..4_ANCHOR
    for idx, px in enumerate(PSU_XS, start=1):
        if idx < 4:
            C.add_box_to_bm(bm_ear, 0.003, PSU_H, 0.140, px + 0.0515, PSU_Y, RAIL_Z - 0.068)
        C.add_box_to_bm(bm_ear, 0.040, 0.014, 0.016, px, PSU_Y, RAIL_Z - 0.152)
        C.add_anchor(f"PSU_{idx}_ANCHOR", px, PSU_Y, RAIL_Z + 0.002, root, {
            "component_type": "slot_anchor",
            "slot_id": f"PSU_{idx}",
            "slot_number": idx,
            "slot_kind": "psu",
            "orientation": "horizontal",
            "connection_face": "front",
            "slot_dims_m": [PSU_W, PSU_H, FRU_CARD_D],
            "accepted_fru_types": ["cisco_c9400_psu"],
            "default_fru_key": "fru_cisco_c9400_psu",
        })

    # UNIQUE Chassis Status LEDs (fixes old duplicate STATUS_LED_FAN x5 bug!)
    for ch, lx in [
        ("SYS", 0.070),
        ("PWR", 0.095),
        ("FAN_CHASSIS", 0.120),
        ("ALM", 0.145),
        ("TEMP", 0.170),
    ]:
        C.add_led(f"STATUS_LED_{ch}", lx, H_10U * 0.5 - 0.012, fz + 0.0012, 0.0052, 0.0038, 0.0022,
                  pal["led_status_off"], root, {
                      "component_type": "status_led",
                      "led_channel": "fan" if "FAN" in ch else ("alarm" if ch == "ALM" else ("power" if ch == "PWR" else "system")),
                      "module_id": ch,
                      "connection_face": "front",
                  })

    # Rear fan tray: 8 x 92mm axial fans (4x2 grid) + unique fan tray status LEDs
    C.add_box("GEO_REAR_FAN_TRAY", BODY_W - 0.006, H_10U - 0.010, 0.010, 0.0, 0.0, rz - 0.005,
              pal["cisco_face"], parent=root, bevel=0.0015)
    idx = 1
    for fi_i, fy in enumerate((0.096, -0.096)):
        for fx in (-0.150, -0.050, 0.050, 0.150):
            C.add_fan_to_objects(f"ROT_FAN_0{idx}", fx, fy, rz - 0.010, 0.038, "Z",
                                 pal["cavity_dark"], pal["galv_steel"], pal["galv_steel"], pal["cavity_dark"],
                                 parent=root, blades=7, with_guard=True)
            idx += 1
    for ti, ty in enumerate((0.180, -0.180), start=1):
        C.add_led(f"STATUS_LED_FAN_TRAY{ti}", 0.190, ty, rz - 0.011, 0.006, 0.004, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "fan",
                      "module_id": f"FAN_TRAY_{ti}", "connection_face": "rear",
                  })

    C._finalize_bm_obj("GEO_CHASSIS_BODY", bm_body, pal["cisco_body"], root, bevel_w=0.0018, bevel_segs=2, uv_scale=1.8)
    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, pal["cisco_face"], root, bevel_w=0.0016, bevel_segs=2, uv_scale=2.0)
    C._finalize_bm_obj("GEO_RACK_EARS_GUIDES", bm_ear, pal["galv_steel"], root, bevel_w=0.0008, bevel_segs=1, uv_scale=2.4)
    C._finalize_bm_obj("GEO_INNER_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_BRAND_ACCENT", bm_acc, pal["cisco_accent"], root, bevel_w=0.0, weighted_normal=False)

    badge_mat = C.make_label_material("MAT_C9407R_BADGE", "silk_cisco_c9407r_badge.png")
    C.add_quad_label("BADGE_PLATE_BRAND", 0.140, 0.016, -0.130, H_10U * 0.5 - 0.012, fz + 0.0015, badge_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": CHASSIS_KEY,
        "assetVersion": "3.1.0",
        "vendor": "cisco",
        "family": "Catalyst 9400",
        "category": "network_chassis",
        "lodTier": "LOD0",
        "heightU": HEIGHT_U,
        "widthClass": "full_19in",
        "dimensionsM": [C.EAR_OUTER_W, H_10U, BODY_D],
        "chassisBodyDepthM": BODY_D,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "side_to_side",
        "dimensionStatus": "verified_official",
        "focusZones": {
            "leds": {"center": [0.120, H_10U * 0.5 - 0.012, fz + 0.008], "face": "front", "distanceM": 0.18},
            "ports": {"center": [0.0, 0.030, fz + 0.008], "face": "front", "distanceM": 0.34},
            "uplinks": {"center": [0.0, 0.055, fz + 0.008], "face": "front", "distanceM": 0.24},
            "psu": {"center": [0.0, PSU_Y, fz + 0.008], "face": "front", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.143, H_10U * 0.5 - 0.012, fz + 0.001, 0.120, 0.012],
    }
    C.set_scene_extras(extras)
    C.save_blend(f"network/switches/{CHASSIS_KEY}.blend")

    if export:
        _, mn, mx, exact_dims = C.export_glb(f"{CHASSIS_KEY}.glb")
        exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
        if render_thumbs:
            tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
            C.render_asset_thumbnails_png(CHASSIS_KEY, exact_center, tuple(exact_dims), tmp_dir)
        C.export_lod_proxy_glb(
            f"{CHASSIS_KEY}.glb", "LOD1",
            tuple(exact_dims), exact_center,
            (0.18, 0.23, 0.29, 1.0), extras, front_label="silk_cisco_c9407r_badge.png",
        )
        C.export_lod_proxy_glb(
            f"{CHASSIS_KEY}.glb", "LOD2",
            tuple(exact_dims), exact_center,
            (0.18, 0.23, 0.29, 1.0), extras,
        )
    return extras


def main() -> None:
    build_fru_sup(export=True)
    build_fru_lc_48("fru_cisco_c9400_lc48ux", "rj45", "rj45", "silk_fru_lc48ux.png", export=True)
    build_fru_lc_48("fru_cisco_c9400_lc48s", "sfp", "sfp_plus", "silk_fru_lc48s.png", export=True)
    build_fru_lc36cq(export=True)
    build_fru_blank(export=True)
    build_fru_psu(export=True)
    build_c9407r_chassis(export=True)
    print("Built C9407R empty 10U chassis + all 6 modular FRUs")


if __name__ == "__main__":
    main()
