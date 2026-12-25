"""Build Phase 3 switches: 6 remaining draft vendor switches + 4 Generic multi-U fallback switches.

Usage:
  1. Generate Phase 3 vendor PBR textures & RGBA silkscreen plates (venv Python with Pillow):
       D:/netops/netsops-main/.venv/Scripts/python.exe scripts/blender/build_switches_phase3.py --gen-textures
  2. Build, export LOD0/1/2 GLBs, and render Cycles CPU thumbnails (Blender 5.3.1):
       "C:/Program Files/Blender Foundation/Blender 5.3/blender.exe" --background --python scripts/blender/build_switches_phase3.py -- [--no-thumbs] [--only a,b] [--preview-dir <dir>]
  3. Convert thumbnail PNGs to WebP (venv Python with Pillow):
       D:/netops/netsops-main/.venv/Scripts/python.exe scripts/blender/convert_thumbs_webp.py

Assets built (10 hosts, each with LOD0/1/2 + _front/_rear/_thumb.webp):
  Vendor draft switches (distinct industrial design, dimension_status="pending_verification"):
    - zte_campus_family         (11U titanium-grey modular chassis, ZTE cyan accent)
    - zte_zxr10_5960_family     (1U titanium-grey high-density 48x SFP28 + 6x QSFP28)
    - maipu_campus_family       (1U warm slate-bronze, Maipu orange-amber accent, 24x RJ45 + 4x SFP+)
    - maipu_dc_family           (2U matte warm graphite DC spine/leaf, 32x QSFP28, heightU=2)
    - dptech_campus_family      (1U brushed steel-blue, DPtech cobalt accent, 24x RJ45 + 4x SFP+)
    - dptech_dc_family          (1U deep charcoal-navy DC, 48x SFP28 + 8x QSFP28)
  Generic multi-U fallback switches (root-cause fix for multi-U stretching onto 1U GLBs):
    - generic_switch_2u         (2U neutral dark graphite, 48x RJ45 + 4x SFP+ + 4x QSFP28)
    - generic_switch_3u         (3U neutral dark graphite, 48x SFP+ + 6x QSFP28)
    - generic_switch_4u         (4U neutral dark graphite, 24x SFP+ + 24x RJ45 + 4x QSFP28 + front PSU bays)
    - generic_switch_8u         (8U neutral dark graphite modular chassis w/ blanks & dual PSU bays)

Notes:
  - NEVER calls read_factory_settings().
  - Uses Cycles CPU for headless rendering (avoids dual-GPU Windows EEVEE hangs).
  - +Y up, +Z front (export_yup=True), mountReference="front_rail", railFaceZ=0.420.
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEX_DIR = REPO_ROOT / "assets" / "source" / "textures" / "v3"
THUMBS_TMP = REPO_ROOT / "assets" / "source" / "blender" / "_thumbs_tmp"

U_M = 0.04445
RAIL_Z = 0.420
EAR_OUTER_W = 0.4826
HOLE_SPACING_X = 0.465

ALL_KEYS = [
    "zte_campus_family",
    "zte_zxr10_5960_family",
    "maipu_campus_family",
    "maipu_dc_family",
    "dptech_campus_family",
    "dptech_dc_family",
    "generic_switch_2u",
    "generic_switch_3u",
    "generic_switch_4u",
    "generic_switch_8u",
]


def _nom_h(height_u: int) -> float:
    return round(height_u * U_M - 0.0009, 5)


# ==============================================================================
# PART 1: Pure-Pillow Texture & Silkscreen Generator (run outside Blender)
# ==============================================================================

def _gen_textures() -> None:
    from PIL import Image, ImageDraw, ImageFont

    TEX_DIR.mkdir(parents=True, exist_ok=True)

    def load_font(size: int, bold: bool = False):
        candidates = [
            r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf",
        ]
        for p in candidates:
            if Path(p).exists():
                try:
                    return ImageFont.truetype(p, size)
                except Exception:
                    pass
        return ImageFont.load_default()

    def save_png(img: Image.Image, name: str) -> None:
        img.save(TEX_DIR / name, format="PNG", optimize=True)

    def gen_brushed(prefix: str, rgb: tuple[int, int, int], rough: float, metal: float, seed: int, contrast: float = 0.035) -> None:
        size = 256
        rng = random.Random(seed)
        br, bg, bb = rgb
        col_d, ao_d, r_d = [], [], []
        for _y in range(size):
            shift = rng.gauss(0.0, 0.45)
            for _x in range(size):
                fn = max(-1.0, min(1.0, shift + rng.gauss(0.0, 0.12)))
                mul = 1.0 + fn * contrast
                col_d.append((
                    max(27, min(215, int(br * mul))),
                    max(34, min(220, int(bg * mul))),
                    max(44, min(226, int(bb * mul))),
                ))
                ao_d.append(248)
                r_d.append(max(92, min(210, int((rough - fn * 0.025) * 255))))
        c = Image.new("RGB", (size, size))
        c.putdata(col_d)
        a = Image.new("L", (size, size))
        a.putdata(ao_d)
        r = Image.new("L", (size, size))
        r.putdata(r_d)
        m = Image.new("L", (size, size), max(0, min(255, int(metal * 255))))
        save_png(c, f"{prefix}_albedo.png")
        save_png(Image.merge("RGB", (a, r, m)), f"{prefix}_orm.png")
        save_png(Image.new("RGB", (64, 64), (128, 128, 255)), f"{prefix}_normal.png")

    def gen_powder(prefix: str, rgb: tuple[int, int, int], rough: float, metal: float, seed: int) -> None:
        size = 256
        rng = random.Random(seed)
        br, bg, bb = rgb
        col_d, ao_d, r_d = [], [], []
        for _ in range(size * size):
            fn = rng.gauss(0.0, 0.25)
            mul = 1.0 + fn * 0.04
            col_d.append((
                max(27, min(215, int(br * mul))),
                max(34, min(220, int(bg * mul))),
                max(44, min(226, int(bb * mul))),
            ))
            ao_d.append(246)
            r_d.append(max(105, min(228, int((rough + fn * 0.03) * 255))))
        c = Image.new("RGB", (size, size))
        c.putdata(col_d)
        a = Image.new("L", (size, size))
        a.putdata(ao_d)
        r = Image.new("L", (size, size))
        r.putdata(r_d)
        m = Image.new("L", (size, size), max(0, min(255, int(metal * 255))))
        save_png(c, f"{prefix}_albedo.png")
        save_png(Image.merge("RGB", (a, r, m)), f"{prefix}_orm.png")
        save_png(Image.new("RGB", (64, 64), (128, 128, 255)), f"{prefix}_normal.png")

    # Vendor-distinct PBR surface materials (all readable in daylight/dark/eco: luma >= #1B222C, roughness >= 0.36)
    gen_brushed("zte_titanium", (128, 138, 148), 0.42, 0.62, seed=301, contrast=0.04)
    gen_powder("maipu_bronze", (74, 72, 70), 0.50, 0.34, seed=302)
    gen_powder("maipu_dc_graphite", (58, 61, 66), 0.48, 0.38, seed=303)
    gen_brushed("dptech_steel", (86, 108, 132), 0.40, 0.60, seed=304, contrast=0.04)
    gen_powder("dptech_dc_navy", (48, 60, 78), 0.48, 0.42, seed=305)
    gen_powder("generic_graphite", (68, 74, 82), 0.52, 0.32, seed=306)

    def make_badge_plate(name: str, bg_rgb: tuple[int, int, int], accent_rgb: tuple[int, int, int],
                         brand: str, model: str, text_rgb: tuple[int, int, int] = (232, 238, 245)) -> None:
        w, h = 512, 96
        img = Image.new("RGB", (w, h), bg_rgb)
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, 14, h), fill=accent_rgb)
        d.rectangle((0, h - 5, w, h), fill=accent_rgb)
        fb = load_font(34, bold=True)
        fm = load_font(20, bold=False)
        d.text((28, 14), brand, font=fb, fill=text_rgb)
        d.text((28, 56), model, font=fm, fill=(accent_rgb[0] + (255 - accent_rgb[0]) // 3,
                                                accent_rgb[1] + (255 - accent_rgb[1]) // 3,
                                                accent_rgb[2] + (255 - accent_rgb[2]) // 3))
        save_png(img, name)

    # LOD1 front badge quads
    make_badge_plate("silk_zte_campus_family_badge.png", (96, 106, 118), (0, 178, 214), "ZTE", "ZXR10 C89E-4")
    make_badge_plate("silk_zte_zxr10_5960_family_badge.png", (96, 106, 118), (0, 178, 214), "ZTE", "ZXR10 5960")
    make_badge_plate("silk_maipu_campus_family_badge.png", (64, 62, 60), (228, 112, 28), "MAIPU", "CAMPUS SWITCH")
    make_badge_plate("silk_maipu_dc_family_badge.png", (52, 55, 60), (228, 112, 28), "MAIPU", "DC LEAF/SPINE 2U")
    make_badge_plate("silk_dptech_campus_family_badge.png", (68, 88, 112), (54, 138, 232), "DPtech", "LSW SERIES")
    make_badge_plate("silk_dptech_dc_family_badge.png", (42, 54, 72), (38, 152, 244), "DPtech", "LSW/DPX DC")
    make_badge_plate("silk_generic_switch_2u_badge.png", (62, 68, 76), (120, 132, 146), "SWITCH", "2U STANDARD")
    make_badge_plate("silk_generic_switch_3u_badge.png", (62, 68, 76), (120, 132, 146), "SWITCH", "3U STANDARD")
    make_badge_plate("silk_generic_switch_4u_badge.png", (62, 68, 76), (120, 132, 146), "SWITCH", "4U STANDARD")
    make_badge_plate("silk_generic_switch_8u_badge.png", (62, 68, 76), (120, 132, 146), "SWITCH", "8U CHASSIS")

    def make_silk_1u(name: str, brand: str, model: str, accent_rgba: tuple[int, int, int, int],
                     text_rgba: tuple[int, int, int, int], led_labels: list[str],
                     led_x_fracs: list[float] | None = None, left_stripe: bool = True,
                     bottom_bar: bool = True, top_bar: bool = False) -> None:
        w, h = 1024, 128
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if left_stripe:
            d.rectangle((0, 0, 12, h), fill=accent_rgba)
        if bottom_bar:
            d.rectangle((12, h - 6, w - 12, h - 1), fill=accent_rgba)
        if top_bar:
            d.rectangle((12, 1, w - 12, 6), fill=accent_rgba)
        fb = load_font(20, bold=True)
        fm = load_font(11, bold=False)
        fl = load_font(10, bold=True)
        d.text((20, 10), brand, font=fb, fill=text_rgba)
        d.text((20, 32), model, font=fm, fill=text_rgba)
        for i, lbl in enumerate(led_labels):
            fx = led_x_fracs[i] if led_x_fracs else 0.255 + i * 0.036
            d.text((int(w * fx), 8), lbl, font=fl, fill=text_rgba)
        save_png(img, name)

    def make_silk_multi_u(name: str, height_u: int, brand: str, model: str,
                          accent_rgba: tuple[int, int, int, int],
                          text_rgba: tuple[int, int, int, int],
                          bay_labels: list[tuple[float, str]]) -> None:
        w = 1024
        h = min(1024, max(256, int(w * (height_u * U_M) / 0.442)))
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, 14, h), fill=accent_rgba)
        d.rectangle((w - 14, 0, w, h), fill=accent_rgba)
        d.rectangle((14, 4, w - 14, 12), fill=accent_rgba)
        fb = load_font(max(24, min(42, h // 10)), bold=True)
        fm = load_font(max(14, min(22, h // 18)), bold=False)
        fl = load_font(max(11, min(16, h // 26)), bold=True)
        if brand:
            d.text((28, 16), brand, font=fb, fill=text_rgba)
            d.text((28 + len(brand) * max(16, min(28, h // 14)) + 16, 22), model, font=fm, fill=text_rgba)
        else:
            d.text((28, 18), model, font=fm, fill=text_rgba)
        for fy, lbl in bay_labels:
            d.text((28, int(h * fy)), lbl, font=fl, fill=text_rgba)
        save_png(img, name)

    # Vendor 1U silkscreens
    make_silk_1u("silk_zte_zxr10_5960_family.png", "ZTE", "ZXR10 5960",
                 (0, 182, 218, 245), (235, 244, 250, 235), ["SYS", "PWR", "FAN", "ALM"],
                 top_bar=True, bottom_bar=False)
    make_silk_1u("silk_maipu_campus_family.png", "MAIPU", "CAMPUS 24G+4X",
                 (230, 114, 30, 245), (238, 234, 226, 235), ["SYS", "PWR", "RUN", "ALM"],
                 left_stripe=True, bottom_bar=True)
    make_silk_1u("silk_dptech_campus_family.png", "DPtech", "LSW 24G+4X",
                 (52, 140, 235, 245), (232, 240, 248, 235), ["SYS", "PWR", "STA", "ACT"],
                 left_stripe=True, bottom_bar=True)
    make_silk_1u("silk_dptech_dc_family.png", "DPtech", "LSW/DPX DC",
                 (38, 152, 244, 245), (232, 240, 248, 235), ["SYS", "PWR", "FAN", "ALM"],
                 top_bar=True, bottom_bar=True)

    # Multi-U silkscreens
    make_silk_multi_u(
        "silk_zte_campus_family.png", 11, "ZTE", "ZXR10 C89E-4  [PENDING VERIFICATION]",
        (0, 182, 218, 245), (235, 244, 250, 235),
        [(0.14, "SLOT 01 / LPU"), (0.27, "SLOT 02 / LPU"), (0.40, "MPU A / MPU B"),
         (0.54, "SLOT 03 / LPU"), (0.67, "SLOT 04 / LPU"), (0.83, "PSU 1 / PSU 2")],
    )
    make_silk_multi_u(
        "silk_maipu_dc_family.png", 2, "MAIPU", "DC LEAF/SPINE 32xQSFP28",
        (230, 114, 30, 245), (238, 234, 226, 235),
        [(0.28, "SYS  PWR  FAN  ALM"), (0.76, "QSFP28 1-32")],
    )
    make_silk_multi_u(
        "silk_generic_switch_2u.png", 2, "", "2U SWITCH  48xRJ45 + 4xSFP+ + 4xQSFP28",
        (132, 144, 158, 235), (222, 228, 236, 220),
        [(0.24, "SYS  PWR  FAN")],
    )
    make_silk_multi_u(
        "silk_generic_switch_3u.png", 3, "", "3U SWITCH  48xSFP+ + 6xQSFP28",
        (132, 144, 158, 235), (222, 228, 236, 220),
        [(0.18, "MGMT / STATUS"), (0.40, "SFP+ 1-24"), (0.64, "SFP+ 25-48"), (0.82, "QSFP28 49-54")],
    )
    make_silk_multi_u(
        "silk_generic_switch_4u.png", 4, "", "4U SWITCH  24xSFP+ + 24xRJ45 + 4xQSFP28 + DUAL PSU",
        (132, 144, 158, 235), (222, 228, 236, 220),
        [(0.15, "AIRFLOW INTAKE"), (0.36, "SFP+ 1-24"), (0.58, "RJ45 25-48  /  QSFP28 49-52"), (0.79, "PSU 1 / PSU 2")],
    )
    make_silk_multi_u(
        "silk_generic_switch_8u.png", 8, "", "8U MODULAR SWITCH CHASSIS",
        (132, 144, 158, 235), (222, 228, 236, 220),
        [(0.16, "SLOT 01 / BLANK"), (0.29, "SLOT 02 / BLANK"), (0.42, "SUP A / SUP B"),
         (0.55, "SLOT 03 / BLANK"), (0.68, "SLOT 04 / BLANK"), (0.83, "PSU 1 / PSU 2")],
    )
    print(f"Generated Phase 3 textures & silkscreens in {TEX_DIR}")


# ==============================================================================
# PART 2: Blender 5.3.1 Geometry Builders
# ==============================================================================

def _build_multi_u_shell(
    height_u: int, body_w: float, body_d: float, bezel_d: float,
    mat_body, mat_face, mat_ear, mat_cavity, root,
    ear_handles: bool = True, handle_style: str = "vertical",
    side_vents: bool = True,
) -> tuple[float, float, float]:
    """Build a 1U..11U chassis shell seated strictly behind Z=+0.420m (mountReference=front_rail).

    Returns (height_m, front_face_z, rear_face_z).
    """
    import bmesh
    import common as C

    h = _nom_h(height_u)
    rear_z = RAIL_Z - body_d
    front_z = RAIL_Z + bezel_d

    bm_body = bmesh.new()
    bm_face = bmesh.new()
    bm_ear = bmesh.new()
    bm_cav = bmesh.new()

    # Main enclosure (Z: rear_z..RAIL_Z)
    C.add_box_to_bm(bm_body, body_w, h - 0.0012, body_d, 0.0, 0.0, RAIL_Z - body_d * 0.5)
    # Front bezel plate (Z: RAIL_Z..front_z)
    C.add_box_to_bm(bm_face, body_w + 0.002, h - 0.0004, bezel_d, 0.0, 0.0, RAIL_Z + bezel_d * 0.5)

    # 19" Rack ears (outer width strictly 0.4826m, inner face strictly Z=+0.420m)
    ear_w = (EAR_OUTER_W - body_w) * 0.5
    screw_ys = []
    if height_u == 1:
        screw_ys = [-0.0125, 0.0125]
    else:
        for u in range(height_u):
            uy = -h * 0.5 + (u + 0.5) * U_M
            if u == 0 or u == height_u - 1 or (height_u >= 4 and u % 2 == 0):
                screw_ys.append(uy)
    for s in (-1, 1):
        ex = s * (body_w * 0.5 + ear_w * 0.5)
        C.add_box_to_bm(bm_ear, ear_w, h - 0.0006, 0.0048, ex, 0.0, RAIL_Z + 0.0024)
        C.add_box_to_bm(bm_ear, 0.0024, h - 0.003, min(0.080, body_d * 0.25),
                        s * (body_w * 0.5 + 0.0012), 0.0, RAIL_Z - min(0.040, body_d * 0.125))
        for sy in screw_ys:
            C.add_screw(bm_ear, bm_cav, s * (HOLE_SPACING_X * 0.5), sy, RAIL_Z + 0.0052, radius=0.0036, facing="+Z")

        if ear_handles:
            hx = s * (body_w * 0.5 + 0.004)
            handle_h = min(h * 0.68, 0.14 if height_u >= 4 else h * 0.64)
            if handle_style == "angled":
                C.add_box_to_bm(bm_cav, 0.0050, handle_h, 0.0050, hx, 0.0, front_z + 0.009)
                for ty in (-handle_h * 0.44, handle_h * 0.44):
                    C.add_box_to_bm(bm_ear, 0.0046, 0.0045, 0.011, hx, ty, front_z + 0.0035)
            elif handle_style == "dual_bar" and height_u >= 4:
                for hy in (-h * 0.26, h * 0.26):
                    C.add_box_to_bm(bm_cav, 0.0054, 0.085, 0.0046, hx, hy, front_z + 0.0085)
                    for ty in (-0.036, 0.036):
                        C.add_box_to_bm(bm_ear, 0.0048, 0.006, 0.009, hx, hy + ty, front_z + 0.0038)
            else:
                C.add_box_to_bm(bm_cav, 0.0048, handle_h, 0.0045, hx, 0.0, front_z + 0.0085)
                for ty in (-handle_h * 0.42, handle_h * 0.42):
                    C.add_box_to_bm(bm_ear, 0.0042, 0.004, 0.0095, hx, ty, front_z + 0.0032)

        if side_vents:
            n_vents = max(10, min(22, int((body_d - 0.14) / 0.018)))
            vh = min(h * 0.62, 0.12 if height_u >= 4 else h * 0.56)
            for i in range(n_vents):
                vz = RAIL_Z - 0.095 - i * 0.016
                if vz < rear_z + 0.045:
                    break
                C.add_box_to_bm(bm_cav, 0.0018, vh, 0.006, s * (body_w * 0.5 - 0.0004), 0.0, vz)

    C._finalize_bm_obj("GEO_CHASSIS_BODY", bm_body, mat_body, root, bevel_w=0.0012, bevel_segs=2, uv_scale=2.0)
    C._finalize_bm_obj("GEO_FRONT_BEZEL", bm_face, mat_face, root, bevel_w=0.0014, bevel_segs=2, uv_scale=2.2)
    C._finalize_bm_obj("GEO_RACK_EARS", bm_ear, mat_ear, root, bevel_w=0.0008, bevel_segs=2, uv_scale=3.0)
    C._finalize_bm_obj("GEO_SIDE_VENTS_SCREWS", bm_cav, mat_cavity, root, bevel_w=0.0, weighted_normal=False)
    return h, front_z, rear_z


def _add_rear_psu_pair(
    bm_shield, bm_cav, bm_res, bm_gold,
    body_w: float, h: float, rz: float,
    mat_face, mat_led_status, root,
    psu_y: float = 0.0, psu_w: float = 0.096, psu_h: float | None = None,
    inlet_type: str = "c14",
) -> None:
    import common as C

    ph = psu_h if psu_h is not None else min(0.036, h - 0.009)
    px_abs = body_w * 0.5 - psu_w * 0.5 - 0.012
    for psu_i, s in enumerate((-1, 1), start=1):
        px = s * px_abs
        C.add_box(f"GEO_PSU_{psu_i}_HOUSING", psu_w, ph, 0.010, px, psu_y, rz - 0.005,
                  mat_face, parent=root, bevel=0.001, bevel_segs=1)
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "c14",
                              px - 0.020, psu_y, rz - 0.0102, 0.027, min(0.018, ph - 0.006),
                              depth=0.008, facing="-Z")
        C.add_box_to_bm(bm_res, 0.032, 0.005, 0.012, px + 0.018, psu_y - ph * 0.30, rz - 0.014)
        C.add_anchor(f"PSU_{psu_i}_ANCHOR", px, psu_y, rz - 0.002, root, {
            "component_type": "slot_anchor", "slot_id": f"PSU_{psu_i}", "slot_number": psu_i,
            "slot_kind": "psu", "orientation": "horizontal", "connection_face": "rear",
        }, facing="-Z")
        C.add_anchor(f"POWER_INLET_PSU{psu_i}_ANCHOR", px - 0.020, psu_y, rz - 0.011, root, {
            "component_type": "power_inlet_anchor", "psu_id": f"PSU_{psu_i}",
            "inlet_type": inlet_type, "feed_preference": "A" if psu_i == 1 else "B",
            "connection_face": "rear",
        }, facing="-Z")
        C.add_led(f"STATUS_LED_PWR_PSU{psu_i}", px + 0.032, psu_y + ph * 0.25, rz - 0.011,
                  0.004, 0.003, 0.002, mat_led_status, root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": f"PSU_{psu_i}", "connection_face": "rear",
                  })


def _add_rear_fans(count: int, radius: float, y: float, rz: float, spacing: float, pal, root) -> None:
    import common as C

    for i in range(count):
        fx = (i - (count - 1) * 0.5) * spacing
        C.add_fan_to_objects(f"ROT_FAN_{i + 1:02d}", fx, y, rz - 0.004, radius, "Z",
                             pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                             parent=root, blades=7, with_guard=True)
        C.add_led(f"STATUS_LED_FAN_FAN{i + 1}", fx, y - radius - 0.004, rz - 0.008,
                  0.0035, 0.0022, 0.002, pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "fan",
                      "module_id": f"FAN_{i + 1}", "connection_face": "rear",
                  })


def _add_status_leds(labels: list[str], xs: list[float], ys: list[float], fz: float, bm_cav, pal, root) -> None:
    import common as C

    for lbl, lx, ly in zip(labels, xs, ys):
        C.add_box_to_bm(bm_cav, 0.0048, 0.0034, 0.001, lx, ly, fz + 0.0002)
        C.add_led(f"STATUS_LED_{lbl}", lx, ly, fz + 0.0012, 0.0032, 0.0022, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": lbl.lower(),
                      "connection_face": "front",
                  })


def _add_port_matrix_sfp48_qsfp(
    qsfp_count: int, fz: float, bm_shield, bm_cav, bm_res, bm_gold, pal, root,
    y_center: float = -0.0018, start_port: int = 1,
) -> None:
    """Equal-width 48x SFP28 (4 banks of 12) + 6x or 8x QSFP28."""
    import common as C

    sfp_bank_lefts_mm = [-200.4, -118.6, -36.8, 45.0]
    sfp_pitch_mm = 12.6
    sfp_w, sfp_h = 0.0112, 0.0078
    for bi, bleft in enumerate(sfp_bank_lefts_mm):
        for col in range(6):
            px = (bleft + col * sfp_pitch_mm) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = start_port + bi * 12 + col * 2 + row_i
                py = y_center + s * 0.0064
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp28",
                                      px, py, fz + 0.0008, sfp_w, sfp_h, depth=0.009,
                                      latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": "sfp28", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_1_{port}", px + s * 0.0028, y_center + s * 0.0013, fz + 0.0014,
                          0.0022, 0.0015, 0.002, pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": 1, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })

    cols = qsfp_count // 2
    qsfp_left_mm = 132.6 if cols == 4 else 142.0
    qsfp_pitch_mm = 20.4
    qsfp_w, qsfp_h = 0.0180, 0.0082
    for col in range(cols):
        px = (qsfp_left_mm + col * qsfp_pitch_mm) * 0.001
        for row_i, s in enumerate((1, -1)):
            port = start_port + 48 + col * 2 + row_i
            py = y_center + s * 0.0066
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                                  px, py, fz + 0.0008, qsfp_w, qsfp_h, depth=0.010,
                                  latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
                "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
            })
            C.add_led(f"PORT_LED_1_{port}", px + s * 0.0044, y_center + s * 0.0013, fz + 0.0014,
                      0.0030, 0.0016, 0.002, pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": 1, "subslot": 1,
                          "port_index": port, "connection_face": "front",
                      })


def _add_rj45_24_plus_sfp4(
    fz: float, bm_shield, bm_cav, bm_res, bm_gold, pal, root,
    y_center: float = 0.0, start_port: int = 1, slot: int = 1,
    left_offset_mm: float = -76.0, sfp_left_mm: float = 128.0,
) -> None:
    import common as C

    pitch = 0.0148
    for bank_i, left_mm in enumerate((left_offset_mm, left_offset_mm + 96.0)):
        for col in range(6):
            px = (left_mm + col * 14.8) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = start_port + bank_i * 12 + col * 2 + row_i
                py = y_center + s * 0.0066
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      px, py, fz + 0.0008, 0.0132, 0.0112, depth=0.009,
                                      latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_{slot}_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": slot, "subslot": 0, "port_index": port,
                    "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_{slot}_{port}", px + 0.0038, y_center + s * 0.0136, fz + 0.0014,
                          0.0026, 0.0018, 0.002, pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": slot, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })

    # 4x SFP+ uplinks (2x2)
    for col in range(2):
        px = (sfp_left_mm + col * 16.5) * 0.001
        for row_i, s in enumerate((1, -1)):
            port = start_port + 24 + col * 2 + row_i
            py = y_center + s * 0.0062
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                  px, py, fz + 0.0008, 0.0124, 0.0086, depth=0.009,
                                  latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_{slot}_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": slot, "subslot": 1, "port_index": port,
                "media": "sfp_plus", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })
            C.add_led(f"PORT_LED_{slot}_{port}", px, y_center + s * 0.0128, fz + 0.0014,
                      0.0030, 0.0016, 0.002, pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": slot, "subslot": 1,
                          "port_index": port, "connection_face": "front",
                      })


def _finalize_and_export(
    asset_key: str, blend_rel: str, extras: dict,
    lod_rgba: tuple[float, float, float, float],
    export: bool, render_thumbs: bool, preview_dir: Path | None,
) -> None:
    import common as C

    C.set_scene_extras(extras)
    C.save_blend(blend_rel)
    if not export:
        return

    _, mn, mx, exact_dims = C.export_glb(f"{asset_key}.glb")
    exact_center = tuple((mn[i] + mx[i]) * 0.5 for i in range(3))

    if render_thumbs:
        C.render_asset_thumbnails_png(asset_key, exact_center, tuple(exact_dims), THUMBS_TMP)

    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
        w, h, d = exact_dims
        cx, cy, cz = exact_center
        span = max(w, h, d)
        C.setup_studio_render(800, 500, samples=16, transparent=False, bg_rgb=(0.14, 0.17, 0.21))
        C.add_three_point_lights(exact_center, max(0.45, span))
        dist = max(0.46, span * 1.85)
        C.render_view(preview_dir / f"{asset_key}_preview.png",
                      (cx + dist * 0.58, cy + dist * 0.34, cz + dist * 0.80), exact_center, lens=50.0)

    badge_file = f"silk_{asset_key}_badge.png"
    C.export_lod_proxy_glb(
        f"{asset_key}.glb", "LOD1",
        tuple(exact_dims), exact_center, lod_rgba, extras, front_label=badge_file,
    )
    C.export_lod_proxy_glb(
        f"{asset_key}.glb", "LOD2",
        tuple(exact_dims), exact_center, lod_rgba, extras,
    )


def _vendor_mats(prefix: str, accent_name: str, accent_rgba: tuple[float, float, float, float]):
    import common as C
    pal = C.build_shared_palette()
    face = C.make_textured_pbr(f"MAT_{prefix.upper()}_FACE", prefix, uv_scale=2.5)
    accent = C.make_solid_pbr(f"MAT_{accent_name.upper()}", accent_rgba, metallic=0.30, roughness=0.32)
    return pal, face, accent


def _build_modular_chassis(
    asset_key: str, vendor: str, family: str, height_u: int,
    body_w: float, body_d: float, bezel_d: float,
    tex_prefix: str, accent_rgba: tuple[float, float, float, float],
    dim_status: str, lod_rgba: tuple[float, float, float, float],
    export: bool, render_thumbs: bool, preview_dir: Path | None,
) -> None:
    """Build modular chassis switch (ZTE 11U C89E-4 style or Generic 8U chassis) with blanks & dual PSU bays."""
    import bmesh
    import common as C

    C.clear_scene()
    root = C.create_root()
    pal, mat_face, mat_accent = _vendor_mats(tex_prefix, f"{vendor}_accent", accent_rgba)
    h, fz, rz = _build_multi_u_shell(
        height_u, body_w, body_d, bezel_d, mat_face, mat_face,
        pal["port_shield"], pal["cavity_dark"], root,
        ear_handles=True, handle_style="dual_bar", side_vents=True,
    )
    bm_shield, bm_cav, bm_res, bm_gold, bm_acc = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Recessed front chassis bay frame
    bay_w = body_w - 0.044
    top_trim_h = 0.046 if height_u >= 10 else 0.036
    psu_bay_h = 0.068 if height_u >= 10 else 0.056
    usable_h = h - top_trim_h - psu_bay_h - 0.022
    slot_h = usable_h / 5.0

    # Top bezel airflow louver & chassis accent bar (clean header above vent cutouts!)
    top_y = h * 0.5 - top_trim_h * 0.5 - 0.004
    C.add_box_to_bm(bm_acc, bay_w, 0.0040, 0.0020, 0.0, h * 0.5 - 0.006, fz + 0.0008)
    for i in range(18):
        vx = -bay_w * 0.44 + i * (bay_w * 0.88 / 17.0)
        C.add_box_to_bm(bm_cav, 0.011, 0.009, 0.0018, vx, h * 0.5 - top_trim_h - 0.001, fz + 0.0002)
    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [0.105, 0.125, 0.145, 0.165], [top_y + 0.008] * 4, fz, bm_cav, pal, root)

    # 5 Horizontal modular bays: SLOT_01, SLOT_02, MPU_A/MPU_B (centered row), SLOT_03, SLOT_04
    bay_top = h * 0.5 - top_trim_h - 0.008
    for bi in range(5):
        by = bay_top - (bi + 0.5) * slot_h
        C.add_box_to_bm(bm_cav, bay_w + 0.002, slot_h - 0.006, 0.004, 0.0, by, fz - 0.001)
        if bi == 2:
            # Dual MPU/SUP blank/management modules side by side
            mw = (bay_w - 0.010) * 0.5
            for mi, (ms, mname) in enumerate(((-1, "MPU_A"), (1, "MPU_B")), start=1):
                mx = ms * (mw * 0.5 + 0.0025)
                C.add_box_to_bm(bm_shield, mw, slot_h - 0.009, 0.0035, mx, by, fz + 0.0012)
                # Ejector levers on ends
                for es in (-1, 1):
                    C.add_box_to_bm(bm_acc, 0.007, slot_h - 0.018, 0.006, mx + es * (mw * 0.46), by, fz + 0.0045)
                # Console + MGMT RJ45 + USB on each MPU
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      mx - 0.042, by, fz + 0.003, 0.0135, 0.0112, depth=0.008, facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_{mi}_{1}", mx - 0.042, by, fz + 0.005, root, {
                    "component_type": "port_anchor", "slot": mi, "subslot": 0, "port_index": 1,
                    "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      mx - 0.018, by, fz + 0.003, 0.0135, 0.0112, depth=0.008, facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_{mi}_{2}", mx - 0.018, by, fz + 0.005, root, {
                    "component_type": "port_anchor", "slot": mi, "subslot": 0, "port_index": 2,
                    "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "usb",
                                      mx + 0.006, by, fz + 0.003, 0.012, 0.0065, depth=0.007, facing="+Z")
                C.add_led(f"STATUS_LED_{mname}", mx + 0.036, by, fz + 0.0036, 0.004, 0.003, 0.002,
                          pal["led_status_off"], root, {
                              "component_type": "status_led", "led_channel": "mpu",
                              "module_id": mname, "connection_face": "front",
                          })
                C.add_anchor(f"{mname}_ANCHOR", mx, by, fz - 0.001, root, {
                    "component_type": "slot_anchor", "slot_id": mname, "slot_number": mi,
                    "slot_kind": "mpu", "orientation": "horizontal", "connection_face": "front",
                    "slot_dims_m": [round(mw, 4), round(slot_h - 0.008, 4), round(body_d * 0.72, 4)],
                })
        else:
            slot_num = bi + 1 if bi < 2 else bi
            # Empty slot bay with fitted blanking plate, vent slots & thumbscrews
            C.add_box_to_bm(bm_shield, bay_w - 0.004, slot_h - 0.009, 0.0035, 0.0, by, fz + 0.0010)
            for vi in range(14):
                vx = -bay_w * 0.38 + vi * (bay_w * 0.76 / 13.0)
                C.add_box_to_bm(bm_cav, 0.008, max(0.012, slot_h * 0.42), 0.0014, vx, by, fz + 0.0028)
            for es in (-1, 1):
                C.add_screw(bm_shield, bm_cav, es * (bay_w * 0.46), by, fz + 0.0032, radius=0.0032, facing="+Z")
                C.add_box_to_bm(bm_res, 0.008, slot_h - 0.020, 0.005, es * (bay_w * 0.42), by, fz + 0.0038)
            C.add_anchor(f"SLOT_{slot_num:02d}_ANCHOR", 0.0, by, fz - 0.001, root, {
                "component_type": "slot_anchor", "slot_id": f"SLOT_{slot_num:02d}", "slot_number": slot_num,
                "slot_kind": "lpu", "orientation": "horizontal", "connection_face": "front",
                "slot_dims_m": [round(bay_w - 0.004, 4), round(slot_h - 0.008, 4), round(body_d * 0.72, 4)],
            })

    # Bottom front dual hot-swap PSU bays (empty bay / PSU module faceplates)
    psu_y = -h * 0.5 + psu_bay_h * 0.5 + 0.006
    pw = (bay_w - 0.012) * 0.5
    for pi, ps in enumerate((-1, 1), start=1):
        px = ps * (pw * 0.5 + 0.003)
        C.add_box_to_bm(bm_cav, pw + 0.002, psu_bay_h - 0.004, 0.004, px, psu_y, fz - 0.001)
        C.add_box_to_bm(bm_shield, pw - 0.002, psu_bay_h - 0.008, 0.004, px, psu_y, fz + 0.0012)
        for vi in range(5):
            C.add_box_to_bm(bm_cav, 0.006, psu_bay_h * 0.48, 0.0014, px + 0.020 + vi * 0.011, psu_y, fz + 0.0032)
        C.add_box_to_bm(bm_acc, 0.042, 0.007, 0.009, px - 0.028, psu_y - psu_bay_h * 0.24, fz + 0.0055)
        C.add_led(f"STATUS_LED_PWR_FRONT_PSU{pi}", px + 0.072, psu_y + psu_bay_h * 0.22, fz + 0.0036,
                  0.004, 0.003, 0.002, pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": f"PSU_{pi}", "connection_face": "front",
                  })

    # Rear panel: fan tray matrix + rear PSU inlets (POWER_INLET_*_ANCHOR)
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.004, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    fan_rows = 2 if height_u >= 8 else 1
    fan_r = 0.040 if height_u >= 10 else 0.032
    for ry in range(fan_rows):
        fy = 0.075 - ry * (fan_r * 2.55) if fan_rows == 2 else 0.04
        _add_rear_fans(3, fan_r, fy, rz, fan_r * 2.7, pal, root) if ry == 0 else None
        if ry == 1:
            for ci in range(3):
                fx = (ci - 1) * fan_r * 2.7
                C.add_fan_to_objects(f"ROT_FAN_{ci + 4:02d}", fx, fy, rz - 0.004, fan_r, "Z",
                                     pal["cavity_dark"], pal["port_shield"], pal["port_shield"], pal["cavity_dark"],
                                     parent=root, blades=7, with_guard=True)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz,
                       mat_face, pal["led_status_off"], root,
                       psu_y=-h * 0.5 + 0.042, psu_w=0.118, psu_h=0.052, inlet_type="c19")

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=4.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_VENDOR_ACCENT", bm_acc, mat_accent, root, bevel_w=0.0006, bevel_segs=1, uv_scale=4.0)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": vendor,
        "family": family,
        "category": "network_chassis",
        "lodTier": "LOD0",
        "heightU": height_u,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": dim_status,
        "focusZones": {
            "leds": {"center": [-0.145, top_y + 0.008, fz + 0.006], "face": "front", "distanceM": 0.22},
            "ports": {"center": [0.0, 0.0, fz + 0.008], "face": "front", "distanceM": 0.48},
            "uplinks": {"center": [-0.02, bay_top - 2.5 * slot_h, fz + 0.008], "face": "front", "distanceM": 0.28},
            "psu": {"center": [0.0, psu_y, fz + 0.008], "face": "front", "distanceM": 0.34},
        },
        "rackvisionSilkscreen": [-0.130, h * 0.5 - 0.022, fz + 0.001, 0.085, 0.014],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         lod_rgba, export, render_thumbs, preview_dir)


# --- Individual builders for all 10 Phase 3 switches ---

def build_zte_campus_family(export=True, render_thumbs=False, preview_dir=None):
    _build_modular_chassis(
        "zte_campus_family", "zte", "C89E-4", 11,
        0.442, 0.560, 0.014,
        "zte_titanium", (0.0, 0.62, 0.78, 1.0),
        "pending_verification", (0.46, 0.51, 0.56, 1.0),
        export, render_thumbs, preview_dir,
    )


def build_zte_zxr10_5960_family(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "zte_zxr10_5960_family"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("zte_titanium", "zte_cyan", (0.0, 0.62, 0.78, 1.0))
    body_w, body_d, bezel_d = 0.442, 0.460, 0.014
    h, fz, rz = _build_multi_u_shell(1, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="vertical")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [-0.095, -0.079, -0.063, -0.047], [0.0155] * 4, fz, bm_cav, pal, root)
    _add_port_matrix_sfp48_qsfp(6, fz, bm_shield, bm_cav, bm_res, bm_gold, pal, root, y_center=-0.0018)

    # Rear panel: dual PSU + 4 fans + MGMT RJ45
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz, mat_face, pal["led_status_off"], root)
    _add_rear_fans(4, 0.0135, 0.0, rz, 0.042, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "zte",
        "family": "ZXR10 5960",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "pending_verification",
        "focusZones": {
            "leds": {"center": [-0.180, 0.014, fz + 0.005], "face": "front", "distanceM": 0.13},
            "ports": {"center": [-0.040, -0.002, fz + 0.005], "face": "front", "distanceM": 0.25},
            "uplinks": {"center": [0.162, -0.002, fz + 0.005], "face": "front", "distanceM": 0.16},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.145, 0.0144, fz + 0.001, 0.048, 0.0040],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.46, 0.51, 0.56, 1.0), export, render_thumbs, preview_dir)


def build_maipu_campus_family(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "maipu_campus_family"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("maipu_bronze", "maipu_amber", (0.90, 0.44, 0.10, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.360, 0.014
    h, fz, rz = _build_multi_u_shell(1, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="angled")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "RUN", "ALM"],
                     [-0.095, -0.079, -0.063, -0.047], [0.0155] * 4, fz, bm_cav, pal, root)
    # Console RJ45 + USB on left
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", -0.168, -0.004, fz + 0.0006, 0.014, 0.0112, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_CONSOLE", -0.168, -0.004, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "usb", -0.146, -0.006, fz + 0.0006, 0.013, 0.0065, depth=0.007)

    # Diagonal intake louver slots
    for i in range(6):
        C.add_box_to_bm(bm_cav, 0.0038, 0.022, 0.0014, -0.122 + i * 0.0075, -0.001, fz + 0.0002)

    _add_rj45_24_plus_sfp4(fz, bm_shield, bm_cav, bm_res, bm_gold, pal, root,
                           y_center=0.0, start_port=1, left_offset_mm=-64.0, sfp_left_mm=142.0)

    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz, mat_face, pal["led_status_off"], root)
    _add_rear_fans(2, 0.014, 0.0, rz, 0.056, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "maipu",
        "family": "Campus Switch",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "pending_verification",
        "focusZones": {
            "leds": {"center": [-0.180, 0.014, fz + 0.005], "face": "front", "distanceM": 0.13},
            "ports": {"center": [0.020, 0.0, fz + 0.005], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.152, 0.0, fz + 0.005], "face": "front", "distanceM": 0.15},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.145, 0.0144, fz + 0.001, 0.048, 0.0040],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.28, 0.27, 0.26, 1.0), export, render_thumbs, preview_dir)


def build_maipu_dc_family(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "maipu_dc_family"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("maipu_dc_graphite", "maipu_amber", (0.90, 0.44, 0.10, 1.0))
    body_w, body_d, bezel_d = 0.442, 0.520, 0.016
    h, fz, rz = _build_multi_u_shell(2, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="angled")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [-0.196, -0.180, -0.164, -0.148], [0.024] * 4, fz, bm_cav, pal, root)
    # 32x QSFP28 in 2 stacked banks of 16 (col 0..15 across 2U lower band)
    qsfp_left_mm = -194.0
    qsfp_pitch_mm = 21.8
    for col in range(16):
        px = (qsfp_left_mm + col * qsfp_pitch_mm) * 0.001
        for row_i, py in enumerate((0.004, -0.012)):
            port = col * 2 + row_i + 1
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                                  px, py, fz + 0.0008, 0.0182, 0.0086, depth=0.010,
                                  latch_top=(row_i == 1), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
            })
            C.add_led(f"PORT_LED_1_{port}", px, py + (0.0072 if row_i == 0 else -0.0072), fz + 0.0014,
                      0.0032, 0.0016, 0.002, pal["led_port_off"], root, {
                          "component_type": "port_led", "slot": 1, "subslot": 0,
                          "port_index": port, "connection_face": "front",
                      })

    # Console & MGMT on right upper corner
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", 0.172, 0.024, fz + 0.0008, 0.0135, 0.011, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_CONSOLE", 0.172, 0.024, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", 0.194, 0.024, fz + 0.0008, 0.0135, 0.011, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_MGMT", 0.194, 0.024, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 1,
        "media": "mgmt_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })

    # Rear panel: 4 large fans + dual 2U hot-swap PSUs
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.004, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz,
                       mat_face, pal["led_status_off"], root, psu_y=-0.014, psu_w=0.104, psu_h=0.044)
    _add_rear_fans(4, 0.022, 0.004, rz, 0.056, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "maipu",
        "family": "DataCenter Switch",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 2,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "pending_verification",
        "focusZones": {
            "leds": {"center": [-0.172, 0.024, fz + 0.005], "face": "front", "distanceM": 0.16},
            "ports": {"center": [-0.020, -0.004, fz + 0.005], "face": "front", "distanceM": 0.28},
            "uplinks": {"center": [0.180, 0.024, fz + 0.005], "face": "front", "distanceM": 0.16},
            "psu": {"center": [0.0, -0.014, rz - 0.010], "face": "rear", "distanceM": 0.30},
        },
        "rackvisionSilkscreen": [-0.130, 0.030, fz + 0.001, 0.072, 0.008],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.22, 0.23, 0.26, 1.0), export, render_thumbs, preview_dir)


def build_dptech_campus_family(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "dptech_campus_family"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("dptech_steel", "dptech_cobalt", (0.20, 0.55, 0.92, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.380, 0.014
    h, fz, rz = _build_multi_u_shell(1, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="vertical")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "STA", "ACT"],
                     [-0.095, -0.079, -0.063, -0.047], [0.0155] * 4, fz, bm_cav, pal, root)
    C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45", -0.172, -0.004, fz + 0.0006, 0.014, 0.0112, depth=0.008)
    C.add_anchor("PORT_ANCHOR_FRONT_0_CONSOLE", -0.172, -0.004, fz + 0.003, root, {
        "component_type": "port_anchor", "slot": 0, "subslot": 0, "port_index": 0,
        "media": "console_rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
    })
    # Distinct DPtech vertical louver vent bank
    for i in range(8):
        C.add_box_to_bm(bm_cav, 0.0028, 0.024, 0.0014, -0.140 + i * 0.0068, -0.001, fz + 0.0002)

    _add_rj45_24_plus_sfp4(fz, bm_shield, bm_cav, bm_res, bm_gold, pal, root,
                           y_center=0.0, start_port=1, left_offset_mm=-64.0, sfp_left_mm=142.0)

    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz, mat_face, pal["led_status_off"], root)
    _add_rear_fans(2, 0.014, 0.0, rz, 0.056, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "dptech",
        "family": "LSW Series",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "pending_verification",
        "focusZones": {
            "leds": {"center": [-0.180, 0.014, fz + 0.005], "face": "front", "distanceM": 0.13},
            "ports": {"center": [0.020, 0.0, fz + 0.005], "face": "front", "distanceM": 0.24},
            "uplinks": {"center": [0.152, 0.0, fz + 0.005], "face": "front", "distanceM": 0.15},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.145, 0.0144, fz + 0.001, 0.048, 0.0040],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.30, 0.39, 0.49, 1.0), export, render_thumbs, preview_dir)


def build_dptech_dc_family(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "dptech_dc_family"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("dptech_dc_navy", "dptech_electric", (0.15, 0.60, 0.96, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.460, 0.014
    h, fz, rz = _build_multi_u_shell(1, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="angled")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [-0.095, -0.079, -0.063, -0.047], [0.0155] * 4, fz, bm_cav, pal, root)
    _add_port_matrix_sfp48_qsfp(8, fz, bm_shield, bm_cav, bm_res, bm_gold, pal, root, y_center=-0.0018)

    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.003, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz, mat_face, pal["led_status_off"], root)
    _add_rear_fans(5, 0.013, 0.0, rz, 0.036, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "dptech",
        "family": "LSW/DPX DC",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 1,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "pending_verification",
        "focusZones": {
            "leds": {"center": [-0.180, 0.014, fz + 0.005], "face": "front", "distanceM": 0.13},
            "ports": {"center": [-0.045, -0.002, fz + 0.005], "face": "front", "distanceM": 0.25},
            "uplinks": {"center": [0.162, -0.002, fz + 0.005], "face": "front", "distanceM": 0.16},
            "psu": {"center": [0.0, 0.0, rz - 0.010], "face": "rear", "distanceM": 0.28},
        },
        "rackvisionSilkscreen": [-0.145, 0.0144, fz + 0.001, 0.048, 0.0040],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.18, 0.23, 0.30, 1.0), export, render_thumbs, preview_dir)


def build_generic_switch_2u(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "generic_switch_2u"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("generic_graphite", "generic_trim", (0.50, 0.55, 0.62, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.420, 0.014
    h, fz, rz = _build_multi_u_shell(2, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="vertical")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    _add_status_leds(["SYS", "PWR", "FAN"], [-0.196, -0.178, -0.160], [0.025] * 3, fz, bm_cav, pal, root)
    # Two stacked rows of 24x RJ45 + 4x SFP+ + 4x QSFP28
    _add_rj45_24_plus_sfp4(fz, bm_shield, bm_cav, bm_res, bm_gold, pal, root,
                           y_center=0.008, start_port=1, left_offset_mm=-110.0, sfp_left_mm=98.0)
    # Lower 24x RJ45 (ports 29..52) + 4x QSFP28
    pitch = 0.0148
    for bank_i, left_mm in enumerate((-110.0, -14.0)):
        for col in range(6):
            px = (left_mm + col * 14.8) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = 29 + bank_i * 12 + col * 2 + row_i
                py = -0.022 + s * 0.0066
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      px, py, fz + 0.0008, 0.0132, 0.0112, depth=0.009, latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
                C.add_led(f"PORT_LED_1_{port}", px + 0.0038, -0.022 + s * 0.0136, fz + 0.0014,
                          0.0024, 0.0016, 0.002, pal["led_port_off"], root, {
                              "component_type": "port_led", "slot": 1, "subslot": 0,
                              "port_index": port, "connection_face": "front",
                          })
    for col in range(2):
        px = 0.148 + col * 0.022
        for row_i, s in enumerate((1, -1)):
            port = 53 + col * 2 + row_i
            py = -0.022 + s * 0.0068
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                                  px, py, fz + 0.0008, 0.0180, 0.0082, depth=0.010, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
                "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
            })

    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.004, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz,
                       mat_face, pal["led_status_off"], root, psu_y=-0.012, psu_w=0.100, psu_h=0.042)
    _add_rear_fans(2, 0.026, 0.004, rz, 0.082, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": "switch_2u",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 2,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "leds": {"center": [-0.178, 0.025, fz + 0.005], "face": "front", "distanceM": 0.16},
            "ports": {"center": [0.0, -0.005, fz + 0.005], "face": "front", "distanceM": 0.28},
            "uplinks": {"center": [0.155, -0.006, fz + 0.005], "face": "front", "distanceM": 0.18},
            "psu": {"center": [0.0, -0.012, rz - 0.010], "face": "rear", "distanceM": 0.30},
        },
        "rackvisionSilkscreen": [-0.120, 0.032, fz + 0.001, 0.080, 0.008],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.27, 0.29, 0.32, 1.0), export, render_thumbs, preview_dir)


def build_generic_switch_3u(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "generic_switch_3u"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("generic_graphite", "generic_trim", (0.50, 0.55, 0.62, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.460, 0.015
    h, fz, rz = _build_multi_u_shell(3, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="vertical")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Horizontal divider trims separating 3U bands
    for dy in (0.028, -0.004, -0.036):
        C.add_box_to_bm(bm_cav, body_w - 0.024, 0.0022, 0.0018, 0.0, dy, fz + 0.0004)
    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [-0.195, -0.175, -0.155, -0.135], [0.044] * 4, fz, bm_cav, pal, root)
    for i in range(16):
        C.add_box_to_bm(bm_cav, 0.009, 0.014, 0.0014, -0.080 + i * 0.016, 0.044, fz + 0.0002)

    # Row 1: 24x SFP+ (ports 1..24)
    for col in range(12):
        px = -0.180 + col * 0.016
        for row_i, s in enumerate((1, -1)):
            port = col * 2 + row_i + 1
            py = 0.012 + s * 0.0062
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                  px, py, fz + 0.0008, 0.0118, 0.0082, depth=0.009, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                "media": "sfp_plus", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })

    # Row 2: 24x SFP+ (ports 25..48)
    for col in range(12):
        px = -0.180 + col * 0.016
        for row_i, s in enumerate((1, -1)):
            port = 25 + col * 2 + row_i
            py = -0.020 + s * 0.0062
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                  px, py, fz + 0.0008, 0.0118, 0.0082, depth=0.009, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                "media": "sfp_plus", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })

    # Row 3: 6x QSFP28 + blank expansion bay
    for col in range(6):
        px = -0.165 + col * 0.024
        port = 49 + col
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                              px, -0.050, fz + 0.0008, 0.0182, 0.0086, depth=0.010, facing="+Z")
        C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, -0.050, fz + 0.003, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
            "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
        })
    C.add_box_to_bm(bm_shield, 0.145, 0.022, 0.003, 0.120, -0.050, fz + 0.0012)
    C.add_screw(bm_shield, bm_cav, 0.056, -0.050, fz + 0.0032, radius=0.0028, facing="+Z")
    C.add_screw(bm_shield, bm_cav, 0.184, -0.050, fz + 0.0032, radius=0.0028, facing="+Z")

    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.004, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz,
                       mat_face, pal["led_status_off"], root, psu_y=-0.026, psu_w=0.104, psu_h=0.044)
    _add_rear_fans(3, 0.028, 0.018, rz, 0.095, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": "switch_3u",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 3,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "leds": {"center": [-0.165, 0.044, fz + 0.005], "face": "front", "distanceM": 0.18},
            "ports": {"center": [-0.080, -0.005, fz + 0.005], "face": "front", "distanceM": 0.30},
            "uplinks": {"center": [-0.105, -0.050, fz + 0.005], "face": "front", "distanceM": 0.22},
            "psu": {"center": [0.0, -0.026, rz - 0.010], "face": "rear", "distanceM": 0.32},
        },
        "rackvisionSilkscreen": [-0.110, 0.054, fz + 0.001, 0.085, 0.008],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.27, 0.29, 0.32, 1.0), export, render_thumbs, preview_dir)


def build_generic_switch_4u(export=True, render_thumbs=False, preview_dir=None):
    import bmesh
    import common as C

    asset_key = "generic_switch_4u"
    C.clear_scene()
    root = C.create_root()
    pal, mat_face, _ = _vendor_mats("generic_graphite", "generic_trim", (0.50, 0.55, 0.62, 1.0))
    body_w, body_d, bezel_d = 0.440, 0.500, 0.014
    h, fz, rz = _build_multi_u_shell(4, body_w, body_d, bezel_d, mat_face, mat_face,
                                     pal["port_shield"], pal["cavity_dark"], root, handle_style="dual_bar")
    bm_shield, bm_cav, bm_res, bm_gold = bmesh.new(), bmesh.new(), bmesh.new(), bmesh.new()

    # Horizontal divider bars for 4U zones
    for dy in (0.044, 0.002, -0.040):
        C.add_box_to_bm(bm_cav, body_w - 0.024, 0.0024, 0.0018, 0.0, dy, fz + 0.0004)
    _add_status_leds(["SYS", "PWR", "FAN", "ALM"],
                     [-0.195, -0.175, -0.155, -0.135], [0.064] * 4, fz, bm_cav, pal, root)
    for i in range(18):
        C.add_box_to_bm(bm_cav, 0.009, 0.018, 0.0014, -0.090 + i * 0.0155, 0.062, fz + 0.0002)

    # Zone 2: 24x SFP+
    for col in range(12):
        px = -0.180 + col * 0.016
        for row_i, s in enumerate((1, -1)):
            port = col * 2 + row_i + 1
            py = 0.023 + s * 0.0062
            C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "sfp",
                                  px, py, fz + 0.0008, 0.0118, 0.0082, depth=0.009, latch_top=(s < 0), facing="+Z")
            C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                "media": "sfp_plus", "connection_face": "front", "plug_insert_depth_m": 0.008,
            })

    # Zone 3: 24x RJ45 + 4x QSFP28
    for bank_i, left_mm in enumerate((-180.0, -84.0)):
        for col in range(6):
            px = (left_mm + col * 14.8) * 0.001
            for row_i, s in enumerate((1, -1)):
                port = 25 + bank_i * 12 + col * 2 + row_i
                py = -0.019 + s * 0.0066
                C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "rj45",
                                      px, py, fz + 0.0008, 0.0132, 0.0112, depth=0.009, latch_top=(s < 0), facing="+Z")
                C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, py, fz + 0.003, root, {
                    "component_type": "port_anchor", "slot": 1, "subslot": 0, "port_index": port,
                    "media": "rj45", "connection_face": "front", "plug_insert_depth_m": 0.008,
                })
    for col in range(4):
        px = 0.092 + col * 0.025
        port = 49 + col
        C.add_connector_to_bm(bm_shield, bm_cav, bm_res, bm_gold, "qsfp28",
                              px, -0.019, fz + 0.0008, 0.0182, 0.0086, depth=0.010, facing="+Z")
        C.add_anchor(f"PORT_ANCHOR_FRONT_1_{port}", px, -0.019, fz + 0.003, root, {
            "component_type": "port_anchor", "slot": 1, "subslot": 1, "port_index": port,
            "media": "qsfp28", "connection_face": "front", "plug_insert_depth_m": 0.009,
        })

    # Zone 4: Dual front PSU bay covers with handles
    psu_y = -0.062
    for pi, ps in enumerate((-1, 1), start=1):
        px = ps * 0.102
        C.add_box_to_bm(bm_shield, 0.190, 0.034, 0.004, px, psu_y, fz + 0.0012)
        C.add_box_to_bm(bm_res, 0.038, 0.006, 0.008, px - 0.042, psu_y, fz + 0.005)
        for vi in range(5):
            C.add_box_to_bm(bm_cav, 0.006, 0.018, 0.0014, px + 0.018 + vi * 0.011, psu_y, fz + 0.0032)
        C.add_led(f"STATUS_LED_PWR_FRONT_PSU{pi}", px + 0.080, psu_y, fz + 0.0036, 0.004, 0.003, 0.002,
                  pal["led_status_off"], root, {
                      "component_type": "status_led", "led_channel": "power",
                      "module_id": f"PSU_{pi}", "connection_face": "front",
                  })

    # Rear panel: exhaust fan bank + dual rear PSU inlets
    C.add_box("GEO_REAR_PANEL", body_w - 0.006, h - 0.004, 0.004, 0.0, 0.0, rz + 0.0012,
              mat_face, parent=root, bevel=0.0008, bevel_segs=1)
    _add_rear_psu_pair(bm_shield, bm_cav, bm_res, bm_gold, body_w, h, rz,
                       mat_face, pal["led_status_off"], root, psu_y=-0.048, psu_w=0.108, psu_h=0.046)
    _add_rear_fans(3, 0.034, 0.026, rz, 0.104, pal, root)

    C._finalize_bm_obj("GEO_PORT_SHIELDS", bm_shield, pal["port_shield"], root, bevel_w=0.0, weighted_normal=False, uv_scale=6.0)
    C._finalize_bm_obj("GEO_PORT_CAVITIES", bm_cav, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_RESINS", bm_res, pal["cavity_dark"], root, bevel_w=0.0, weighted_normal=False)
    C._finalize_bm_obj("GEO_PORT_CONTACTS_GOLD", bm_gold, pal["gold"], root, bevel_w=0.0, weighted_normal=False)
    silk_mat = C.make_label_material(f"MAT_{asset_key.upper()}_SILK", f"silk_{asset_key}.png", alpha_blend=True)
    C.add_quad_label("BADGE_PLATE_SILK", body_w, h - 0.001, 0.0, 0.0, fz + 0.0004, silk_mat, parent=root, facing="+Z")

    extras = {
        "nexoraAssetSpec": "3.1",
        "assetKey": asset_key,
        "assetVersion": "3.1.0",
        "vendor": "generic",
        "family": "switch_4u",
        "category": "network_switch",
        "lodTier": "LOD0",
        "heightU": 4,
        "widthClass": "full_19in",
        "dimensionsM": [EAR_OUTER_W, h, body_d],
        "chassisBodyDepthM": body_d,
        "mountReference": "front_rail",
        "railFaceZ": RAIL_Z,
        "floorOffsetY": 0.0,
        "airflowDirection": "front_to_back",
        "dimensionStatus": "generic_standard",
        "focusZones": {
            "leds": {"center": [-0.165, 0.064, fz + 0.005], "face": "front", "distanceM": 0.20},
            "ports": {"center": [-0.040, 0.002, fz + 0.005], "face": "front", "distanceM": 0.34},
            "uplinks": {"center": [0.130, -0.019, fz + 0.005], "face": "front", "distanceM": 0.22},
            "psu": {"center": [0.0, psu_y, fz + 0.005], "face": "front", "distanceM": 0.32},
        },
        "rackvisionSilkscreen": [-0.110, 0.072, fz + 0.001, 0.095, 0.010],
    }
    _finalize_and_export(asset_key, f"network/switches/{asset_key}.blend", extras,
                         (0.27, 0.29, 0.32, 1.0), export, render_thumbs, preview_dir)


def build_generic_switch_8u(export=True, render_thumbs=False, preview_dir=None):
    _build_modular_chassis(
        "generic_switch_8u", "generic", "switch_8u", 8,
        0.442, 0.540, 0.014,
        "generic_graphite", (0.50, 0.55, 0.62, 1.0),
        "generic_standard", (0.27, 0.29, 0.32, 1.0),
        export, render_thumbs, preview_dir,
    )


BUILDERS = {
    "zte_campus_family": build_zte_campus_family,
    "zte_zxr10_5960_family": build_zte_zxr10_5960_family,
    "maipu_campus_family": build_maipu_campus_family,
    "maipu_dc_family": build_maipu_dc_family,
    "dptech_campus_family": build_dptech_campus_family,
    "dptech_dc_family": build_dptech_dc_family,
    "generic_switch_2u": build_generic_switch_2u,
    "generic_switch_3u": build_generic_switch_3u,
    "generic_switch_4u": build_generic_switch_4u,
    "generic_switch_8u": build_generic_switch_8u,
}


def main() -> None:
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    if "--gen-textures" in args:
        _gen_textures()
        return

    render_thumbs = "--no-thumbs" not in args
    only: set[str] | None = None
    preview_dir: Path | None = None
    i = 0
    while i < len(args):
        if args[i] == "--only" and i + 1 < len(args):
            only = {s.strip() for s in args[i + 1].split(",") if s.strip()}
            i += 2
            continue
        if args[i] == "--preview-dir" and i + 1 < len(args):
            preview_dir = Path(args[i + 1])
            i += 2
            continue
        i += 1

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    targets = [k for k in ALL_KEYS if only is None or k in only]
    for key in targets:
        print(f"=== Building {key} ===")
        BUILDERS[key](export=True, render_thumbs=render_thumbs, preview_dir=preview_dir)
    print(f"Done: built {len(targets)} Phase 3 switch assets.")


if __name__ == "__main__":
    main()
