"""Generate crisp PBR texture sets (BaseColor sRGB, ORM linear, Normal OpenGL +Y)
and high-res UV silkscreen plates for Nexora RackVision v3.1 Phase 0/1 assets.

Pure Pillow + stdlib (zero numpy dependency). Run with repo venv Python:
    .venv/Scripts/python.exe scripts/blender/generate_textures.py
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
TEX_DIR = ROOT / "assets" / "source" / "textures" / "v3"


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _save_png(img: Image.Image, rel: str) -> Path:
    out = TEX_DIR / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out, format="PNG", optimize=True)
    return out


def _height_to_normal(height_img: Image.Image, strength: float = 1.5) -> Image.Image:
    """Convert tiled L height image [0..255] to OpenGL (+Y up) tangent normal map."""
    w, h = height_img.size
    hp = height_img.load()
    out = Image.new("RGB", (w, h))
    op = out.load()
    scale = strength / 255.0
    for y in range(h):
        ym = (y - 1) % h
        yp = (y + 1) % h
        for x in range(w):
            xm = (x - 1) % w
            xp = (x + 1) % w
            dx = (hp[xp, y] - hp[xm, y]) * scale
            dy = (hp[x, yp] - hp[x, ym]) * scale
            nx, ny, nz = -dx, dy, 1.0
            inv = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
            op[x, y] = (
                max(0, min(255, int((nx * inv * 0.5 + 0.5) * 255.0))),
                max(0, min(255, int((ny * inv * 0.5 + 0.5) * 255.0))),
                max(0, min(255, int((nz * inv * 0.5 + 0.5) * 255.0))),
            )
    return out


def _make_orm_from_l(ao_img: Image.Image, rough_img: Image.Image, metal_val: float) -> Image.Image:
    m_byte = max(0, min(255, int(metal_val * 255.0)))
    m_img = Image.new("L", ao_img.size, m_byte)
    return Image.merge("RGB", (ao_img, rough_img, m_img))


def _save_flat_normal(prefix: str, size: int = 128) -> None:
    """Clean, ripple-free OpenGL tangent normal map for flat architectural sheet metal."""
    _save_png(Image.new("RGB", (size, size), (128, 128, 255)), f"{prefix}_normal.png")


def gen_brushed_metal(prefix: str, base_rgb: tuple[int, int, int], rough_base: float, metal_val: float,
                      size: int = 256, seed: int = 1, contrast: float = 0.035, normal_strength: float = 0.0) -> None:
    rng = random.Random(seed)
    # Fine straight 1D horizontal anisotropic brushing (zero low-freq wave or concentric Moire!)
    col_data, ao_data, r_data = [], [], []
    br, bg, bb = base_rgb
    for y in range(size):
        row_shift = rng.gauss(0.0, 0.45)
        for x in range(size):
            fn = max(-1.0, min(1.0, row_shift + rng.gauss(0.0, 0.12)))
            mul = 1.0 + fn * contrast
            col_data.append((
                max(27, min(215, int(br * mul))),
                max(34, min(220, int(bg * mul))),
                max(44, min(226, int(bb * mul))),
            ))
            ao_data.append(248)
            r_data.append(max(92, min(210, int((rough_base - fn * 0.025) * 255))))

    col_img = Image.new("RGB", (size, size))
    col_img.putdata(col_data)
    ao_img = Image.new("L", (size, size))
    ao_img.putdata(ao_data)
    rough_img = Image.new("L", (size, size))
    rough_img.putdata(r_data)

    _save_png(col_img, f"{prefix}_albedo.png")
    _save_png(_make_orm_from_l(ao_img, rough_img, metal_val), f"{prefix}_orm.png")
    _save_flat_normal(prefix, size=64)


def gen_powder_coat(prefix: str, base_rgb: tuple[int, int, int], rough_base: float, metal_val: float,
                    size: int = 256, seed: int = 11, normal_strength: float = 0.0) -> None:
    rng = random.Random(seed)
    br, bg, bb = base_rgb
    col_data, ao_data, r_data = [], [], []
    for _ in range(size * size):
        fn = rng.gauss(0.0, 0.25)
        mul = 1.0 + fn * 0.04
        col_data.append((
            max(27, min(215, int(br * mul))),
            max(34, min(220, int(bg * mul))),
            max(44, min(226, int(bb * mul))),
        ))
        ao_data.append(246)
        r_data.append(max(105, min(215, int((rough_base + fn * 0.03) * 255))))

    col_img = Image.new("RGB", (size, size))
    col_img.putdata(col_data)
    ao_img = Image.new("L", (size, size))
    ao_img.putdata(ao_data)
    rough_img = Image.new("L", (size, size))
    rough_img.putdata(r_data)

    _save_png(col_img, f"{prefix}_albedo.png")
    _save_png(_make_orm_from_l(ao_img, rough_img, metal_val), f"{prefix}_orm.png")
    _save_flat_normal(prefix, size=64)


def gen_hex_perforation(prefix: str, size: int = 512) -> None:
    """Tileable 78%-open hexagonal mesh perforation with RGBA alpha + crisp normal + ORM."""
    img_a = Image.new("L", (size, size), 255)
    img_h = Image.new("L", (size, size), 220)
    draw_a = ImageDraw.Draw(img_a)
    draw_h = ImageDraw.Draw(img_h)
    cols = 16
    dx = size / cols
    dy = dx * math.sqrt(3) / 2.0
    rows = int(round(size / dy))
    dy = size / rows
    r = dx * 0.37
    for row in range(-1, rows + 2):
        cy = row * dy
        ox = (dx * 0.5) if (row % 2 == 1) else 0.0
        for col in range(-1, cols + 2):
            cx = col * dx + ox
            pts = [
                (cx + r * math.cos(math.radians(60 * k + 30)),
                 cy + r * math.sin(math.radians(60 * k + 30)))
                for k in range(6)
            ]
            pts_rim = [
                (cx + (r * 1.12) * math.cos(math.radians(60 * k + 30)),
                 cy + (r * 1.12) * math.sin(math.radians(60 * k + 30)))
                for k in range(6)
            ]
            draw_h.polygon(pts_rim, fill=140)
            draw_h.polygon(pts, fill=30)
            draw_a.polygon(pts, fill=0)

    rng = random.Random(77)
    r_ch = Image.new("L", (size, size))
    g_ch = Image.new("L", (size, size))
    b_ch = Image.new("L", (size, size))
    rd, gd, bd = [], [], []
    for _ in range(size * size):
        n = rng.randint(-4, 4)
        rd.append(max(28, min(70, 46 + n)))
        gd.append(max(34, min(80, 54 + n)))
        bd.append(max(44, min(92, 64 + n)))
    r_ch.putdata(rd)
    g_ch.putdata(gd)
    b_ch.putdata(bd)
    _save_png(Image.merge("RGBA", (r_ch, g_ch, b_ch, img_a)), f"{prefix}_albedo.png")

    h_blur = img_h.filter(ImageFilter.GaussianBlur(0.8))
    ao_img = Image.new("L", (size, size))
    ao_img.putdata([max(115, min(255, int(140 + v * 0.45))) for v in h_blur.getdata()])
    rough_img = Image.new("L", (size, size), int(0.44 * 255))
    _save_png(_make_orm_from_l(ao_img, rough_img, 0.72), f"{prefix}_orm.png")
    _save_png(_height_to_normal(h_blur, 2.2), f"{prefix}_normal.png")


def gen_rack_rail_ruler(total_u: int = 42, rel: str = "rack_rail_42u.png") -> None:
    w, h = 96, 1024
    img = Image.new("RGB", (w, h), (146, 158, 170))
    draw = ImageDraw.Draw(img)
    rng = random.Random(42)
    for x in range(w):
        g = rng.randint(-5, 5)
        draw.line([(x, 0), (x, h)], fill=(146 + g, 158 + g, 170 + g))
    font = _load_font(15, bold=True)
    font_sm = _load_font(10, bold=True)
    uh = h / total_u
    for u in range(1, total_u + 1):
        y_bot = h - (u - 1) * uh
        y_top = h - u * uh
        y_mid = (y_bot + y_top) * 0.5
        draw.line([(0, y_top), (w, y_top)], fill=(28, 36, 46), width=1)
        if u % 5 == 0 or u == 1 or u == total_u:
            draw.rectangle([(3, y_top + 1), (12, y_bot - 1)], fill=(18, 155, 215))
        txt = f"{u:02d}"
        bbox = draw.textbbox((0, 0), txt, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text((w * 0.56 - tw * 0.5, y_mid - th * 0.58), txt, fill=(22, 30, 40), font=font)
        for frac in (0.143, 0.5, 0.857):
            yt = y_top + frac * uh
            draw.line([(w - 10, yt), (w, yt)], fill=(45, 58, 72), width=1)
        if u == total_u:
            draw.text((16, y_top + 2), "U", fill=(18, 155, 215), font=font_sm)
    _save_png(img, rel)


def _draw_label_strip(path_rel: str, width: int, height: int, bg: tuple[int, int, int],
                      fg: tuple[int, int, int], accent: tuple[int, int, int],
                      brand: str, model: str, sub: str) -> None:
    img = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([(0, 0), (max(10, height // 5), height)], fill=accent)
    draw.line([(0, height - 2), (width, height - 2)], fill=accent, width=2)
    f_brand = _load_font(int(height * 0.48), bold=True)
    f_model = _load_font(int(height * 0.34), bold=True)
    f_sub = _load_font(int(height * 0.22), bold=False)
    x0 = max(18, int(height * 0.34))
    draw.text((x0, int(height * 0.08)), brand, fill=accent if bg[0] < 100 else (180, 28, 38), font=f_brand)
    b_box = draw.textbbox((x0, 0), brand, font=f_brand)
    draw.text((b_box[2] + int(height * 0.22), int(height * 0.22)), model, fill=fg, font=f_model)
    draw.text((x0, int(height * 0.64)), sub, fill=(148, 163, 184) if bg[0] < 100 else (72, 84, 98), font=f_sub)
    _save_png(img, path_rel)


def _make_gold_badge(path_rel: str, bg: tuple[int, int, int], accent: tuple[int, int, int],
                     brand: str, model: str, sub: str) -> None:
    _draw_label_strip(path_rel, 512, 64, bg=bg, fg=(222, 230, 238), accent=accent, brand=brand, model=model, sub=sub)


def gen_silkscreens() -> None:
    # Single compact RGBA front-panel silkscreen atlas for C9300-24P (badge + LEDs + ports + cyan bar = 1 mat!)
    img = Image.new("RGBA", (1024, 128), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    f_b = _load_font(17, bold=True)
    f_m = _load_font(13, bold=True)
    f_sm = _load_font(11, bold=True)
    mx = lambda mm: int((mm + 221.0) / 442.0 * 1024.0)
    # Cisco cyan left bar + bottom bank underlines
    d.rectangle([(mx(-216), 12), (mx(-212), 116)], fill=(0, 189, 221, 255))
    d.rectangle([(mx(-77), 112), (mx(11), 116)], fill=(0, 189, 221, 255))
    d.rectangle([(mx(17), 112), (mx(105), 116)], fill=(0, 189, 221, 255))
    d.rectangle([(mx(124), 112), (mx(206), 116)], fill=(0, 189, 221, 255))
    # Badge plate background (top-left above console/intake)
    d.rectangle([(mx(-152), 8), (mx(-78), 38)], fill=(30, 40, 52, 255))
    d.rectangle([(mx(-152), 8), (mx(-148), 38)], fill=(0, 189, 221, 255))
    d.text((mx(-145), 10), "CISCO", fill=(0, 200, 232, 255), font=f_b)
    d.text((mx(-145), 25), "C9300-24P", fill=(220, 228, 236, 255), font=_load_font(10, bold=True))
    # Left LED legends
    for lbl, y_px in [("SYST", 18), ("STAT", 36), ("PS", 54), ("XPS", 72), ("SP", 90)]:
        d.text((mx(-196), y_px), lbl, fill=(205, 218, 230, 255), font=_load_font(10, bold=True))
    d.text((mx(-179), 12), "CON", fill=(175, 205, 225, 255), font=_load_font(10, bold=True))
    d.text((mx(-179), 106), "USB", fill=(175, 205, 225, 255), font=_load_font(10, bold=True))
    # Keep silkscreen badge crisp & LED legends completely unobstructed on C9300-24P
    for bank_i, left_mm in enumerate([-70.0, 24.0]):
        for col in range(6):
            cx_mm = left_mm + col * 14.8
            odd = bank_i * 12 + col * 2 + 1
            even = odd + 1
            d.text((mx(cx_mm) - 11, 13), f"{odd}", fill=(220, 230, 240, 255), font=f_sm)
            d.text((mx(cx_mm) - 11, 100), f"{even}", fill=(220, 230, 240, 255), font=f_sm)
    d.text((mx(124), 8), "SLOT 1 · NM-8X", fill=(0, 202, 234, 255), font=f_m)
    _save_png(img, "silk_cisco_c9300_ports.png")

    _draw_label_strip(
        "silk_cisco_c9300_badge.png", 512, 64,
        bg=(34, 45, 58), fg=(220, 228, 236), accent=(0, 189, 221),
        brand="CISCO", model="Catalyst 9300-24P", sub="PoE+ · StackWise-480 · NM-8X",
    )

    # Single compact RGBA front-panel silkscreen atlas for H3C S6850-56HF (badge + red accents + 1..56 UNOBSTRUCTED!)
    img_h = Image.new("RGBA", (1024, 128), (0, 0, 0, 0))
    dh = ImageDraw.Draw(img_h)
    f_hs = _load_font(10, bold=True)
    f_hxs = _load_font(9, bold=True)
    # H3C signature subtle red accents (left strip + bank underlines flush at bottom)
    dh.rectangle([(mx(-216), 8), (mx(-212), 120)], fill=(208, 32, 42, 255))
    sfp_banks = [-200.4, -118.6, -36.8, 45.0]
    for bleft in sfp_banks:
        dh.rectangle([(mx(bleft - 6.8), 118), (mx(bleft + 5 * 12.6 + 6.8), 122)], fill=(208, 32, 42, 255))
    dh.rectangle([(mx(122.0), 118), (mx(204.2), 122)], fill=(208, 32, 42, 255))
    # Badge plate background cleanly above top row numbers (px 2..20!)
    dh.rectangle([(mx(-146), 2), (mx(-46), 21)], fill=(210, 216, 222, 255))
    dh.rectangle([(mx(-146), 2), (mx(-142), 21)], fill=(208, 32, 42, 255))
    dh.text((mx(-138), 3), "H3C", fill=(200, 26, 36, 255), font=_load_font(13, bold=True))
    dh.text((mx(-106), 5), "S6850-56HF", fill=(28, 36, 46, 255), font=_load_font(11, bold=True))
    for lbl, x_mm in [("SYS", -207.5), ("PWR", -191.5), ("FAN", -175.5)]:
        dh.text((mx(x_mm) - 8, 2), lbl, fill=(32, 40, 50, 255), font=f_hxs)
    # Odd port numbers cleanly ABOVE top row (px 25), even numbers cleanly BELOW bottom row (px 104)!
    for bi, bleft in enumerate(sfp_banks):
        for col in range(6):
            cx_mm = bleft + col * 12.6
            odd = bi * 12 + col * 2 + 1
            even = odd + 1
            bb_o = dh.textbbox((0, 0), f"{odd}", font=f_hxs)
            bb_e = dh.textbbox((0, 0), f"{even}", font=f_hxs)
            dh.text((mx(cx_mm) - (bb_o[2] - bb_o[0]) * 0.5, 25), f"{odd}", fill=(24, 32, 42, 255), font=f_hxs)
            dh.text((mx(cx_mm) - (bb_e[2] - bb_e[0]) * 0.5, 103), f"{even}", fill=(24, 32, 42, 255), font=f_hxs)
    for col in range(4):
        cx_mm = 132.6 + col * 20.4
        odd = 49 + col * 2
        even = odd + 1
        bb_o = dh.textbbox((0, 0), f"{odd}", font=f_hs)
        bb_e = dh.textbbox((0, 0), f"{even}", font=f_hs)
        dh.text((mx(cx_mm) - (bb_o[2] - bb_o[0]) * 0.5, 24), f"{odd}", fill=(180, 26, 36, 255), font=f_hs)
        dh.text((mx(cx_mm) - (bb_e[2] - bb_e[0]) * 0.5, 103), f"{even}", fill=(180, 26, 36, 255), font=f_hs)
    dh.text((mx(122), 3), "100G QSFP28 (49–56)", fill=(180, 26, 36, 255), font=_load_font(10, bold=True))
    _save_png(img_h, "silk_h3c_s6850_ports.png")

    _draw_label_strip(
        "silk_h3c_s6850_badge.png", 512, 64,
        bg=(206, 214, 222), fg=(32, 42, 54), accent=(214, 42, 52),
        brand="H3C", model="S6850-56HF", sub="48×25G SFP28 + 8×100G QSFP28",
    )

    _draw_label_strip(
        "silk_cisco_c9407r_badge.png", 512, 64,
        bg=(30, 40, 52), fg=(222, 230, 238), accent=(0, 189, 221),
        brand="CISCO", model="Catalyst 9407R", sub="7-Slot Modular Chassis · Dual SUP · 4×3200W",
    )
    for key, brand, model, sub, accent in [
        ("nm8x", "NM-8X", "8×10G SFP+", "C9300 Uplink Module", (0, 189, 221)),
        ("sup", "C9400-SUP-1", "Supervisor", "ACT / STBY · MGMT · 2×SFP+", (0, 189, 221)),
        ("lc48ux", "C9400-LC-48UX", "48× mGig RJ45", "PoE++ Linecard", (56, 189, 248)),
        ("lc48s", "C9400-LC-48S", "48×1G/10G SFP", "Fiber Linecard", (34, 211, 238)),
        ("lc36cq", "C9400-LC-36CQ", "36×100G QSFP28", "Core Spine Linecard", (245, 158, 11)),
        ("psu", "C9400-PWR-3200AC", "3200W AC", "200-240V ~ 16A", (0, 189, 221)),
    ]:
        _draw_label_strip(
            f"silk_fru_{key}.png", 512, 64,
            bg=(28, 38, 50), fg=(220, 228, 236), accent=accent,
            brand=brand, model=model, sub=sub,
        )
    _draw_label_strip(
        "silk_c9407r_leds.png", 512, 64,
        bg=(28, 36, 48), fg=(214, 224, 234), accent=(0, 189, 221),
        brand="SYS", model="PWR  FAN", sub="ALM  TEMP  STATUS",
    )
    _draw_label_strip(
        "silk_rack_badge.png", 512, 96,
        bg=(28, 36, 46), fg=(220, 228, 236), accent=(18, 155, 215),
        brand="NEXORA", model="42U 600×1000", sub="EIA-310-D · 19\" SERVER RACK",
    )


def main() -> None:
    TEX_DIR.mkdir(parents=True, exist_ok=True)
    # Compact 128/256px tiling PBR sets keep every uncompressed PNG GLB well inside §4.4 KB budgets!
    gen_powder_coat("rack_frame_dark", (44, 53, 64), rough_base=0.54, metal_val=0.32, size=128, seed=1)
    gen_powder_coat("rack_side_graphite", (58, 69, 82), rough_base=0.52, metal_val=0.36, size=128, seed=2)
    gen_brushed_metal("galv_steel", (142, 152, 162), rough_base=0.44, metal_val=0.68, size=128, seed=3, contrast=0.03)
    gen_hex_perforation("rack_hex_mesh", size=256)
    gen_rack_rail_ruler(42, "rack_rail_42u.png")
    # Authentic dark charcoal/gunmetal anodized aluminum (Cisco) & satin brushed silver (H3C)
    gen_brushed_metal("cisco_gunmetal", (42, 50, 60), rough_base=0.48, metal_val=0.52, size=128, seed=10, contrast=0.035)
    gen_brushed_metal("cisco_body", (52, 62, 74), rough_base=0.50, metal_val=0.48, size=128, seed=11, contrast=0.03)
    gen_brushed_metal("h3c_silver", (162, 170, 178), rough_base=0.48, metal_val=0.56, size=128, seed=20, contrast=0.04)
    gen_brushed_metal("h3c_body", (130, 138, 148), rough_base=0.50, metal_val=0.52, size=128, seed=21, contrast=0.03)
    gen_brushed_metal("port_shield", (166, 176, 186), rough_base=0.36, metal_val=0.78, size=128, seed=30, contrast=0.025)
    gen_powder_coat("polymer_dark", (38, 46, 56), rough_base=0.58, metal_val=0.14, size=128, seed=40)
    gen_silkscreens()
    print(f"Generated textures in {TEX_DIR}")


if __name__ == "__main__":
    main()
