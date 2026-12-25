"""Build Phase 1 1U hero switches + C9300 modular NM FRUs:
  - cisco_catalyst_9300_24p.glb (+ LOD1/LOD2/thumbs)
  - fru_cisco_nm8x.glb
  - fru_cisco_nm_blank.glb
  - h3c_s6850_family.glb (+ LOD1/LOD2/thumbs) — EQUAL-WIDTH 48x SFP28 + 8x QSFP28 (ZERO pinching!)

All devices:
  - +Y up, +Z front (export_yup=True)
  - mountReference: "front_rail", railFaceZ: 0.420 (ear inner face strictly at Z = +0.420m)
  - ear outer width: 0.4826m, body height: 1U * 0.04445 - 0.0009 = 0.04355m
  - Bevel (2 segs) + WeightedNormal (keep_sharp=True)
  - Unique PORT_ANCHOR_* / PORT_LED_* / STATUS_LED_* / POWER_INLET_* / STACK_PORT_* nodes
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common as C

H_1U = C.U_M - 0.0009  # 0.04355m
RAIL_Z = C.RAIL_FACE_Z  # 0.420m


def _build_device_shell(
    body_w: float, body_d: float, bezel_d: float,
    mat_body: bpy.types.Material, mat_face: bpy.types.Material,
    mat_ear: bpy.types.Material, mat_accent: bpy.types.Material,
    mat_cavity: bpy.types.Material, mat_polymer: bpy.types.Material,
    root: bpy.types.Object,
) -> tuple[float, float]:
    """Build 1U chassis body extending behind Z=+0.420m, front bezel & rack ears protruding +Z.

    Returns (front_face_z, rear_face_z).
    """
    rear_z = RAIL_Z - body_d
    front_z = RAIL_Z + bezel_d

    bm_body = bmesh.new()
    bm_face = bmesh.new()
    bm_ear = bmesh.new()
    bm_cav = bmesh.new()
    bm_pol = bmesh.new()

    # Main enclosure (Z: rear_z..RAIL_Z)
    C.add_box_to_bm(bm_body, body_w, H_1U - 0.0012, body_d, 0.0, -0.0004, RAIL_Z - body_d * 0.5)
    # Rolled top lid rim
    C.add_box_to_bm(bm_body, body_w - 0.010, 0.0016, body_d - 0.018, 0.0, H_1U * 0.5 - 0.0006, RAIL_Z - body_d * 0.5)
    # Front bezel plate (Z: RAIL_Z..front_z)
    C.add_box_to_bm(bm_face, body_w + 0.002, H_1U - 0.0004, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)

    # 19" Rack ears (outer width EXACTLY 0.4826m, inner rear face EXACTLY Z=+0.420m!)
    ear_w = (C.EAR_OUTER_W - body_w) * 0.5
    for s in (-1, 1):
        ex = s * (body_w * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_ear, ear_w, H_1U - 0.0006, 0.0048, ex, 0.0, RAIL_Z + 0.0024)
        # Side return flange attaching ear to chassis wall
        C.add_box_to_bm(bm_ear, 0.0024, H_1U - 0.003, 0.068, s * (body_w * 0.5 + 0.0012), 0.0, RAIL_Z - 0.034)
        # M6 rack ear mounting screws (recessed cross slots — replaces floating duplicate instanced screws!)
        for sy in (-0.0125, 0.0125):
            C.add_screw(bm_ear, bm_cav, s * (C.HOLE_SPACING_X * 0.5), sy, RAIL_Z + 0.0052, radius=0.0038, facing="+Z")
        # Front milled grab handles
        hx = s * (body_w * 0.5 + 0.004)
        C.add_box_to_bm(bm_pol, 0.0048, 0.028, 0.0045, hx, 0.0, front_z + 0.009)
        for ty in (-0.012, 0.012):
            C.add_box_to_bm(bm_ear, 0.0042, 0.004, 0.010, hx, ty, front_z + 0.0035)
        # Side airflow vent slots (recessed dark strips)
        for i in range(18):
            vz = RAIL_Z - 0.095 - i * 0.014
            if vz < rear_z + 0.04:
                break
            C.add_box_to_bm(bm_cav, 0.0018, 0.024, 0.006, s * (body_w * 0.5 - 0.0004), 0.0, vz)

    C._finalize_bm_obj("GEO_CHASSIS_BODY", bm_body, mat_face, root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0014, bevel_segs=2, uv_scale=2.4)
    C._finalize_bm_obj("GEO_RACK_EARS", bm_ear, mat_ear, root, bevel_w=0.0008, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SIDE_VENTS_SCREWS", bm_cav, mat_cavity, root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_HANDLES_POLYMER", bm_pol, mat_cavity, root, bevel_w=0.0008, bevel_segs=1, uv_scale=4.0)
    return front_z, rear_z


def build_c9300_nm8x(export: bool = True) -> None:
    """fru_cisco_nm8x.glb: 8x 10G SFP+ Network Module (anchor_origin, lock plane Z=0, front +Z)."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()

    w, h, d_card = 0.082, 0.031, 0.056
    bm_face, bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()
    # Faceplate sits Z = 0..+0.004m; PCB card extends -0.056..0m into SUBSLOT_1 cavity
    C.add_box_to_bm(bm_face, w, h, 0.004, 0.0, 0.0, 0.002)
    C.add_box_to_bm(bm_res, w - 0.006, h - 0.005, d_card, 0.0, 0.0, -d_card * 0.5)
    # 2 side thumbscrews
    for sx in (-0.0365, 0.0365):
        C.add_screw(bm_shield, bm_cav, sx, 0.0, 0.005, radius=0.0028, facing="+Z")
    # 4 cols x 2 rows EQUAL-WIDTH SFP+ cages (ports 25..32)
    pitch = 0.0156
    for col in range(4):
        px = (col - 1.5) * pitch
        for row_i, s in enumerate((1, -1)):
            port = 25 + col * 2 + row_i
            py = s * 0.0062
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                  px, py, 0.0042, 0.0124, 0.0086, depth=0.009, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, 0.006, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
                "media": "sfp_plus", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })
            C.add_led(f"PORT_LED_1_{port}", px, s * 0.0126, 0.0048, 0.0032, 0.0018, 0.002,
                      pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": 1, "subslot": 1,
                          "port_index": port, "connection_face": "front",
                      })

    C._finalize_bm_obj("GEO_NM8X_FACE", bm_face, pal["cisco_face"], root, bevel_w=0.0008, bevel_segs=2)
    C._finalize_bm_obj("GEO_NM8X_SHIELD", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_NM8X_CAVITY", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_NM8X_RESIN", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_NM8X_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": "fru_cisco_nm8x",
        "assetVersion": "3.1.0",
        "vendor": "cisco",
        "family": "Catalyst 9300",
        "category": "fru_subslot",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "module",
        "dimensionsM": [w, h, d_card + 0.004],
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "verified_official",
    }
    C.set_scene_extras(extras)
    C.save_blend("network/fru/fru_cisco_nm8x.blend")
    if export:
        C.export_glb("fru_cisco_nm8x.glb")


def build_c9300_nm_blank(export: bool = True) -> None:
    """fru_cisco_nm_blank.glb: matching blanking plate for SUBSLOT_1_ANCHOR."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    w, h = 0.082, 0.031
    bm_f, bm_s, bm_c = bmesh.new(), bmesh.new(), bmesh.new()
    C.add_box_to_bm(bm_f, w, h, 0.004, 0.0, 0.0, 0.002)
    # Retention flange extending behind lock plane (-Z) so blank seats cleanly inside SUBSLOT_1
    C.add_box_to_bm(bm_c, w - 0.008, h - 0.006, 0.014, 0.0, 0.0, -0.007)
    for sx in (-0.0365, 0.0365):
        C.add_screw(bm_s, bm_c, sx, 0.0, 0.005, radius=0.0028, facing="+Z")
    for i in range(6):
        C.add_box_to_bm(bm_c, 0.0035, 0.014, 0.001, -0.022 + i * 0.0088, 0.0, 0.0042)
    C._finalize_bm_obj("GEO_NM_BLANK_FACE", bm_f, pal["cisco_body"], root, bevel_w=0.0008, bevel_segs=2)
    C._finalize_bm_obj("GEO_NM_BLANK_SCREWS", bm_s, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_NM_BLANK_SLOTS", bm_c, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": "fru_cisco_nm_blank",
        "assetVersion": "3.1.0",
        "vendor": "cisco",
        "family": "Catalyst 9300",
        "category": "fru_blank",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "module",
        "dimensionsM": [w, h, 0.008],
        "mountReference": "anchor_origin",
        "railFaceZ": 0.0,
        "floorOffsetY": 0.0,
        "airflowDirection": "none",
        "dimensionStatus": "verified_official",
    }
    C.set_scene_extras(extras)
    C.save_blend("network/fru/fru_cisco_nm_blank.blend")
    if export:
        C.export_glb("fru_cisco_nm_blank.glb")


def build_cisco_c9300_24p(export: bool = True, render_thumbs: bool = False) -> dict:
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    body_w, body_d, bezel_d = 0.442, 0.445, 0.014
    fz, rz = _build_device_shell(body_w, body_d, bezel_d, pal["cisco_face"], pal["cisco_face"],
                                 pal["port_shield"], pal["cisco_accent"], pal["cavity_dark"], pal["cavity_dark"], root)

    bm_shield, bm_cav, bm_res, bm_gold, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Signature Cisco cyan trim accent & Mode button
    C.add_box_to_bm(bm_acc, 0.004, 0.034, 0.0026, -0.214, 0.0, fz + 0.001)
    C.add_cylinder("GEO_MODE_BUTTON", 0.0026, 0.003, -0.204, -0.0175, fz + 0.0015, "Z", pal["port_shield"], parent=root, segments=12)

    # Left status LEDs (unique names!)
    for ch, ly in [("SYST", 0.012), ("STAT", 0.006), ("PS", 0.0), ("XPS", -0.006), ("SP", -0.012)]:
        C.add_box_to_bm(bm_cav, 0.0052, 0.0034, 0.001, -0.204, ly, fz + 0.0002)
        C.add_led(f"STATUS_LED_{ch}", -0.204, ly, fz + 0.0012, 0.0036, 0.0022, 0.002,
                  pal["led_status_off"], root, {"component_type": "status_led", "led_channel": ch.lower(), "connection_face": "front"})

    # Console RJ45 + USB-A + Mini-USB mgmt cluster
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", -0.168, 0.006, fz + 0.0006, 0.014, 0.0115, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_CONSOLE", -0.168, 0.006, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "usb", -0.168, -0.009, fz + 0.0006, 0.013, 0.0065, depth=0.007)

    # Honeycomb intake bezel on front-left between console & ports 1-12
    C.add_box_to_bm(bm_cav, 0.064, 0.022, 0.0015, -0.118, -0.002, fz + 0.0002)
    for i in range(11):
        C.add_box_to_bm(bm_shield, 0.0016, 0.020, 0.0012, -0.146 + i * 0.0056, -0.002, fz + 0.001)

    # 2 x 12 EQUAL-WIDTH RJ45 ports (1..12, 13..24) with real recessed cavities & gold pins!
    pitch = 0.0148
    for bank_i, left_mm in enumerate((-70.0, 24.0)):
        bx_mid = (left_mm + 2.5 * 14.8) * 0.001
        C.add_box_to_bm(bm_acc, 6 * pitch + 0.002, 0.0014, 0.001, bx_mid, -0.0178, fz + 0.0008)
        for col in range(6):
            px = (left_mm + col * 14.8) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = bank_i * 12 + col * 2 + row_i + 1
                py = s * 0.0066
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      px, py, fz + 0.0008, 0.0132, 0.0112, depth=0.009, latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_1_{port}", px + 0.0038, s * 0.0138, fz + 0.0014, 0.0026, 0.0018, 0.002,
                          pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": 1, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })

    # Empty recessed SUBSLOT_1 modular uplink bay (+124..+208mm) + anchor (defaults to fru_cisco_nm8x!)
    sub_cx = 0.165
    C.add_box_to_bm(bm_cav, 0.082, 0.031, 0.004, sub_cx, 0.0, fz - 0.0012)
    C.add_frame_ring_bm(bm_shield, sub_cx, -(fz + 0.0004), 0.0, 0.086, 0.035, 0.082, 0.031, 0.003, facing="+Z")
    C.add_anchor("SUBSLOT_1_ANCHOR", sub_cx, 0.0, fz - 0.002, root, {
        "component_type": "slot_anchor", "slot_id": "SUBSLOT_1", "slot_number": 1,
        "slot_kind": "subslot", "orientation": "horizontal", "connection_face": "front",
        "slot_dims_m": [0.082, 0.031, 0.060],
        "accepted_fru_types": ["cisco_nm8x", "cisco_nm_blank"],
        "default_fru_key": "fru_cisco_nm8x",
    })

    # Rear panel offset 0.8mm past chassis rear wall (eliminates coplanar z-fighting rings!)
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, H_1U - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              pal["cisco_face"], parent=root, bevel=0.0008, bevel_segs=1)
    for psu_i, px in enumerate((-0.162, 0.162), start=1):
        C.add_box(f"GEO_PSU_{psu_i}_HOUSING", 0.098, 0.034, 0.010, px, 0.0, rz - 0.005,
                  pal["cisco_face"], parent=root, bevel=0.001)
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14",
                              px - 0.022, 0.0, rz - 0.0102, 0.027, 0.018, depth=0.008, facing="-Z")
        C.add_box_to_bm(bm_acc if psu_i == 1 else bm_res, 0.034, 0.005, 0.012, px + 0.018, -0.011, rz - 0.014)
        C.add_anchor(f"PSU_{psu_i}_ANCHOR", px, 0.0, rz - 0.002, root, {
            "component_type": "slot_anchor", "slot_id": f"PSU_{psu_i}", "slot_number": psu_i,
            "slot_kind": "psu", "orientation": "horizontal", "connection_face": "rear",
        }, facing="-Z")
        C.add_anchor(f"POWER_INLET_PSU{psu_i}_ANCHOR", px - 0.022, 0.0, rz - 0.011, root, {
            "component_type": "power_inlet_anchor", "psu_id": f"PSU_{psu_i}",
            "inlet_type": "c14", "feed_preference": "A" if psu_i == 1 else "B", "connection_face": "rear",
        }, facing="-Z")
        C.add_led(f"STATUS_LED_PWR_PSU{psu_i}", px + 0.036, 0.010, rz - 0.011, 0.004, 0.003, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": f"PSU_{psu_i}", "connection_face": "rear",
                  })

    # Rear StackWise-480 dedicated ports + MGMT RJ45
    for si, sx in enumerate((-0.072, -0.028), start=1):
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "stack", sx, 0.004, rz - 0.001, 0.032, 0.014, depth=0.008, facing="-Z")
        C.add_anchor(f"STACK_PORT_{si}_ANCHOR", sx, 0.004, rz - 0.004, root, {
            "component_type": "stack_port_anchor", "stack_port_id": f"STACK_PORT_{si}",
            "media": "stack_dedicated", "connection_face": "rear",
        }, facing="-Z")
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", -0.050, -0.011, rz - 0.001, 0.014, 0.011, depth=0.008, facing="-Z")
    C.add_anchor("PORT_ANCHOR_REAR_0_MGMT", -0.050, -0.011, rz - 0.004, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "mgmt_rj45", "connection_face": "rear", "plug_insert_depth_m": 0.008,
    }, facing="-Z")

    for fi, fx in enumerate((0.025, 0.062, 0.098), start=1):
        C.add_fan_to_objects(f"ROT_FAN_0{fi}", fx, 0.0, rz - 0.003, 0.014, "Z",
                             pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    # Single RGBA silkscreen atlas carrying Cisco badge, cyan trim, LED labels & port numbers (5 static mats total!)
    silk_mat = C.make_label_material("MAT_C9300_SILK", "silk_cisco_c9300_ports.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, H_1U - 0.001, 0.0, 0.0, fz + 0.0005, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": "cisco_catalyst_9300_24p",
        "assetVersion": "3.1.0",
        "vendor": "cisco",
        "family": "Catalyst 9300 24P",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [C.EAR_OUTER_W, H_1U, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "verified_official",
        "focusZones": {
            "leds": {"center": [-0.195, 0.0, fz + 0.005], "face": "front", "distanceM": 0.14},
            "ports": {"center": [0.020, 0.0, fz + 0.005], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.165, 0.0, fz + 0.005], "face": "front", "distanceM": 0.15},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.144, 0.0182, fz + 0.001, 0.054, 0.0045],
    }
    C.set_scene_extras(extras)
    C.save_blend("network/switches/cisco_catalyst_9300_24p.blend")

    if export:
        _, mn, mx, exact_dims = C.export_glb("cisco_catalyst_9300_24p.glb")
        exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
        if render_thumbs:
            tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
            C.render_asset_thumbnails_png("cisco_catalyst_9300_24p", exact_center, tuple(exact_dims), tmp_dir)
        C.export_lod_proxy_glb(
            "cisco_catalyst_9300_24p.glb", "LOD1",
            tuple(exact_dims), exact_center,
            (0.18, 0.23, 0.29, 1.0), extras, front_label="silk_cisco_c9300_badge.png",
        )
        C.export_lod_proxy_glb(
            "cisco_catalyst_9300_24p.glb", "LOD2",
            tuple(exact_dims), exact_center,
            (0.18, 0.23, 0.29, 1.0), extras,
        )
    return extras


def build_h3c_s6850_family(export: bool = True, render_thumbs: bool = False) -> dict:
    """h3c_s6850_family.glb: EQUAL-WIDTH 48x SFP28 (11.2mm each!) + 8x QSFP28 (18.0mm each!)."""
    C.clear_scene()
    root = C.create_root()
    pal = C.build_shared_palette()
    body_w, body_d, bezel_d = 0.440, 0.460, 0.014
    fz, rz = _build_device_shell(body_w, body_d, bezel_d, pal["h3c_face"], pal["h3c_face"],
                                 pal["port_shield"], pal["h3c_accent"], pal["cavity_dark"], pal["cavity_dark"], root)

    bm_shield, bm_cav, bm_res, bm_gold, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Signature subtle H3C red accent bar along left ear border + top LED status strip
    C.add_box_to_bm(bm_acc, 0.0035, 0.036, 0.002, -0.214, 0.0, fz + 0.0008)
    for ch, lx in [("SYS", -207.5), ("PWR", -191.5), ("FAN", -175.5)]:
        C.add_box_to_bm(bm_cav, 0.0046, 0.0038, 0.001, lx * 0.001, 0.0158, fz + 0.0002)
        C.add_led(f"STATUS_LED_{ch}", lx * 0.001, 0.0158, fz + 0.0012, 0.0032, 0.0024, 0.002,
                  pal["led_status_off"], root, {"component_type": "status_led", "led_channel": ch.lower(), "connection_face": "front"})

    # 4 x 12 EQUAL-WIDTH SFP28 banks — ZERO pinching on ports 11-12/13-14/23-24/25-26/35-36/37-38!
    sfp_bank_lefts_mm = [-200.4, -118.6, -36.8, 45.0]
    sfp_pitch_mm = 12.6
    sfp_w = 0.0112  # STRICTLY IDENTICAL FOR ALL 48 SFP28 PORTS!
    sfp_h = 0.0078
    for bi, bleft in enumerate(sfp_bank_lefts_mm):
        bx_mid = (bleft + 2.5 * sfp_pitch_mm) * 0.001
        bw = (5 * sfp_pitch_mm + 11.2 + 2.4) * 0.001
        C.add_box_to_bm(bm_acc, bw, 0.0012, 0.001, bx_mid, -0.0185, fz + 0.0006)
        for col in range(6):
            px = (bleft + col * sfp_pitch_mm) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = bi * 12 + col * 2 + row_i + 1
                py = -0.0018 + s * 0.0064
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp28",
                                      px, py, fz + 0.0008, sfp_w, sfp_h, depth=0.009, latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": "sfp28", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_1_{port}", px + s * 0.0028, -0.0018 + s * 0.0013, fz + 0.0014, 0.0022, 0.0015, 0.002,
                          pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": 1, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })

    # 1 x 8 EQUAL-WIDTH QSFP28 bank (ports 49..56) — ALL 18.0mm x 8.2mm!
    qsfp_left_mm = 132.6
    qsfp_pitch_mm = 20.4
    qsfp_w = 0.0180
    qsfp_h = 0.0082
    qx_mid = (qsfp_left_mm + 1.5 * qsfp_pitch_mm) * 0.001
    qw = (3 * qsfp_pitch_mm + 18.0 + 3.0) * 0.001
    C.add_box_to_bm(bm_acc, qw, 0.0014, 0.001, qx_mid, -0.0185, fz + 0.0006)
    for col in range(4):
        px = (qsfp_left_mm + col * qsfp_pitch_mm) * 0.001
        for row_i, s in enumerate((1, -1)):
            port = 49 + col * 2 + row_i
            py = -0.0018 + s * 0.0066
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                                  px, py, fz + 0.0008, qsfp_w, qsfp_h, depth=0.010, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
                "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
            })
            C.add_led(f"PORT_LED_1_{port}", px + s * 0.0044, -0.0018 + s * 0.0013, fz + 0.0014, 0.0030, 0.0016, 0.002,
                      pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": 1, "subslot": 1,
                          "port_index": port, "connection_face": "front",
                      })

    # Rear panel offset 0.8mm past chassis rear wall (eliminates coplanar z-fighting rings!)
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, H_1U - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              pal["h3c_face"], parent=root, bevel=0.0008, bevel_segs=1)
    for psu_i, px in enumerate((-0.160, 0.160), start=1):
        C.add_box(f"GEO_PSU_{psu_i}_HOUSING", 0.098, 0.035, 0.010, px, 0.0, rz - 0.005,
                  pal["port_shield"], parent=root, bevel=0.001)
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14",
                              px - 0.022, 0.0, rz - 0.0102, 0.027, 0.018, depth=0.008, facing="-Z")
        C.add_box_to_bm(bm_acc if psu_i == 1 else bm_res, 0.034, 0.005, 0.012, px + 0.018, -0.011, rz - 0.014)
        C.add_anchor(f"PSU_{psu_i}_ANCHOR", px, 0.0, rz - 0.002, root, {
            "component_type": "slot_anchor", "slot_id": f"PSU_{psu_i}", "slot_number": psu_i,
            "slot_kind": "psu", "orientation": "horizontal", "connection_face": "rear",
        }, facing="-Z")
        C.add_anchor(f"POWER_INLET_PSU{psu_i}_ANCHOR", px - 0.022, 0.0, rz - 0.011, root, {
            "component_type": "power_inlet_anchor", "psu_id": f"PSU_{psu_i}",
            "inlet_type": "c14", "feed_preference": "A" if psu_i == 1 else "B", "connection_face": "rear",
        }, facing="-Z")
        C.add_led(f"STATUS_LED_PWR_PSU{psu_i}", px + 0.036, 0.010, rz - 0.011, 0.004, 0.003, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": f"PSU_{psu_i}", "connection_face": "rear",
                  })

    for fi in range(5):
        fx = (fi - 2) * 0.038
        C.add_fan_to_objects(f"ROT_FAN_0{fi + 1}", fx, 0.0, rz - 0.004, 0.014, "Z",
                             pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)
        C.add_led(f"STATUS_LED_FAN_FAN{fi + 1}", fx, -0.016, rz - 0.008, 0.0035, 0.0022, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "fan",
                      "module_id": f"FAN_{fi + 1}", "connection_face": "rear",
                  })

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    # Single RGBA silkscreen atlas carrying H3C badge, subtle red trim, LED labels & equal-width port numbers (5 static mats!)
    silk_mat = C.make_label_material("MAT_S6850_SILK", "silk_h3c_s6850_ports.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, H_1U - 0.001, 0.0, 0.0, fz + 0.0005, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": "h3c_s6850_family",
        "assetVersion": "3.1.0",
        "vendor": "h3c",
        "family": "S6850",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [C.EAR_OUTER_W, H_1U, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "verified_official",
        "focusZones": {
            "leds": {"center": [-0.192, 0.0135, fz + 0.005], "face": "front", "distanceM": 0.13},
            "ports": {"center": [-0.045, -0.002, fz + 0.005], "face": "front", "distanceM": 0.25},
            "uplinks": {"center": [0.163, -0.002, fz + 0.005], "face": "front", "distanceM": 0.16},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.145, 0.0144, fz + 0.001, 0.046, 0.0038],
    }
    C.set_scene_extras(extras)
    C.save_blend("network/switches/h3c_s6850_family.blend")

    if export:
        _, mn, mx, exact_dims = C.export_glb("h3c_s6850_family.glb")
        exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))
        if render_thumbs:
            tmp_dir = C.REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"
            C.render_asset_thumbnails_png("h3c_s6850_family", exact_center, tuple(exact_dims), tmp_dir)
        C.export_lod_proxy_glb(
            "h3c_s6850_family.glb", "LOD1",
            tuple(exact_dims), exact_center,
            (0.48, 0.52, 0.57, 1.0), extras, front_label="silk_h3c_s6850_badge.png",
        )
        C.export_lod_proxy_glb(
            "h3c_s6850_family.glb", "LOD2",
            tuple(exact_dims), exact_center,
            (0.48, 0.52, 0.57, 1.0), extras,
        )
    return extras


def main() -> None:
    build_c9300_nm8x(export=True)
    build_c9300_nm_blank(export=True)
    build_cisco_c9300_24p(export=True)
    build_h3c_s6850_family(export=True)
    print("Built Phase 1 switches and C9300 NM FRUs")


if __name__ == "__main__":
    main()
