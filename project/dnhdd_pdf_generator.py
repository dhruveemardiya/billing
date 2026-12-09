"""
dnhdd_pdf_generator.py
======================
Generates 2-page DNHDD Torrent Power bills (Diu & Daman, August 2026+)
matching the layout, typography, colors, calculations, charts, payment logos,
meter photo, Gujarati Rooftop Solar banner, and payment coupon of dddemobill.pdf
using ReportLab while preserving 100% of dynamic consumer & billing data.
"""

import io
import math
import os
from pypdf import PdfReader
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.colors import HexColor
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph
from reportlab.graphics.shapes import Drawing
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.barcode.code128 import Code128
from reportlab.graphics import renderPDF

import font_manager


PAGE_W, PAGE_H = A4  # 595.27 x 841.89 pt

# Color palette matching dddemobill.pdf
NAVY_TEXT = (0.118, 0.141, 0.200)       # #1E2433
TORRENT_GREEN = (0.345, 0.620, 0.267)   # #589E44
DNHDD_GREY = (0.420, 0.455, 0.416)      # #6B746A
SAGE_BG = (0.863, 0.886, 0.855)         # #DCE2DA
LIGHT_BOX_BG = (0.953, 0.961, 0.949)    # #F3F5F2
ROW_ALT_BG = (0.945, 0.955, 0.940)
BORDER_GREY = (0.62, 0.65, 0.62)
DARK_CHARCOAL = (0.12, 0.13, 0.15)
ICON_NAVY = (0.16, 0.22, 0.38)


def _y(top_pt: float) -> float:
    """Convert top-down PDF coordinate to ReportLab bottom-up coordinate."""
    return PAGE_H - top_pt


def _resolve_fonts():
    """Register and return (reg, med, bold, guj_reg, guj_bold) font names."""
    project_dir = os.path.dirname(os.path.abspath(__file__))
    demo_new = os.path.join(project_dir, "DEMONEWPDF.pdf")
    reg_fonts = {}
    if os.path.exists(demo_new):
        try:
            reg_fonts = font_manager.ensure_template_fonts_registered(demo_new)
        except Exception:
            reg_fonts = {}

    f_reg = "Manrope-Regular" if "Manrope-Regular" in reg_fonts else "Helvetica"
    f_med = "Manrope-Medium" if "Manrope-Medium" in reg_fonts else f_reg
    f_bold = "Manrope-Bold" if "Manrope-Bold" in reg_fonts else "Helvetica-Bold"

    try:
        guj_reg, guj_bold = font_manager.ensure_gujarati_fonts_registered()
    except Exception:
        guj_reg, guj_bold = f_reg, f_bold

    return f_reg, f_med, f_bold, guj_reg, guj_bold


def _ensure_dnhdd_meter_image() -> str:
    """
    Ensure static/images/dnhdd_meter.png exists by extracting/cropping the
    meter photograph from dddemobill.pdf (or demo.pdf) on first run.
    """
    project_dir = os.path.dirname(os.path.abspath(__file__))
    meter_img = os.path.join(project_dir, "static", "images", "dnhdd_meter.png")
    if os.path.exists(meter_img):
        return meter_img

    # Try extracting clean meter photo from demo.pdf first (unskewed digital image)
    demo_pdf = os.path.join(project_dir, "demo.pdf")
    if os.path.exists(demo_pdf):
        try:
            reader = PdfReader(demo_pdf)
            page0 = reader.pages[0]
            best_img = None
            best_area = 0
            for img_obj in page0.images:
                from PIL import Image
                im = Image.open(io.BytesIO(img_obj.data))
                w, h = im.size
                # Meter photo in demo.pdf is portrait/near-square (~200-600px)
                if 150 <= w <= 900 and 180 <= h <= 1100 and h >= w * 0.9:
                    if w * h > best_area:
                        best_area = w * h
                        best_img = im
            if best_img is not None:
                os.makedirs(os.path.dirname(meter_img), exist_ok=True)
                best_img.convert("RGB").save(meter_img, format="PNG")
                return meter_img
        except Exception:
            pass

    # Fallback: crop meter region from dddemobill.pdf page 0
    dd_pdf = os.path.join(project_dir, "dddemobill.pdf")
    if os.path.exists(dd_pdf):
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(dd_pdf)
            bmp = doc[0].render(scale=2.0)
            pil_im = bmp.to_pil()
            pw, ph = pil_im.size
            crop_box = (int(pw * 0.115), int(ph * 0.595), int(pw * 0.338), int(ph * 0.742))
            cropped = pil_im.crop(crop_box)
            os.makedirs(os.path.dirname(meter_img), exist_ok=True)
            cropped.save(meter_img, format="PNG")
            return meter_img
        except Exception:
            pass

    return ""


def _draw_qr(c, x: float, y_bottom: float, size: float, data: str):
    """Draw a crisp vector QR code with white quiet zone at (x, y_bottom)."""
    c.setFillColorRGB(1, 1, 1)
    c.rect(x - 2.0, y_bottom - 2.0, size + 4.0, size + 4.0, stroke=0, fill=1)
    qr = QrCodeWidget(data)
    bounds = qr.getBounds()
    bw = max(1.0, bounds[2] - bounds[0])
    bh = max(1.0, bounds[3] - bounds[1])
    d = Drawing(size, size, transform=[size / bw, 0, 0, size / bh, 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, x, y_bottom)


def _wrap_text(c, text: str, font: str, size: float, max_w: float):
    words = str(text or "").split()
    lines = []
    cur = []
    for w in words:
        cand = " ".join(cur + [w])
        if c.stringWidth(cand, font, size) <= max_w:
            cur.append(w)
        else:
            if cur:
                lines.append(" ".join(cur))
            cur = [w]
    if cur:
        lines.append(" ".join(cur))
    return lines


def _draw_dnhdd_donut(c, f_reg: str, f_bold: str, fixed_amt: float, energy_amt: float, fppca_amt: float):
    """Draw the 3-slice Major Bill Components donut matching dddemobill.pdf."""
    cx = 415.0
    cy = _y(440.0)
    r_out = 48.0
    r_in = 27.5

    comp_total = fixed_amt + energy_amt + fppca_amt
    calc_total = comp_total if comp_total > 0 else 1.0

    fixed_deg = (fixed_amt / calc_total) * 360.0
    energy_deg = (energy_amt / calc_total) * 360.0
    fppca_deg = (fppca_amt / calc_total) * 360.0

    # Counter-clockwise order matching dddemobill.pdf:
    # FPPCA (#6B7278) at lower-right ending at 10°; Fixed (#D0D4D8) at upper-right starting at 10°;
    # Energy (#1E2226) wrapping top-left-bottom.
    fppca_end = 10.0
    fppca_start = fppca_end - fppca_deg
    fixed_start = fppca_end
    energy_start = fixed_start + fixed_deg

    slices = [
        (fixed_start, fixed_deg, "#BFC4C9"),
        (fppca_start, fppca_deg, "#5A5F64"),
        (energy_start, energy_deg, "#1A1D20"),
    ]
    for s_ang, ext, col in slices:
        if ext > 0.01:
            c.setFillColor(HexColor(col))
            c.wedge(cx - r_out, cy - r_out, cx + r_out, cy + r_out, s_ang, ext, stroke=0, fill=1)

    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(1.4)
    for s_ang, _, _ in slices:
        rad = math.radians(s_ang)
        c.line(
            cx + (r_in - 0.5) * math.cos(rad), cy + (r_in - 0.5) * math.sin(rad),
            cx + (r_out + 0.5) * math.cos(rad), cy + (r_out + 0.5) * math.sin(rad),
        )

    c.setFillColorRGB(1, 1, 1)
    c.circle(cx, cy, r_in, stroke=0, fill=1)

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 8.5)
    c.drawCentredString(cx, cy + 4.0, "₹")
    c.setFont(f_bold, 9.0)
    c.drawCentredString(cx, cy - 7.5, f"{comp_total:,.2f}")

    # Leader lines strictly from each slice's actual outer circumference
    c.setStrokeColorRGB(0.25, 0.25, 0.25)
    c.setLineWidth(0.55)

    def _in_arc(ang_deg, start_deg, ext_deg):
        a = ang_deg % 360.0
        s = start_deg % 360.0
        e = (s + ext_deg) % 360.0
        return (s <= a <= e) if s <= e else (a >= s or a <= e)

    # 1. Fixed Charges (upper-right)
    ty_fix = cy + 22.0
    ang_fix_std = math.degrees(math.asin(min(1.0, max(-1.0, (ty_fix - cy) / r_out)))) % 360.0
    if _in_arc(ang_fix_std, fixed_start, fixed_deg):
        sx_fix = cx + math.sqrt(max(0.0, r_out ** 2 - (ty_fix - cy) ** 2))
        c.line(sx_fix, ty_fix, 484.0, ty_fix)
    else:
        fix_rad = math.radians(fixed_start + min(fixed_deg * 0.5, 25.0))
        sx_fix = cx + r_out * math.cos(fix_rad)
        sy_fix = cy + r_out * math.sin(fix_rad)
        c.line(sx_fix, sy_fix, 472.0, ty_fix)
        c.line(472.0, ty_fix, 484.0, ty_fix)
    c.setFont(f_bold, 8.0)
    c.drawString(489.0, ty_fix - 1.0, f"₹{fixed_amt:,.2f}")
    c.setFont(f_reg, 7.0)
    c.drawString(489.0, ty_fix - 10.0, "Fixed Charges")

    # 2. FPPCA Charges (lower-right)
    ty_fpp = cy - 8.0
    ang_fpp_std = (360.0 + math.degrees(math.asin(min(1.0, max(-1.0, (ty_fpp - cy) / r_out))))) % 360.0
    if _in_arc(ang_fpp_std, fppca_start, fppca_deg):
        sx_fpp = cx + math.sqrt(max(0.0, r_out ** 2 - (ty_fpp - cy) ** 2))
        c.line(sx_fpp, ty_fpp, 484.0, ty_fpp)
    else:
        fpp_rad = math.radians(fppca_start + fppca_deg * 0.5)
        sx_fpp = cx + r_out * math.cos(fpp_rad)
        sy_fpp = cy + r_out * math.sin(fpp_rad)
        c.line(sx_fpp, sy_fpp, 472.0, ty_fpp)
        c.line(472.0, ty_fpp, 484.0, ty_fpp)
    c.setFont(f_bold, 8.0)
    c.drawString(489.0, ty_fpp - 1.0, f"₹{fppca_amt:,.2f}")
    c.setFont(f_reg, 7.0)
    c.drawString(489.0, ty_fpp - 10.0, "FPPCA Charges")

    # 3. Energy Charges (left)
    ty_eng = cy - 10.0
    ang_eng_std = 180.0 - math.degrees(math.asin(min(1.0, max(-1.0, (ty_eng - cy) / r_out))))
    if _in_arc(ang_eng_std, energy_start, energy_deg):
        sx_eng = cx - math.sqrt(max(0.0, r_out ** 2 - (ty_eng - cy) ** 2))
        c.line(sx_eng, ty_eng, 352.0, ty_eng)
    else:
        eng_rad = math.radians(energy_start + min(18.0, energy_deg * 0.5))
        sx_eng = cx + r_out * math.cos(eng_rad)
        sy_eng = cy + r_out * math.sin(eng_rad)
        ty_eng = max(cy - r_out + 4.0, min(cy + r_out - 4.0, sy_eng))
        c.line(sx_eng, sy_eng, 352.0, ty_eng)
    c.setFont(f_bold, 8.0)
    c.drawRightString(347.0, ty_eng - 1.0, f"₹{energy_amt:,.2f}")
    c.setFont(f_reg, 7.0)
    c.drawRightString(347.0, ty_eng - 10.0, "Energy")
    c.drawRightString(347.0, ty_eng - 19.0, "Charges")


def _draw_consumption_chart(c, f_reg: str, f_bold: str, values: dict):
    """Draw the 6-period Consumption Trend bar chart on Page 1."""
    axis_y = 636.0
    max_h = 80.0
    chart_x0 = 318.0
    chart_x1 = 556.0

    chart_vals = values.get("chart_values") or []
    valid_nums = [float(v) for v in chart_vals if v is not None]
    tallest = max(valid_nums) if valid_nums else 1.0
    scale_pt = (max_h * 0.80) / max(tallest, 1.0)

    hl_idx = values.get("highlight_bar_index")
    pair_gap = 10.5
    bar_w = 14.0
    intra_gap = 0.0
    x_start = chart_x0 + 6.0
    x_cursor = x_start
    last_bar_x1 = x_start

    for p_idx in range(6):
        m_lbl = str(values.get(f"chart_month_{p_idx}", ""))
        y_prev = str(values.get(f"chart_year_{p_idx * 2}", ""))
        y_curr = str(values.get(f"chart_year_{p_idx * 2 + 1}", ""))

        bx0_l = x_cursor
        bx0_r = bx0_l + bar_w + intra_gap
        last_bar_x1 = bx0_r + bar_w
        pair_center = (bx0_l + last_bar_x1) / 2.0

        for sub_idx, (bx, yr) in enumerate([(bx0_l, y_prev), (bx0_r, y_curr)]):
            v_idx = p_idx * 2 + sub_idx
            val = float(chart_vals[v_idx]) if v_idx < len(chart_vals) and chart_vals[v_idx] is not None else 0.0
            bh = min(val * scale_pt, max_h)
            if (hl_idx is not None and v_idx == hl_idx) or (hl_idx is None and v_idx == 11):
                col = (0.12, 0.13, 0.15)
            elif sub_idx == 0:
                col = (0.827, 0.835, 0.843)
            else:
                col = (0.494, 0.514, 0.533)
            c.setFillColorRGB(*col)
            c.rect(bx, _y(axis_y), bar_w, bh, stroke=0, fill=1)

            c.setFillColorRGB(*DARK_CHARCOAL)
            c.setFont(f_reg, 5.2)
            c.drawCentredString(bx + bar_w / 2.0, _y(axis_y - bh - 3.0), str(int(round(val))))

            if yr:
                c.setFont(f_reg, 5.2)
                c.drawCentredString(bx + bar_w / 2.0, _y(axis_y + 8.0), yr)

        if m_lbl:
            c.setFont(f_bold, 6.2)
            c.setFillColorRGB(*DARK_CHARCOAL)
            c.drawCentredString(pair_center, _y(axis_y + 17.0), m_lbl)

        x_cursor += (bar_w * 2 + intra_gap + pair_gap)

    c.setStrokeColorRGB(0.45, 0.45, 0.45)
    c.setLineWidth(0.7)
    c.line(x_start, _y(axis_y), last_bar_x1, _y(axis_y))


def _draw_polygon(c, pts: list, stroke: int = 0, fill: int = 1):
    """Draw a closed polygon on a ReportLab Canvas from [x0, y0, x1, y1, ...]."""
    p = c.beginPath()
    p.moveTo(pts[0], pts[1])
    for i in range(2, len(pts), 2):
        p.lineTo(pts[i], pts[i + 1])
    p.close()
    c.drawPath(p, stroke=stroke, fill=fill)


def _draw_payment_badges(c, f_reg: str, f_bold: str):
    """Draw branded vector payment badges matching dddemobill.pdf."""
    # Row 1: UPI | MobiKwik | G Pay
    y1 = _y(730.0)

    # 1. UPI (slanted/italicized + chevrons + tiny subtitle strictly within UPI width)
    c.saveState()
    c.setFillColorRGB(0.42, 0.44, 0.46)
    c.setFont("Helvetica-BoldOblique", 10.0)
    c.drawString(126.0, y1 + 0.5, "UPI")
    c.setFillColorRGB(0.88, 0.42, 0.12)
    _draw_polygon(c, [144.0, y1 + 7.5, 148.0, y1 + 4.0, 144.0, y1 + 0.5], stroke=0, fill=1)
    c.setFillColorRGB(0.10, 0.52, 0.24)
    _draw_polygon(c, [146.5, y1 + 7.5, 150.5, y1 + 4.0, 146.5, y1 + 0.5], stroke=0, fill=1)
    c.setFillColorRGB(0.35, 0.37, 0.40)
    c.setFont(f_reg, 1.95)
    c.drawString(126.0, y1 - 3.0, "UNIFIED PAYMENTS INTERFACE")
    c.restoreState()

    # 2. MobiKwik (teal badge + obiKwik)
    c.saveState()
    c.setFillColorRGB(0.0, 0.54, 0.48)
    c.roundRect(163.0, y1 - 2.0, 11.0, 11.0, 2.0, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-BoldOblique", 7.8)
    c.drawCentredString(168.5, y1 + 1.0, "M")
    c.setFillColorRGB(0.0, 0.54, 0.48)
    c.setFont(f_bold, 7.5)
    c.drawString(175.5, y1 + 0.8, "obiKwik")
    c.restoreState()

    # 3. G Pay (4-color G + grey Pay)
    c.saveState()
    gx, gy = 218.0, y1 + 4.2
    c.setLineWidth(1.6)
    c.setStrokeColorRGB(0.92, 0.26, 0.21)  # Red top
    c.arc(gx - 4.0, gy - 4.0, gx + 4.0, gy + 4.0, 40, 115)
    c.setStrokeColorRGB(0.98, 0.74, 0.02)  # Yellow left
    c.arc(gx - 4.0, gy - 4.0, gx + 4.0, gy + 4.0, 155, 65)
    c.setStrokeColorRGB(0.20, 0.66, 0.33)  # Green bottom
    c.arc(gx - 4.0, gy - 4.0, gx + 4.0, gy + 4.0, 220, 105)
    c.setStrokeColorRGB(0.26, 0.52, 0.96)  # Blue right
    c.arc(gx - 4.0, gy - 4.0, gx + 4.0, gy + 4.0, 325, 38)
    c.line(gx, gy, gx + 4.0, gy)
    c.setFillColorRGB(0.37, 0.39, 0.42)
    c.setFont(f_reg, 8.8)
    c.drawString(225.0, y1 + 1.0, "Pay")
    c.restoreState()

    # Row 2: PhonePe | amazon pay
    y2 = _y(748.0)
    c.saveState()
    px_c, py_c = 130.6, y2 + 3.4
    c.setFillColorRGB(0.37, 0.15, 0.62)
    c.circle(px_c, py_c, 4.6, stroke=0, fill=1)
    # Crisp vector Devanagari 'पे' inside PhonePe circle
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(0.75)
    c.setLineCap(1)
    c.setLineJoin(1)
    c.line(px_c - 2.2, py_c + 1.4, px_c + 2.2, py_c + 1.4)  # top bar
    c.line(px_c + 0.9, py_c + 1.4, px_c + 0.9, py_c - 2.1)  # right stem
    p_pe = c.beginPath()
    p_pe.moveTo(px_c - 1.3, py_c + 1.4)
    p_pe.lineTo(px_c - 1.3, py_c - 0.1)
    p_pe.curveTo(px_c - 1.3, py_c - 1.0, px_c + 0.9, py_c - 1.0, px_c + 0.9, py_c - 0.2)
    c.drawPath(p_pe, stroke=1, fill=0)
    c.line(px_c + 0.9, py_c + 1.4, px_c - 1.0, py_c + 2.9)  # matra
    c.setFillColorRGB(0.20, 0.20, 0.25)
    c.setFont(f_reg, 7.2)
    c.drawString(137.5, y2 + 1.0, "PhonePe")

    # amazon pay with dark smile + stacked double orange pay badge
    c.setFillColorRGB(0.14, 0.18, 0.22)
    c.setFont(f_bold, 7.6)
    c.drawString(176.0, y2 + 1.5, "amazon")
    c.setStrokeColorRGB(0.22, 0.24, 0.26)
    c.setLineWidth(0.75)
    p_sm = c.beginPath()
    p_sm.moveTo(180.0, y2 - 0.5)
    p_sm.curveTo(186.0, y2 - 2.3, 195.0, y2 - 2.3, 200.5, y2 - 0.5)
    c.drawPath(p_sm, stroke=1, fill=0)

    # Stacked orange card behind
    c.setFillColorRGB(0.95, 0.62, 0.22)
    c.roundRect(211.5, y2 - 0.2, 18.0, 10.5, 1.8, stroke=0, fill=1)
    # Front orange pay card
    c.setFillColorRGB(0.84, 0.44, 0.08)
    c.roundRect(209.5, y2 - 1.8, 18.0, 10.5, 1.8, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont(f_reg, 6.8)
    c.drawCentredString(218.5, y2 + 1.4, "pay")
    c.restoreState()

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 6.6)
    c.drawString(126.0, _y(762.0), "and many more!")
    c.setFont(f_bold, 6.6)
    c.drawString(126.0, _y(774.0), "Pay online on: connect.torrentpower.com")

    # Solid-border pill badges with tight equal padding, aligned cleanly with QR bottom (y = 792.0)
    pill_labels = ["NET BANKING", "DEBIT/CREDIT CARD", "ALL MOBILE WALLETS"]
    c.saveState()
    c.setStrokeColorRGB(0.28, 0.30, 0.32)
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setLineWidth(0.55)
    px_cur = 126.0
    for plbl in pill_labels:
        tw_p = c.stringWidth(plbl, f_bold, 5.2)
        pw = tw_p + 8.0
        c.roundRect(px_cur, _y(792.0), pw, 11.5, 2.5, stroke=1, fill=0)
        c.setFont(f_bold, 5.2)
        c.drawCentredString(px_cur + pw / 2.0, _y(788.2), plbl)
        px_cur += pw + 4.0
    c.restoreState()


def _draw_page1(c, consumer: dict, bill, values: dict, fonts: tuple):
    f_reg, f_med, f_bold, _guj_reg, _guj_bold = fonts
    area_upper = str(consumer.get("area") or "DIU").strip().upper()
    is_daman = (area_upper == "DAMAN")

    # 1. Header: TORRENT POWER | DNHDD (matching reference logo & T-swoosh)
    logo_x = 36.0
    torrent_size = 20.0
    c.setFillColorRGB(*NAVY_TEXT)
    c.setFont(f_bold, torrent_size)
    c.drawString(logo_x, _y(44.0), "TORRENT")
    tw = c.stringWidth("TORRENT", f_bold, torrent_size)

    # Subtle top-left bevel on first 'T' matching Torrent brand mark
    c.saveState()
    c.setFillColorRGB(1, 1, 1)
    _draw_polygon(c, [logo_x - 0.5, _y(29.5), logo_x + 2.6, _y(29.5), logo_x - 0.5, _y(31.8)], stroke=0, fill=1)
    c.restoreState()

    # Signature Torrent S-curve wave extending seamlessly from top-right of final 'T'
    sx0 = logo_x + tw - 1.8
    sy_bot = _y(31.5)
    sy_top = _y(29.8)
    c.saveState()
    c.setFillColorRGB(*NAVY_TEXT)
    p_sw = c.beginPath()
    p_sw.moveTo(sx0, sy_top)
    p_sw.curveTo(sx0 + 2.0, sy_top, sx0 + 2.4, sy_top + 1.1, sx0 + 4.8, sy_top + 1.1)
    p_sw.lineTo(sx0 + 4.8, sy_bot + 1.1)
    p_sw.curveTo(sx0 + 2.6, sy_bot + 1.1, sx0 + 2.2, sy_bot, sx0, sy_bot)
    p_sw.close()
    c.drawPath(p_sw, stroke=0, fill=1)
    c.restoreState()

    # POWER tightly tucked right-aligned under RENT
    c.setFillColorRGB(*TORRENT_GREEN)
    c.setFont(f_bold, 12.0)
    c.drawRightString(logo_x + tw - 3.5, _y(56.5), "POWER")

    # Thin vertical divider
    div_x = logo_x + tw + 12.0
    c.setStrokeColorRGB(0.50, 0.53, 0.49)
    c.setLineWidth(0.75)
    c.line(div_x, _y(27.5), div_x, _y(63.0))

    # DNHDD matching reference weight & position
    c.setFillColorRGB(*DNHDD_GREY)
    c.setFont(f_bold, 16.0)
    c.drawString(div_x + 7.5, _y(52.0), "DNHDD")

    # Header Metadata (matching reference: dist_code left-aligned under Area; Bill No value bold)
    dist_code = consumer.get("distribution_code") or ("DM03/DM030016/0189" if is_daman else "DI03/DI030016/0189")
    meta_rows = [
        ("Area", area_upper, False),
        (dist_code, "", False),
        ("T. No.", str(values.get("t_no") or "3004663341"), False),
        ("Billing mode", str(values.get("billing_mode") or "30 days"), False),
        ("Legacy No", str(values.get("legacy_no") or "DI17/579D2565"), False),
        ("Bill No", str(values.get("bill_no") or "206026940929"), True),
    ]
    c.setFillColorRGB(*DARK_CHARCOAL)
    my = 30.0
    for lbl, val, val_bold in meta_rows:
        if lbl:
            c.setFont(f_bold, 7.0)
            c.drawString(268.0, _y(my), lbl)
        if val:
            c.setFont(f_bold if val_bold else f_reg, 7.0)
            c.drawString(332.0, _y(my), val)
        my += 10.5

    # Right Customer-Care Section (grey rounded box ONLY on top helpline + headset icon)
    c.setFillColorRGB(0.902, 0.910, 0.898)
    c.roundRect(418.0, _y(72.0), 142.0, 52.0, 5.0, stroke=0, fill=1)
    c.setStrokeColorRGB(0.97, 0.98, 0.97)
    c.setLineWidth(1.5)
    c.line(508.0, _y(20.0), 508.0, _y(72.0))

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 6.2)
    c.drawString(424.0, _y(29.0), "Call our 24x7 helpline:")
    c.setFont(f_bold, 11.2)
    c.drawString(424.0, _y(41.0), "9099991912")
    c.setFont(f_reg, 6.0)
    c.drawString(424.0, _y(50.0), "Toll Free:")
    c.setFont(f_bold, 5.9)
    c.drawString(424.0, _y(58.0), "19126 | 1800-270-5551")
    c.drawString(424.0, _y(65.5), "1800-233-9500")

    # Customer-support headset agent line-art icon (fills right compartment matching reference)
    hx, hy = 534.0, _y(46.0)
    c.saveState()
    c.setStrokeColorRGB(*DARK_CHARCOAL)
    c.setFillColorRGB(0.902, 0.910, 0.898)
    c.setLineWidth(1.35)
    c.setLineCap(1)
    c.setLineJoin(1)

    # Double-arc headband
    c.arc(hx - 11.2, hy - 1.5, hx + 11.2, hy + 21.5, 0, 180)
    c.arc(hx - 9.0, hy + 0.5, hx + 9.0, hy + 19.3, 0, 180)

    # Face contour (lower U-curve) & hair parting wave
    p_face = c.beginPath()
    p_face.moveTo(hx - 8.6, hy + 9.0)
    p_face.curveTo(hx - 8.6, hy - 0.5, hx - 4.0, hy - 3.6, hx, hy - 3.6)
    p_face.curveTo(hx + 4.0, hy - 3.6, hx + 8.6, hy - 0.5, hx + 8.6, hy + 9.0)
    c.drawPath(p_face, stroke=1, fill=0)

    p_hair = c.beginPath()
    p_hair.moveTo(hx - 8.4, hy + 10.5)
    p_hair.curveTo(hx - 4.5, hy + 14.8, hx - 1.2, hy + 13.8, hx + 1.8, hy + 11.0)
    p_hair.curveTo(hx + 4.5, hy + 8.8, hx + 7.0, hy + 9.2, hx + 8.5, hy + 10.0)
    c.drawPath(p_hair, stroke=1, fill=0)

    # Hollow rounded ear cups
    c.roundRect(hx - 12.2, hy + 1.5, 3.6, 8.8, 1.6, stroke=1, fill=1)
    c.roundRect(hx + 8.6, hy + 1.5, 3.6, 8.8, 1.6, stroke=1, fill=1)

    # Neck
    c.line(hx - 3.2, hy - 2.6, hx - 3.2, hy - 6.8)
    c.line(hx + 3.2, hy - 2.6, hx + 3.2, hy - 6.8)

    # Curved mic boom & hollow tilted pill mic
    p_mic = c.beginPath()
    p_mic.moveTo(hx + 10.4, hy + 1.5)
    p_mic.curveTo(hx + 10.4, hy - 2.2, hx + 6.5, hy - 3.2, hx + 2.8, hy - 2.9)
    c.drawPath(p_mic, stroke=1, fill=0)

    c.saveState()
    c.translate(hx + 0.5, hy - 2.6)
    c.rotate(-12)
    c.roundRect(-2.6, -1.5, 5.2, 3.0, 1.4, stroke=1, fill=1)
    c.restoreState()

    # Rounded shoulders & double-lapel shirt collar
    p_sh = c.beginPath()
    p_sh.moveTo(hx - 3.2, hy - 6.8)
    p_sh.curveTo(hx - 7.5, hy - 7.5, hx - 15.5, hy - 9.2, hx - 15.5, hy - 14.5)
    p_sh.lineTo(hx - 15.5, hy - 18.2)
    p_sh.curveTo(hx - 15.5, hy - 21.0, hx - 13.5, hy - 21.5, hx - 10.5, hy - 21.5)
    p_sh.lineTo(hx + 10.5, hy - 21.5)
    p_sh.curveTo(hx + 13.5, hy - 21.5, hx + 15.5, hy - 21.0, hx + 15.5, hy - 18.2)
    p_sh.lineTo(hx + 15.5, hy - 14.5)
    p_sh.curveTo(hx + 15.5, hy - 9.2, hx + 7.5, hy - 7.5, hx + 3.2, hy - 6.8)
    c.drawPath(p_sh, stroke=1, fill=0)

    # Shirt collar flaps & V-neckline
    c.line(hx - 3.2, hy - 6.8, hx - 6.5, hy - 11.2)
    c.line(hx - 6.5, hy - 11.2, hx - 2.2, hy - 11.2)
    c.line(hx + 3.2, hy - 6.8, hx + 6.5, hy - 11.2)
    c.line(hx + 6.5, hy - 11.2, hx + 2.2, hy - 11.2)
    c.line(hx - 3.2, hy - 6.8, hx, hy - 13.2)
    c.line(hx + 3.2, hy - 6.8, hx, hy - 13.2)
    c.restoreState()

    # Bold reach-out heading + filled email/globe icons on white background below grey box
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 6.0)
    c.drawString(419.0, _y(80.5), "You can also reach out to us for any")
    c.drawString(419.0, _y(87.5), "complaint / Query by")

    # Filled dark envelope icon
    c.saveState()
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.rect(419.0, _y(95.5), 6.5, 4.4, stroke=0, fill=1)
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(0.6)
    c.line(419.3, _y(91.3), 422.25, _y(93.6))
    c.line(425.2, _y(91.3), 422.25, _y(93.6))
    c.restoreState()
    c.setFont(f_reg, 5.9)
    c.drawString(428.0, _y(95.0), "connect.dnhdd@torrentpower.com")

    # Crisp globe icon
    gx, gy = 422.25, _y(100.5)
    c.saveState()
    c.setStrokeColorRGB(*DARK_CHARCOAL)
    c.setLineWidth(0.6)
    c.circle(gx, gy, 2.8, stroke=1, fill=0)
    c.line(gx - 2.8, gy, gx + 2.8, gy)
    c.line(gx, gy - 2.8, gx, gy + 2.8)
    c.restoreState()
    c.drawString(428.0, _y(102.5), "connect.torrentpower.com")

    # Thick stepped green ribbon separator (7.2pt thick, steeper S-step matching reference)
    c.saveState()
    c.setFillColorRGB(*TORRENT_GREEN)
    p_sep = c.beginPath()
    # Top edge: left (36, 112.0) -> tight S-step up at 218..224 -> right (560, 106.5)
    p_sep.moveTo(36.0, _y(112.0))
    p_sep.lineTo(218.0, _y(112.0))
    p_sep.curveTo(221.5, _y(112.0), 220.5, _y(106.5), 224.0, _y(106.5))
    p_sep.lineTo(560.0, _y(106.5))
    # Bottom edge: right (560, 113.7) -> tight S-step down at 225..219 -> left (36, 119.2)
    p_sep.lineTo(560.0, _y(113.7))
    p_sep.lineTo(225.0, _y(113.7))
    p_sep.curveTo(221.5, _y(113.7), 222.5, _y(119.2), 219.0, _y(119.2))
    p_sep.lineTo(36.0, _y(119.2))
    p_sep.close()
    c.drawPath(p_sep, stroke=0, fill=1)
    c.restoreState()

    # 2. YOUR DETAILS (crisp person-card 8= icon matching dddemobill.pdf)
    c.saveState()
    c.setStrokeColorRGB(*NAVY_TEXT)
    c.setLineCap(1)
    c.setLineJoin(1)
    c.setLineWidth(1.35)
    c.circle(41.5, _y(125.0), 2.2, stroke=1, fill=0)
    p_body = c.beginPath()
    p_body.moveTo(38.2, _y(132.8))
    p_body.lineTo(38.2, _y(129.8))
    p_body.curveTo(38.2, _y(127.3), 44.8, _y(127.3), 44.8, _y(129.8))
    p_body.lineTo(44.8, _y(132.8))
    p_body.lineTo(40.2, _y(132.8))
    c.drawPath(p_body, stroke=1, fill=0)
    c.setLineWidth(1.4)
    c.line(48.0, _y(125.8), 54.0, _y(125.8))
    c.line(48.0, _y(128.8), 54.0, _y(128.8))
    c.line(48.0, _y(131.8), 54.0, _y(131.8))
    c.restoreState()

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 10.0)
    c.drawString(60.0, _y(132.0), "YOUR DETAILS")

    c.setFont(f_bold, 8.0)
    c.drawString(36.0, _y(148.0), str(values.get("consumer_name") or ""))
    c.setFont(f_reg, 7.8)
    addr_lines = _wrap_text(c, values.get("address") or "", f_reg, 7.8, 170.0)
    ay = 157.5
    for al in addr_lines[:4]:
        c.drawString(36.0, _y(ay), al.upper())
        ay += 9.5

    ay = ay + 7.5
    c.drawString(36.0, _y(ay), f"Registered Mobile No : {values.get('mobile_no') or ''}")
    c.drawString(36.0, _y(ay + 9.5), "Registered E-Mail ID :")
    c.drawString(36.0, _y(ay + 19.0), str(values.get("email") or ""))

    load_kw = getattr(bill, "sanctioned_load_kw", 4.80) or 4.80
    mid_left = [
        ("CONTRACT DEMAND/LOAD", f"{load_kw:.2f} kW"),
        ("MAX.RECORDED DEMAND", "-"),
        ("BILLING DEMAND", "-"),
        ("POWER FACTOR", "-"),
    ]
    mly = 144.0
    for k, v in mid_left:
        c.setFont(f_bold, 6.5)
        c.drawString(218.0, _y(mly), k)
        c.setFont(f_reg, 7.8)
        c.drawString(218.0, _y(mly + 10.0), v)
        mly += 27.0

    mid_right = [
        ("BILLING MONTH", str(values.get("billing_month") or "")),
        ("READING DATE", str(values.get("reading_date") or "")),
        ("BILL DATE", str(values.get("bill_date") or "")),
        ("SUPPLY TYPE", str(values.get("supply_type") or "Three Phase")),
    ]
    mry = 144.0
    for k, v in mid_right:
        c.setFont(f_bold, 6.5)
        c.drawString(338.0, _y(mry), k)
        c.setFont(f_reg, 7.8)
        c.drawString(338.0, _y(mry + 10.0), v)
        mry += 27.0

    c.setFont(f_bold, 13.0)
    c.drawString(452.0, _y(148.0), "LT")
    c.setFont(f_bold, 6.5)
    c.drawString(452.0, _y(170.0), "CUSTOMER ID")
    c.setFont(f_bold, 10.5)
    c.drawString(452.0, _y(183.0), str(values.get("customer_id") or ""))

    cat_disp = "LTDS2" if str(consumer.get("category") or "").lower().startswith("res") else "COMMERCIAL"
    sub_disp = consumer.get("substation") or ("66 KV DAMAN SS" if is_daman else "66 KV MALALA SS")
    c.setFont(f_bold, 6.5)
    c.drawString(452.0, _y(201.0), "CATEGORY")
    c.setFont(f_reg, 7.8)
    c.drawString(452.0, _y(211.0), cat_disp)
    c.setFont(f_bold, 6.5)
    c.drawString(452.0, _y(228.0), "SUB STATION")
    c.setFont(f_reg, 7.8)
    c.drawString(452.0, _y(238.0), sub_disp)

    # 3. YOUR BILL Banner (#DCE2DA)
    c.setFillColorRGB(*SAGE_BG)
    c.rect(36.0, _y(346.0), 524.0, 76.0, stroke=0, fill=1)

    floored_due = float(math.floor(bill.total_amount_due))
    int_part, dec_part = f"{floored_due:,.2f}".split(".")
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 9.5)
    c.drawString(46.0, _y(286.0), "YOUR BILL")

    # Styled ₹ + large integer + smaller decimal (.00) matching reference
    amt_x = 46.0
    amt_y = _y(332.0)
    c.setFont(f_reg, 17.5)
    c.drawString(amt_x, amt_y + 1.5, "₹")
    amt_x += c.stringWidth("₹", f_reg, 17.5) + 0.5
    c.setFont(f_bold, 21.5)
    c.drawString(amt_x, amt_y, int_part)
    amt_x += c.stringWidth(int_part, f_bold, 21.5)
    c.setFont(f_bold, 11.5)
    c.drawString(amt_x, amt_y, f".{dec_part}")

    c.setFont(f_reg, 7.5)
    prev_line = values.get("previous_payment_line") or ""
    if prev_line:
        c.drawString(218.0, _y(286.0), prev_line)
    c.drawString(218.0, _y(297.0), "Cheque Payment due date is 3 working days before the bill due date.")

    c.setFont(f_bold, 6.8)
    c.drawString(218.0, _y(326.5), "DUE BY")
    c.setFont(f_reg, 8.2)
    c.drawString(218.0, _y(338.0), str(values.get("due_by_date") or ""))

    c.setFont(f_bold, 6.8)
    c.drawString(338.0, _y(319.0), "SECURITY")
    c.drawString(338.0, _y(326.5), "DEPOSIT HELD")
    c.setFont(f_reg, 8.2)
    sd_val = float(consumer.get("security_deposit") or 0)
    c.drawString(338.0, _y(338.0), f"₹{sd_val:,.2f}" if sd_val > 0 else "-")

    c.setFont(f_bold, 6.8)
    c.drawString(448.0, _y(319.0), "ADDITIONAL SECURITY")
    c.drawString(448.0, _y(326.5), "DEPOSIT REQUIRED")
    c.setFont(f_reg, 8.2)
    asd_val = float(consumer.get("additional_security") or 0)
    c.drawString(448.0, _y(338.0), f"₹{asd_val:,.2f}")

    # 4. METER DETAILS (Left - chamfered octagon box matching dddemobill.pdf)
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 8.5)
    c.drawString(36.0, _y(372.0), "METER DETAILS")

    bx0, by_top, bx1, by_bot, ch = 40.0, 384.0, 140.0, 485.0, 10.0
    c.saveState()
    c.setStrokeColorRGB(0.22, 0.24, 0.24)
    c.setLineWidth(0.75)
    _draw_polygon(c, [
        bx0 + ch, _y(by_top),
        bx1 - ch, _y(by_top),
        bx1, _y(by_top + ch),
        bx1, _y(by_bot - ch),
        bx1 - ch, _y(by_bot),
        bx0 + ch, _y(by_bot),
        bx0, _y(by_bot - ch),
        bx0, _y(by_top + ch),
    ], stroke=1, fill=0)
    c.restoreState()

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 8.0)
    c.drawCentredString((bx0 + bx1) / 2.0, _y(396.0), "Meter No.")
    c.setFont(f_reg, 7.5)
    c.drawCentredString((bx0 + bx1) / 2.0, _y(406.0), str(values.get("meter_no") or ""))

    meter_rows = [
        ("Present", "Reading", "", str(values.get("present_reading") or ""), 419.0),
        ("Past", "Reading", "-", str(values.get("past_reading") or ""), 437.0),
        ("Multiplier", "", "x", str(values.get("multiplier") or "1.00"), 455.0),
        ("Consumption", "", "", str(values.get("consumption_units") or ""), 475.0),
    ]
    for l1, l2, op_sym, val, ry in meter_rows:
        if l1 == "Consumption":
            c.setStrokeColorRGB(0.35, 0.37, 0.37)
            c.setLineWidth(0.55)
            c.line(47.0, _y(463.5), 133.0, _y(463.5))
        c.setFont(f_reg, 7.0)
        c.drawString(47.0, _y(ry), l1)
        if l2:
            c.drawString(47.0, _y(ry + 7.5), l2)
        val_y = _y(ry + (3.5 if l2 else 0.0))
        if op_sym:
            c.setFont(f_reg, 7.2)
            c.drawString(92.0, val_y, op_sym)
        c.setFont(f_bold if l1 == "Consumption" else f_reg, 7.5)
        c.drawRightString(133.0, val_y, val)

    # Consumption statement: only "<units> units" bold, rest regular (matching dddemobill.pdf)
    units_txt = f"{values.get('consumption_units') or '0'} units"
    cx_stmt = 36.0
    cy_stmt = _y(504.0)
    c.setFont(f_reg, 8.0)
    c.drawString(cx_stmt, cy_stmt, "You consumed ")
    cx_stmt += c.stringWidth("You consumed ", f_reg, 8.0)
    c.setFont(f_bold, 8.0)
    c.drawString(cx_stmt, cy_stmt, units_txt)
    cx_stmt += c.stringWidth(units_txt, f_bold, 8.0)
    c.setFont(f_reg, 8.0)
    c.drawString(cx_stmt, cy_stmt, " this billing cycle.")

    # Real meter photograph (extracted/cached from reference)
    meter_img = _ensure_dnhdd_meter_image()
    if meter_img and os.path.exists(meter_img):
        c.drawImage(meter_img, 42.0, _y(644.0), width=115.0, height=125.0, preserveAspectRatio=True, mask="auto")
    else:
        c.setFillColorRGB(*LIGHT_BOX_BG)
        c.setStrokeColorRGB(*BORDER_GREY)
        c.roundRect(42.0, _y(635.0), 112.0, 115.0, 6.0, stroke=1, fill=1)
        c.setFillColorRGB(*DARK_CHARCOAL)
        c.setFont(f_bold, 10.0)
        c.drawCentredString(98.0, _y(565.0), f"{int(consumer.get('end_reading') or 0):06d} kWh")
        c.setFont(f_reg, 6.5)
        c.drawCentredString(98.0, _y(585.0), f"MTR NO: {values.get('meter_no') or ''}")

    # 5. MAJOR BILL COMPONENTS (Right)
    c.setFont(f_bold, 8.5)
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.drawString(338.0, _y(372.0), "MAJOR BILL COMPONENTS")
    _draw_dnhdd_donut(c, f_reg, f_bold, bill.fixed_charges, bill.energy_charges, bill.fppca_charges)

    # 6. CONSUMPTION TREND (IN UNITS)
    c.setFont(f_bold, 8.5)
    c.drawString(318.0, _y(530.0), "CONSUMPTION TREND (IN UNITS)")
    _draw_consumption_chart(c, f_reg, f_bold, values)

    # 7. PAYMENT OPTIONS (Bottom, with hand-card/note icon matching dddemobill.pdf)
    c.setStrokeColorRGB(0.82, 0.84, 0.82)
    c.line(36.0, _y(668.0), 560.0, _y(668.0))
    c.saveState()
    c.setStrokeColorRGB(*NAVY_TEXT)
    c.setFillColorRGB(1, 1, 1)
    c.setLineWidth(0.95)
    c.setLineCap(1)
    c.setLineJoin(1)
    # Banknote behind (right-tilted slightly)
    c.rect(40.5, _y(685.5), 11.5, 6.8, stroke=1, fill=1)
    c.circle(47.2, _y(682.1), 1.3, stroke=1, fill=0)
    # Tilted credit card in front (-15 deg) with 3 horizontal stripes
    c.saveState()
    c.translate(42.5, _y(679.5))
    c.rotate(-15.0)
    c.roundRect(-6.0, -3.5, 11.0, 6.8, 1.0, stroke=1, fill=1)
    c.line(-5.0, 1.2, 4.0, 1.2)
    c.line(-5.0, -0.4, 4.0, -0.4)
    c.line(-5.0, -2.0, -0.5, -2.0)
    c.restoreState()
    # Hand + thumb holding from below
    p_hand = c.beginPath()
    p_hand.moveTo(41.5, _y(689.5))
    p_hand.lineTo(41.5, _y(683.0))
    p_hand.curveTo(41.5, _y(681.5), 43.8, _y(681.5), 43.8, _y(683.0))
    p_hand.lineTo(43.8, _y(685.8))
    p_hand.lineTo(47.2, _y(685.8))
    p_hand.curveTo(48.2, _y(685.8), 48.2, _y(687.5), 47.0, _y(688.5))
    p_hand.lineTo(45.5, _y(689.8))
    c.drawPath(p_hand, stroke=1, fill=1)
    c.restoreState()
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 9.0)
    c.drawString(56.0, _y(684.0), "PAYMENT OPTIONS")

    c.setFont(f_bold, 7.2)
    c.drawString(36.0, _y(702.0), "1. SCAN THIS QR CODE TO PAY USING MOBILE WALLETS")
    c.drawString(46.0, _y(711.0), "OR PAY ONLINE")

    qr_payload = f"upi://pay?pa=torrentpower@sbi&pn=DNHDD%20PDCL&tn={values.get('customer_id')}&am={floored_due:.2f}"
    _draw_qr(c, 44.0, _y(792.0), 72.0, qr_payload)
    _draw_payment_badges(c, f_reg, f_bold)

    # Right payment info (starting at x = 324.0 so zero overlap with badges)
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 7.2)
    c.drawString(324.0, _y(702.0), "2. PAY BY CASH (UP TO ₹5000/-) / CHEQUE")
    c.setFont(f_reg, 6.5)
    c.drawString(324.0, _y(718.0), 'You may pay your Bills at "Saral Seva Kendra" near by you.')
    c.drawString(324.0, _y(727.0), "Company Office addresses:")
    if is_daman:
        c.drawString(324.0, _y(740.0), "Vidyut Bhavan, Somnath Kachigam Road,")
        c.drawString(324.0, _y(749.0), "Dabhel, Daman - 396210.")
        c.drawString(324.0, _y(762.0), "11 KV Daman")
    else:
        c.drawString(324.0, _y(740.0), "Near The Daman & Diu State Co-Op.Bank Ltd,")
        c.drawString(324.0, _y(749.0), "Gangeshwar Mahadev road, Fudam, Diu - 362520.")
        c.drawString(324.0, _y(762.0), "11 KV Diu")
    c.drawString(324.0, _y(775.0), "CHEQUE/DD should be in favour of")
    c.setFont(f_reg, 6.5)
    c.drawString(324.0, _y(784.0), "DNHDD POWER DISTRIBUTION CORPORATION LIMITED")


_GDI_GUJ_LOADED = False


def _ensure_gdi_gujarati_fonts() -> bool:
    """Register Noto Sans Gujarati TTFs privately with Windows GDI for OpenType Indic shaping."""
    global _GDI_GUJ_LOADED
    if _GDI_GUJ_LOADED:
        return True
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes
        reg_path, bold_path = font_manager.get_gujarati_font_paths()
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        gdi32.AddFontResourceExW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        gdi32.AddFontResourceExW.restype = ctypes.c_int
        ok = False
        for p in (reg_path, bold_path):
            if p and os.path.exists(p):
                if gdi32.AddFontResourceExW(p, 0x10, None) > 0:
                    ok = True
        _GDI_GUJ_LOADED = ok
        return ok
    except Exception:
        return False


def _render_shaped_gujarati_png(text: str, max_w_pt: float, font_size_pt: float, bold: bool = False, rgb=(27, 36, 60)):
    """
    Render OpenType-shaped Gujarati text at 5x resolution using Windows GDI/Uniscribe
    so pre-base vowel signs (િ) and conjuncts (સ્ટ, ક્ષ, ત્વ, ર્ણ, ક્ટ્રિ) shape accurately.
    Returns (ImageReader, w_pt, h_pt) or None on failure.
    """
    if not _ensure_gdi_gujarati_fonts():
        return None
    try:
        import ctypes
        from ctypes import wintypes
        from PIL import Image, ImageOps
        from reportlab.lib.utils import ImageReader

        scale = 5.0
        px_w = max(8, int(math.ceil(max_w_pt * scale)))
        px_font = max(10, int(round(font_size_pt * scale)))

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.ReleaseDC.restype = ctypes.c_int
        user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        user32.DrawTextW.restype = ctypes.c_int

        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.DeleteDC.restype = wintypes.BOOL
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
        ]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteObject.restype = wintypes.BOOL
        gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetBkMode.restype = ctypes.c_int
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        gdi32.SetTextColor.restype = wintypes.COLORREF

        screen_dc = user32.GetDC(None)
        hdc = gdi32.CreateCompatibleDC(screen_dc)
        hfont = gdi32.CreateFontW(
            -px_font, 0, 0, 0, 700 if bold else 400,
            0, 0, 0, 1, 4, 0, 4, 0, "Noto Sans Gujarati",
        )
        old_font = gdi32.SelectObject(hdc, hfont)

        # Measure required height
        calc_rect = wintypes.RECT(0, 0, px_w, 0)
        flags = 0x0010 | 0x0800  # DT_WORDBREAK | DT_NOPREFIX
        user32.DrawTextW(hdc, text, -1, ctypes.byref(calc_rect), flags | 0x0400)  # DT_CALCRECT
        px_h = max(8, int(calc_rect.bottom) + 6)

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = px_w
        bmi.biHeight = -px_h  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0  # BI_RGB

        bits = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(hdc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old_bmp = gdi32.SelectObject(hdc, hbmp)

        ctypes.memset(bits, 0xFF, px_w * px_h * 4)  # solid white background
        gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
        gdi32.SetTextColor(hdc, 0x000000)  # pure black text

        draw_rect = wintypes.RECT(0, 0, px_w, px_h)
        user32.DrawTextW(hdc, text, -1, ctypes.byref(draw_rect), flags)

        raw_buf = (ctypes.c_ubyte * (px_w * px_h * 4)).from_address(bits.value)
        im_bgra = Image.frombuffer("RGBA", (px_w, px_h), bytes(raw_buf), "raw", "BGRA", 0, 1)
        im_gray = im_bgra.convert("L")
        alpha = ImageOps.invert(im_gray)
        out_im = Image.new("RGBA", (px_w, px_h), (rgb[0], rgb[1], rgb[2], 255))
        out_im.putalpha(alpha)

        gdi32.SelectObject(hdc, old_bmp)
        gdi32.SelectObject(hdc, old_font)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteObject(hfont)
        gdi32.DeleteDC(hdc)
        user32.ReleaseDC(None, screen_dc)

        buf = io.BytesIO()
        out_im.save(buf, format="PNG")
        buf.seek(0)
        return ImageReader(buf), px_w / scale, px_h / scale
    except Exception:
        return None


def _draw_shaped_gujarati_block(c, x: float, y_top: float, max_w: float, text: str, font_size: float, bold: bool, fallback_para, center_in_h: float = None):
    """Draw single-layer OpenType-shaped Gujarati image (falling back to Paragraph only if GDI fails)."""
    res = _render_shaped_gujarati_png(text, max_w, font_size, bold=bold)
    if res is not None:
        img_reader, iw, ih = res
        if center_in_h is not None:
            draw_y_img = _y(y_top + center_in_h / 2.0) - ih / 2.0
        else:
            draw_y_img = _y(y_top) - ih
        c.drawImage(img_reader, x, draw_y_img, width=iw, height=ih, mask="auto")
    else:
        _, ph = fallback_para.wrap(max_w, 80.0)
        draw_y_txt = (_y(y_top + center_in_h / 2.0) - ph / 2.0) if center_in_h is not None else (_y(y_top) - ph)
        fallback_para.drawOn(c, x, draw_y_txt)


def _draw_solar_banner_illustrations(c, cx0: float, cy_top: float, card_h: float, idx: int):
    """Draw rounded-square indigo icon badge overlapping the left edge of each solar card."""
    bw = 28.0
    bx = cx0 - 10.0
    by_bot = _y(cy_top + card_h / 2.0) - bw / 2.0
    ix = bx + bw / 2.0
    iy = by_bot + bw / 2.0

    c.saveState()
    c.setFillColorRGB(0.231, 0.298, 0.533)  # #3B4C88 indigo-blue badge
    c.roundRect(bx, by_bot, bw, bw, 6.0, stroke=0, fill=1)
    c.setStrokeColorRGB(1, 1, 1)
    c.setFillColorRGB(1, 1, 1)
    c.setLineWidth(0.85)
    c.setLineCap(1)
    c.setLineJoin(1)

    if idx == 0:
        # Detailed solar panel on stand + sun + inverter box + symmetrical cupped hands with cuffs
        c.setLineWidth(0.6)
        # Sun circle + rays (top-left)
        c.circle(ix - 5.5, iy + 6.5, 1.3, stroke=1, fill=0)
        for ang in range(0, 360, 60):
            rad = math.radians(ang)
            c.line(ix - 5.5 + 1.9 * math.cos(rad), iy + 6.5 + 1.9 * math.sin(rad),
                   ix - 5.5 + 2.7 * math.cos(rad), iy + 6.5 + 2.7 * math.sin(rad))
        # Small inverter/battery boxes on left
        c.rect(ix - 5.8, iy - 0.5, 2.4, 2.8, stroke=1, fill=0)
        c.rect(ix - 3.0, iy - 0.5, 1.8, 2.0, stroke=1, fill=0)
        # Tilted solar panel + stand
        _draw_polygon(c, [ix - 1.2, iy + 2.2, ix + 5.8, iy + 2.2, ix + 4.3, iy + 8.5, ix + 0.5, iy + 8.5], stroke=1, fill=0)
        c.line(ix + 1.2, iy + 2.2, ix + 2.0, iy + 8.5)
        c.line(ix + 3.5, iy + 2.2, ix + 3.3, iy + 8.5)
        c.line(ix - 0.6, iy + 4.3, ix + 5.3, iy + 4.3)
        c.line(ix + 0.0, iy + 6.4, ix + 4.8, iy + 6.4)
        c.line(ix + 2.3, iy + 2.2, ix + 2.3, iy - 0.5)
        c.line(ix + 0.8, iy - 0.5, ix + 3.8, iy - 0.5)
        # Symmetrical cupped hands + wide wrist cuffs
        for sign in (-1.0, 1.0):
            p_h = c.beginPath()
            p_h.moveTo(ix + sign * 9.0, iy + 2.5)
            p_h.curveTo(ix + sign * 9.2, iy - 2.5, ix + sign * 7.2, iy - 5.5, ix + sign * 4.5, iy - 6.8)
            p_h.lineTo(ix + sign * 1.2, iy - 6.8)
            p_h.lineTo(ix + sign * 1.2, iy - 5.2)
            p_h.curveTo(ix + sign * 4.5, iy - 4.8, ix + sign * 6.5, iy - 2.5, ix + sign * 7.2, iy + 1.8)
            p_h.close()
            c.drawPath(p_h, stroke=1, fill=0)
            # Inner thumb/finger curve
            c.line(ix + sign * 5.2, iy - 4.2, ix + sign * 4.5, iy - 1.2)
            # Wide horizontal wrist cuff
            c.rect(ix + sign * 0.8 if sign > 0 else ix - 5.6, iy - 9.2, 4.8, 2.2, stroke=1, fill=0)
    elif idx == 1:
        # Meter box (left) + person checking reading (right)
        c.rect(ix - 8.5, iy - 3.0, 8.0, 10.5, stroke=1, fill=0)
        c.circle(ix - 4.5, iy + 3.8, 2.2, stroke=1, fill=0)
        c.rect(ix - 6.8, iy - 1.2, 4.6, 2.4, stroke=1, fill=0)
        # Person head, torso, pointing arm
        c.circle(ix + 4.2, iy + 2.8, 2.2, stroke=1, fill=0)
        p_p = c.beginPath()
        p_p.moveTo(ix + 0.5, iy - 7.0)
        p_p.lineTo(ix + 0.5, iy - 2.0)
        p_p.curveTo(ix + 0.5, iy + 0.2, ix + 7.8, iy + 0.2, ix + 7.8, iy - 2.0)
        p_p.lineTo(ix + 7.8, iy - 7.0)
        p_p.close()
        c.drawPath(p_p, stroke=1, fill=0)
        c.line(ix + 0.5, iy - 2.0, ix - 1.8, iy + 0.5)
    elif idx == 2:
        # Detailed electricity meter (left) + MCB switch box + detailed hand with fingers (right)
        c.setLineWidth(0.6)
        c.roundRect(ix - 9.4, iy - 7.0, 8.8, 14.2, 1.3, stroke=1, fill=0)
        c.line(ix - 9.4, iy + 4.8, ix - 0.6, iy + 4.8)
        c.line(ix - 6.8, iy + 6.0, ix - 3.2, iy + 6.0)
        # Large circular meter dial with wide digital readout & 3 buttons
        c.circle(ix - 5.0, iy + 0.6, 3.8, stroke=1, fill=0)
        c.rect(ix - 7.6, iy + 0.8, 5.2, 1.5, stroke=1, fill=0)
        c.circle(ix - 6.6, iy - 1.2, 0.45, stroke=0, fill=1)
        c.circle(ix - 5.0, iy - 1.2, 0.45, stroke=0, fill=1)
        c.circle(ix - 3.4, iy - 1.2, 0.45, stroke=0, fill=1)
        c.rect(ix - 7.2, iy - 5.8, 4.4, 1.5, stroke=1, fill=0)
        # MCB switch box (right)
        c.rect(ix + 1.4, iy - 0.5, 6.6, 6.2, stroke=1, fill=0)
        c.rect(ix + 3.4, iy + 1.1, 2.6, 3.0, stroke=1, fill=0)
        c.rect(ix + 4.0, iy + 2.4, 1.4, 1.1, stroke=0, fill=1)
        # Detailed hand with index finger pressing switch + curled fingers
        p_hand = c.beginPath()
        p_hand.moveTo(ix + 2.2, iy - 8.2)
        p_hand.lineTo(ix + 2.2, iy - 3.8)
        p_hand.lineTo(ix + 3.6, iy - 3.8)
        p_hand.lineTo(ix + 3.6, iy + 0.2)
        p_hand.lineTo(ix + 5.0, iy + 0.2)
        p_hand.lineTo(ix + 5.0, iy - 3.6)
        p_hand.lineTo(ix + 8.0, iy - 3.6)
        p_hand.lineTo(ix + 8.0, iy - 8.2)
        p_hand.close()
        c.drawPath(p_hand, stroke=1, fill=0)
        c.line(ix + 5.4, iy - 3.6, ix + 5.4, iy - 6.2)
        c.line(ix + 6.7, iy - 3.6, ix + 6.7, iy - 6.2)
        c.line(ix + 2.0, iy - 9.3, ix + 8.2, iy - 9.3)
    else:
        # Distribution board + RCD protection diagram
        c.rect(ix - 8.0, iy - 6.0, 7.5, 12.5, stroke=1, fill=0)
        c.circle(ix - 4.25, iy + 2.2, 2.0, stroke=1, fill=0)
        c.rect(ix - 6.3, iy - 4.0, 4.1, 2.2, stroke=1, fill=0)
        # RCD unit + circuit lines + safety badge dot
        c.rect(ix + 1.5, iy - 5.5, 6.0, 9.5, stroke=1, fill=0)
        c.line(ix + 2.8, iy + 1.2, ix + 6.2, iy + 1.2)
        c.line(ix + 2.8, iy - 1.5, ix + 6.2, iy - 1.5)
        c.circle(ix + 7.2, iy + 5.2, 2.2, stroke=1, fill=0)
    c.restoreState()


def _draw_page2(c, consumer: dict, bill, values: dict, fonts: tuple):
    f_reg, f_med, f_bold, guj_reg, guj_bold = fonts
    area_upper = str(consumer.get("area") or "DIU").strip().upper()
    is_daman = (area_upper == "DAMAN")

    # 1. BILL DETAILS (Top Left, receipt scroll + top-right ₹ circle badge matching dddemobill.pdf)
    c.saveState()
    c.setStrokeColorRGB(*NAVY_TEXT)
    c.setFillColorRGB(1, 1, 1)
    c.setLineWidth(0.9)
    c.setLineCap(1)
    c.setLineJoin(1)
    # Left hanging tab
    c.rect(36.0, _y(40.5), 3.2, 7.2, stroke=1, fill=1)
    # Main receipt body
    c.rect(39.2, _y(47.2), 9.0, 13.9, stroke=1, fill=1)
    # 4 tiny horizontal lines inside receipt
    c.setLineWidth(0.7)
    for ly in (36.2, 38.6, 41.0, 43.4):
        c.line(41.0, _y(ly), 46.2, _y(ly))
    # Dark-filled circle with white ₹ at top-right corner
    c.setFillColorRGB(*NAVY_TEXT)
    c.circle(48.5, _y(34.8), 3.6, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont(f_bold, 5.0)
    c.drawCentredString(48.5, _y(36.5), "₹")
    c.restoreState()

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 10.0)
    c.drawString(56.0, _y(44.0), "BILL DETAILS")
    c.setFont(f_bold, 7.5)
    c.drawRightString(278.0, _y(58.0), "₹")

    reg_surcharge = getattr(bill, "regulatory_surcharge", 0.0)
    rows = [
        ("Fixed Charges (FC)", f"{bill.fixed_charges:,.2f}", False),
        ("Energy Charges (EC)", f"{bill.energy_charges:,.2f}", False),
        ("Regulatory Surcharge (@ 8.77% of FC + EC)", f"{reg_surcharge:,.2f}", False),
        ("FPPCA Charges ( @ 12.98% of FC+EC )", f"{bill.fppca_charges:,.2f}", False),
        ("Total Charges", f"{bill.total_charges:,.2f}", True),
        ("Arrear", f"{bill.arrear:,.2f}", False),
        ("Other Debit or Credit", f"{bill.other_debit_credit:,.2f}", False),
        ("Delay Payment Surcharge", f"{bill.delay_surcharge:,.2f}", False),
        ("Total Amount Due", f"{bill.total_amount_due:,.2f}", True),
    ]
    ry = 72.0
    for label, val, is_bold in rows:
        c.setFillColorRGB(*DARK_CHARCOAL)
        c.setFont(f_bold if is_bold else f_reg, 7.5)
        c.drawString(36.0, _y(ry), label)
        c.drawRightString(278.0, _y(ry), val)
        c.setStrokeColorRGB(0.75, 0.78, 0.75)
        c.setLineWidth(0.85 if is_bold else 0.4)
        c.line(36.0, _y(ry + 5.0), 278.0, _y(ry + 5.0))
        ry += 20.5

    # 2. IMPORTANT BILLING MESSAGE (more space below Total Amount Due and below box)
    c.setFillColorRGB(*SAGE_BG)
    c.rect(36.0, _y(338.0), 242.0, 56.0, stroke=0, fill=1)
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 7.5)
    c.drawString(44.0, _y(296.0), "IMPORTANT BILLING MESSAGE")
    c.setFont(f_reg, 6.8)
    c.drawString(44.0, _y(310.0), "(1) Bill amount is rounded down for convenience; adjusted amount")
    c.drawString(44.0, _y(320.0), "will be carried forward in next bill.")

    # 3. TARIFF STRUCTURE (normal white background, top/header/bottom lines matching dddemobill.pdf)
    c.setFont(f_bold, 9.0)
    c.drawString(36.0, _y(362.0), "TARIFF STRUCTURE")
    c.setFont(f_bold, 6.2)
    c.drawString(36.0, _y(372.5), "Tariff w.e.f 01.04.2026 as per Hon'ble JERC Order dated 25.09.2025")

    c.setStrokeColorRGB(0.45, 0.48, 0.45)
    c.setLineWidth(0.55)
    c.line(36.0, _y(378.0), 278.0, _y(378.0))

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 5.6)
    c.drawString(38.0, _y(387.0), "TARIFF")
    c.drawString(82.0, _y(387.0), "UNITS/MONTH")
    c.drawString(142.0, _y(387.0), "RATE/UNITS(RS.)")
    c.drawString(206.0, _y(387.0), "FIXED CHARGES")
    c.line(36.0, _y(391.5), 278.0, _y(391.5))

    slabs_disp = [
        ("0-100 units", "1.85 INR/kWh", "10.00 INR/kW/Month"),
        ("101-200 units", "2.50 INR/kWh", "10.00 INR/kW/Month"),
        ("201-300 units", "3.15 INR/kWh", "10.00 INR/kW/Month"),
        ("301-400 units", "3.25 INR/kWh", "10.00 INR/kW/Month"),
        ("401 and above Units", "3.80 INR/kWh", "10.00 INR/kW/Month"),
    ]
    c.setFont(f_bold, 5.8)
    c.drawString(38.0, _y(422.0), "LTDS2")
    sy = 402.0
    for u_rng, rt, fc_rt in slabs_disp:
        c.setFont(f_reg, 5.5)
        c.drawString(82.0, _y(sy), u_rng)
        c.drawString(142.0, _y(sy), rt)
        c.drawString(206.0, _y(sy), fc_rt)
        sy += 10.0

    c.setStrokeColorRGB(0.45, 0.48, 0.45)
    c.setLineWidth(0.55)
    c.line(36.0, _y(sy - 5.0), 278.0, _y(sy - 5.0))

    c.setFont(f_bold, 5.8)
    c.drawString(36.0, _y(458.0), "Billing Demand")
    c.setFont(f_reg, 5.4)
    c.drawString(36.0, _y(466.5), "a. Maximum demand recorded during the month or")
    c.drawString(36.0, _y(474.0), "b. 85% of contracted demand, whichever is higher")

    c.setStrokeColorRGB(0.45, 0.48, 0.45)
    c.setLineWidth(0.55)
    c.line(36.0, _y(480.0), 278.0, _y(480.0))

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 5.8)
    c.drawString(36.0, _y(489.0), "TEMPORARY SUPPLY")
    c.setFont(f_reg, 5.4)
    c.drawString(36.0, _y(496.5), "Temporary Connections shall be billed at 150% of tariff rates of Fixed Charge")
    c.drawString(36.0, _y(504.0), "and Energy Charge under respective tariff category.")

    # TOD Tariff (Optional) matching detailed reference screenshot
    c.setStrokeColorRGB(0.45, 0.48, 0.45)
    c.setLineWidth(0.55)
    c.line(36.0, _y(512.0), 278.0, _y(512.0))

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 5.8)
    c.drawString(36.0, _y(521.0), "TOD Tariff (Optional)")

    # Header row (no shaded fill, matching reference)
    c.setFont(f_reg, 5.4)
    c.drawString(36.0, _y(532.0), "Time of Use")
    c.drawString(146.0, _y(532.0), "Energy Charges (EC)")
    c.drawString(228.0, _y(532.0), "Demand Charges")

    # Row 1: Solar Hours
    c.drawString(36.0, _y(543.0), "Solar Hours (08:00 AM to 16:00 PM)")
    c.drawString(146.0, _y(543.0), "80% of normal rate of EC")
    c.drawString(228.0, _y(543.0), "Normal Rate")

    # Row 2: Normal Hours (two-line wrapping matching reference)
    c.drawString(36.0, _y(553.5), "Normal Hours (16:00 PM to 18:00 PM)")
    c.drawString(36.0, _y(561.0), "and (02:00 AM to 08:00 AM)")
    c.drawString(146.0, _y(557.0), "Normal rate of EC")
    c.drawString(228.0, _y(557.0), "Normal Rate")

    # Row 3: Peak Hours
    c.drawString(36.0, _y(572.5), "Peak Hours (18:00 PM to 02:00 AM)")
    c.drawString(146.0, _y(572.5), "120% of normal rate of EC")
    c.drawString(228.0, _y(572.5), "Normal Rate")

    c.setStrokeColorRGB(0.45, 0.48, 0.45)
    c.setLineWidth(0.55)
    c.line(36.0, _y(578.5), 278.0, _y(578.5))

    # 4. Right Column: Update Details QR Box (bordered 2-column box + vertical icon list)
    _draw_qr(c, 304.5, _y(91.5), 59.0, "https://connect.torrentpower.com")
    c.saveState()
    c.setStrokeColorRGB(0.75, 0.77, 0.75)
    c.setLineWidth(0.55)
    c.rect(304.0, _y(92.0), 256.0, 60.0, stroke=1, fill=0)
    c.line(364.0, _y(32.0), 364.0, _y(92.0))
    c.restoreState()
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 6.2)
    c.drawString(369.0, _y(43.0), "HELP US SERVE YOU BETTER")
    c.setFont(f_bold, 8.0)
    c.drawString(369.0, _y(53.5), "SCAN TO UPDATE YOUR DETAILS")

    # Stacked vertical items with crisp icons: Mobile Number, E-mail Id, PAN Card
    c.saveState()
    # 1) Mobile Number icon
    c.setStrokeColorRGB(*DARK_CHARCOAL)
    c.setLineWidth(0.65)
    c.roundRect(370.0, _y(66.5), 4.5, 7.0, 0.7, stroke=1, fill=0)
    c.line(371.6, _y(65.5), 372.9, _y(65.5))
    c.setFont(f_reg, 6.6)
    c.drawString(378.5, _y(65.0), "Mobile Number")

    # 2) E-mail Id filled envelope icon
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.rect(369.2, _y(76.0), 6.2, 4.2, stroke=0, fill=1)
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(0.55)
    c.line(369.5, _y(72.0), 372.3, _y(74.2))
    c.line(375.1, _y(72.0), 372.3, _y(74.2))
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 6.6)
    c.drawString(378.5, _y(75.5), "E-mail Id")

    # 3) PAN Card ID icon
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.roundRect(369.2, _y(86.5), 6.2, 4.4, 0.6, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.rect(370.0, _y(85.5), 1.8, 2.2, stroke=0, fill=1)
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(0.5)
    c.line(372.5, _y(83.6), 374.6, _y(83.6))
    c.line(372.5, _y(85.0), 374.6, _y(85.0))
    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_reg, 6.6)
    c.drawString(378.5, _y(86.0), "PAN Card")
    c.restoreState()

    c.setFont(f_bold, 8.0)
    c.drawString(304.0, _y(116.0), "CONTACT FOR ANY COMPLAINT / QUERY")
    c.setFont(f_reg, 6.8)
    if is_daman:
        c.drawString(304.0, _y(129.5), "Vidyut Bhavan,")
        c.drawString(304.0, _y(139.5), "Somnath Kachigam Road,")
        c.drawString(304.0, _y(149.5), "Dabhel, Daman - 396210.")
    else:
        c.drawString(304.0, _y(129.5), "Near The Daman & Diu State Co-Op Bank Ltd,")
        c.drawString(304.0, _y(139.5), "Gangeshwar Mahadev road,")
        c.drawString(304.0, _y(149.5), "Fudam, Diu-362520.")

    # NOTICE ! box (compact height fitted to text content)
    notice_txt = (
        "As per Section 56 (1) of the Electricity Act-2003, you are hereby notified that in case, "
        "the dues are not paid within next 15 days of due date, then your connection of power supply "
        "shall be disconnected. Reconnection will only be done on payment of all dues along with "
        "re-connection charges and expenses incurred by DNHDD PDCL in disconnecting & reconnecting."
    )
    notice_lines = _wrap_text(c, notice_txt, f_reg, 5.9, 244.0)
    notice_top = 192.0
    notice_h = 22.0 + len(notice_lines) * 8.0
    notice_bot = notice_top + notice_h

    c.setStrokeColorRGB(0.35, 0.35, 0.35)
    c.setLineWidth(0.75)
    c.rect(304.0, _y(notice_bot), 256.0, notice_h, stroke=1, fill=0)
    c.setFont(f_bold, 7.2)
    c.drawString(310.0, _y(notice_top + 11.5), "NOTICE !")
    c.setFont(f_reg, 5.9)
    ny = notice_top + 21.5
    for nl in notice_lines:
        c.drawString(310.0, _y(ny), nl)
        ny += 8.0

    # VAN ID Table
    van_hdr_y = notice_bot + 16.0
    c.setFont(f_bold, 7.0)
    c.drawString(304.0, _y(van_hdr_y), "VAN ID For Making Payment Through RTGS/NEFT")
    van_rows = [
        ("Beneficiary Account Number", f"DD44TR{values.get('customer_id') or ''}"),
        ("Beneficiary Name", "DNH AND DD POWER DISTRIBUTION CORP LTD"),
        ("Bank / Branch Name", "STATE BANK OF INDIA/ CMP BRANCH"),
        ("IFSC Code", "SBIN0004266"),
    ]
    vy = van_hdr_y + 6.0
    for vk, vv in van_rows:
        c.setStrokeColorRGB(0.5, 0.5, 0.5)
        c.rect(304.0, _y(vy + 13.0), 108.0, 13.0, stroke=1, fill=0)
        c.rect(412.0, _y(vy + 13.0), 148.0, 13.0, stroke=1, fill=0)
        c.setFont(f_reg, 6.0)
        c.drawString(307.0, _y(vy + 9.5), vk)
        c.setFont(f_bold if vk == "IFSC Code" else f_reg, 6.0)
        c.drawString(415.0, _y(vy + 9.5), vv)
        vy += 13.0

    # Complete bold banking note (matching reference)
    bank_note = (
        "Please Note: DNHDDPDCL has transferred its banking operations to above SBI Accounts. "
        "We requested SBI Account No. Our Bank account with HDFC Bank is not in use hence, "
        "requested you to make payments in SBI account."
    )
    by = vy + 11.0
    c.setFont(f_bold, 5.8)
    for bl in _wrap_text(c, bank_note, f_bold, 5.8, 256.0):
        c.drawString(304.0, _y(by), bl)
        by += 8.2

    by += 4.0
    c.setFont(f_reg, 5.8)
    c.drawString(304.0, _y(by), "• THIS BILL IS NOT A PROOF OF PROPERTY OWNERSHIP.")
    c.drawString(304.0, _y(by + 9.0), "• DNH DD POWER DISTRIBUTION CORPORATION LIMITED")
    c.drawString(304.0, _y(by + 18.0), "  REGD. OFF.: 1st and 2nd floor, Vidyut Bhavan Next to Secretariat Building")
    c.drawString(304.0, _y(by + 27.0), "  66 kV Road, Amli, Silvassa - 396230 , DNH.")
    c.drawString(304.0, _y(by + 36.0), "• CIN: U40101DN2022PLC005707")
    c.drawString(304.0, _y(by + 49.0), "In case your query is not resolved by Licensee, you may further approach at")

    # CGRF (REGULAR heading, NOT bold)
    cgrf_y = by + 65.0
    c.setFont(f_reg, 7.5)
    c.drawString(304.0, _y(cgrf_y), "CONSUMER GRIEVANCE REDRESSAL FORUM (CGRF)")
    c.setFont(f_reg, 6.3)
    c.drawString(304.0, _y(cgrf_y + 12.0), "The Chairman,")
    c.drawString(304.0, _y(cgrf_y + 21.5), "Consumer Grievance Redressal Forum (CGRF)")
    c.drawString(304.0, _y(cgrf_y + 31.0), "Near The Daman & Diu State Co-Op Bank Ltd,")
    c.drawString(304.0, _y(cgrf_y + 40.5), "Gangeshwar Mahadev road, Fudam, Diu-362520, Mob. 6357557777")
    c.drawString(304.0, _y(cgrf_y + 50.0), "E mail : consumerforumdnhdd@torrentpower.com")

    # ELECTRICITY OMBUDSMAN (REGULAR heading, NOT bold, exact 4-line address)
    omb_y = cgrf_y + 68.0
    c.setFont(f_reg, 7.5)
    c.drawString(304.0, _y(omb_y), "ELECTRICITY OMBUDSMAN")
    c.setFont(f_reg, 6.3)
    c.drawString(304.0, _y(omb_y + 12.0), "Electricity Ombudsman,")
    c.drawString(304.0, _y(omb_y + 21.5), "3rd Floor, Plot No 55-56, Service Road,")
    c.drawString(304.0, _y(omb_y + 31.0), "Phase-IV, Udyog Vihar, Sector-18,")
    c.drawString(304.0, _y(omb_y + 40.5), "Gurugram, Haryana - 122015.")

    # 5. Gujarati Rooftop Solar Banner (Two-tone Deep Navy + Light Left Panel matching dddemobill.pdf)
    c.saveState()
    # Full Deep Navy right background (#1B243C)
    c.setFillColorRGB(0.106, 0.141, 0.235)
    c.rect(36.0, _y(748.0), 524.0, 122.0, stroke=0, fill=1)

    # Light cream/sage left panel (#EAECE8) with curved right edge + subtle olive-grey accent line
    c.setFillColorRGB(0.918, 0.925, 0.910)
    p_left = c.beginPath()
    p_left.moveTo(36.0, _y(626.0))
    p_left.lineTo(169.0, _y(626.0))
    p_left.curveTo(175.0, _y(665.0), 171.0, _y(710.0), 158.0, _y(748.0))
    p_left.lineTo(36.0, _y(748.0))
    p_left.close()
    c.drawPath(p_left, stroke=0, fill=1)

    c.setStrokeColorRGB(0.427, 0.502, 0.439)  # #6D8070 subtle curved separator
    c.setLineWidth(1.1)
    p_sep = c.beginPath()
    p_sep.moveTo(169.0, _y(626.0))
    p_sep.curveTo(175.0, _y(665.0), 171.0, _y(710.0), 158.0, _y(748.0))
    c.drawPath(p_sep, stroke=1, fill=0)

    # Pedestals & two tilted solar panels (leftmost + front-right)
    c.setFillColorRGB(0.76, 0.43, 0.24)  # terracotta pedestals
    c.rect(52.5, _y(667.0), 3.6, 15.0, stroke=0, fill=1)
    c.ellipse(50.5, _y(668.2), 58.1, _y(665.8), stroke=0, fill=1)
    c.rect(73.5, _y(671.5), 3.6, 13.5, stroke=0, fill=1)
    c.ellipse(71.5, _y(672.7), 79.1, _y(670.3), stroke=0, fill=1)

    for pts, cols, rows in [
        ((43.5, 652.0, 65.5, 653.5, 62.5, 636.5, 40.5, 635.0), 4, 3),
        ((63.5, 658.0, 88.5, 659.5, 85.5, 642.0, 60.5, 640.5), 4, 3),
    ]:
        bl_x, bl_y, br_x, br_y, tr_x, tr_y, tl_x, tl_y = pts
        c.setFillColorRGB(0.18, 0.26, 0.42)
        _draw_polygon(c, [bl_x, _y(bl_y), br_x, _y(br_y), tr_x, _y(tr_y), tl_x, _y(tl_y)], stroke=0, fill=1)
        c.setFillColorRGB(0.25, 0.40, 0.63)
        _draw_polygon(
            c,
            [bl_x + 1.1, _y(bl_y - 1.0), br_x - 1.1, _y(br_y - 1.0), tr_x - 1.1, _y(tr_y + 1.0), tl_x + 1.1, _y(tl_y + 1.0)],
            stroke=0,
            fill=1,
        )
        c.setStrokeColorRGB(0.84, 0.90, 0.96)
        c.setLineWidth(0.45)
        for ci in range(1, cols):
            t = ci / float(cols)
            c.line(bl_x + t * (br_x - bl_x), _y(bl_y + t * (br_y - bl_y)), tl_x + t * (tr_x - tl_x), _y(tl_y + t * (tr_y - tl_y)))
        for ri in range(1, rows):
            s = ri / float(rows)
            c.line(bl_x + s * (tl_x - bl_x), _y(bl_y + s * (tl_y - bl_y)), br_x + s * (tr_x - br_x), _y(br_y + s * (tr_y - br_y)))

    # Technician figure (safety helmet, orange shirt, dark blue pants, brown shoes) holding a tilted solar panel
    # Legs (filled dark blue polygons)
    c.setFillColorRGB(0.18, 0.27, 0.45)
    _draw_polygon(c, [102.5, _y(660.0), 106.0, _y(660.0), 102.5, _y(678.5), 99.8, _y(678.5)], stroke=0, fill=1)
    _draw_polygon(c, [106.2, _y(660.0), 109.5, _y(660.0), 110.2, _y(680.5), 107.2, _y(680.5)], stroke=0, fill=1)
    # Brown shoes
    c.setFillColorRGB(0.42, 0.24, 0.14)
    c.ellipse(98.5, _y(680.2), 103.0, _y(677.8), stroke=0, fill=1)
    c.ellipse(106.8, _y(682.2), 111.5, _y(679.8), stroke=0, fill=1)
    # Orange shirt torso & arm reaching to panel
    c.setFillColorRGB(0.88, 0.53, 0.20)
    _draw_polygon(c, [102.2, _y(660.5), 109.8, _y(660.5), 110.5, _y(647.5), 102.5, _y(647.5)], stroke=0, fill=1)
    _draw_polygon(c, [108.5, _y(651.5), 114.5, _y(655.0), 113.5, _y(657.2), 107.5, _y(653.8)], stroke=0, fill=1)
    # Face & hair
    c.setFillColorRGB(0.90, 0.70, 0.55)
    c.circle(106.8, _y(643.8), 3.0, stroke=0, fill=1)
    # Orange safety helmet
    c.setFillColorRGB(0.84, 0.40, 0.14)
    c.wedge(103.3, _y(644.8), 110.3, _y(638.5), 0, 180, stroke=0, fill=1)
    c.line(103.0, _y(641.8), 111.0, _y(641.8))

    # Held tilted blue solar panel on technician's right
    h_pts = (111.0, 661.0, 128.0, 666.5, 133.5, 643.5, 116.5, 638.0)
    bl_x, bl_y, br_x, br_y, tr_x, tr_y, tl_x, tl_y = h_pts
    c.setFillColorRGB(0.18, 0.26, 0.42)
    _draw_polygon(c, [bl_x, _y(bl_y), br_x, _y(br_y), tr_x, _y(tr_y), tl_x, _y(tl_y)], stroke=0, fill=1)
    c.setFillColorRGB(0.25, 0.40, 0.63)
    _draw_polygon(
        c,
        [bl_x + 1.2, _y(bl_y - 1.0), br_x - 1.0, _y(br_y - 1.2), tr_x - 1.2, _y(tr_y + 1.0), tl_x + 1.0, _y(tl_y + 1.2)],
        stroke=0,
        fill=1,
    )
    c.setStrokeColorRGB(0.84, 0.90, 0.96)
    c.setLineWidth(0.45)
    for ci in range(1, 3):
        t = ci / 3.0
        c.line(bl_x + t * (br_x - bl_x), _y(bl_y + t * (br_y - bl_y)), tl_x + t * (tr_x - tl_x), _y(tl_y + t * (tr_y - tl_y)))
    for ri in range(1, 4):
        s = ri / 4.0
        c.line(bl_x + s * (tl_x - bl_x), _y(bl_y + s * (tl_y - bl_y)), br_x + s * (tr_x - br_x), _y(br_y + s * (tr_y - br_y)))

    # Inner thin frame line inside left panel (open-bottom corner brackets matching reference)
    c.setStrokeColorRGB(0.56, 0.59, 0.62)
    c.setLineWidth(0.65)
    p_frm = c.beginPath()
    p_frm.moveTo(140.0, _y(631.0))
    p_frm.lineTo(41.0, _y(631.0))
    p_frm.lineTo(41.0, _y(743.0))
    p_frm.lineTo(47.0, _y(743.0))
    c.drawPath(p_frm, stroke=1, fill=0)

    p_frm_r = c.beginPath()
    p_frm_r.moveTo(167.2, _y(660.5))
    p_frm_r.curveTo(166.5, _y(690.0), 160.8, _y(718.0), 153.0, _y(743.0))
    p_frm_r.lineTo(147.0, _y(743.0))
    c.drawPath(p_frm_r, stroke=1, fill=0)

    # Double-outlined safety shield with crest top & checkmark, clipped flush to left panel's curved edge
    c.saveState()
    c.clipPath(p_left, stroke=0, fill=0)
    c.setStrokeColorRGB(0.57, 0.61, 0.67)
    c.setLineCap(1)
    c.setLineJoin(1)

    c.setLineWidth(1.45)
    p_shd = c.beginPath()
    p_shd.moveTo(144.0, _y(630.0))
    p_shd.curveTo(149.0, _y(632.8), 154.0, _y(632.5), 158.5, _y(630.0))
    p_shd.curveTo(163.0, _y(632.5), 168.0, _y(632.8), 173.0, _y(630.0))
    p_shd.lineTo(173.0, _y(647.5))
    p_shd.curveTo(173.0, _y(656.5), 158.5, _y(662.0), 158.5, _y(662.0))
    p_shd.curveTo(158.5, _y(662.0), 144.0, _y(656.5), 144.0, _y(647.5))
    p_shd.close()
    c.drawPath(p_shd, stroke=1, fill=0)

    c.setLineWidth(1.0)
    p_shd2 = c.beginPath()
    p_shd2.moveTo(147.0, _y(633.2))
    p_shd2.curveTo(151.0, _y(635.2), 155.0, _y(635.0), 158.5, _y(633.0))
    p_shd2.curveTo(162.0, _y(635.0), 166.0, _y(635.2), 170.0, _y(633.2))
    p_shd2.lineTo(170.0, _y(646.8))
    p_shd2.curveTo(170.0, _y(654.0), 158.5, _y(658.5), 158.5, _y(658.5))
    p_shd2.curveTo(158.5, _y(658.5), 147.0, _y(654.0), 147.0, _y(646.8))
    p_shd2.close()
    c.drawPath(p_shd2, stroke=1, fill=0)

    c.setLineWidth(1.5)
    c.line(153.0, _y(646.0), 156.2, _y(649.5))
    c.line(156.2, _y(649.5), 163.5, _y(642.0))
    c.restoreState()

    # Re-stroke curved green separator on top of clipped shield edge for razor-sharp seam
    c.setStrokeColorRGB(0.427, 0.502, 0.439)
    c.setLineWidth(1.1)
    c.drawPath(p_sep, stroke=1, fill=0)

    # Left Gujarati heading (positioned lower so 2 subtitle lines sit cleanly near bottom with no excess gap)
    p_title_main = Paragraph(
        "રૂફટોપ સોલાર",
        ParagraphStyle("SolarMain", fontName=guj_bold, fontSize=12.4, leading=14.5, textColor=HexColor("#1B243C")),
    )
    _draw_shaped_gujarati_block(c, 45.0, 697.5, 120.0, "રૂફટોપ સોલાર", 12.4, True, p_title_main)

    p_title_sub = Paragraph(
        "સિસ્ટમની સુરક્ષા અને<br/>જાળવણીના મહત્વપૂર્ણ સૂચનો",
        ParagraphStyle("SolarSub", fontName=guj_reg, fontSize=7.8, leading=10.5, textColor=HexColor("#1B243C")),
    )
    _draw_shaped_gujarati_block(
        c, 45.0, 718.0, 122.0,
        "સિસ્ટમની સુરક્ષા અને\nજાળવણીના મહત્વપૂર્ણ સૂચનો",
        7.8, False, p_title_sub,
    )

    # 4 off-white rounded cards on the Deep Navy background with overlapping indigo icon badges
    card_w = 154.0
    card_h = 48.0
    cards = [
        (
            198.0, 635.0,
            "રૂફટોપ સોલાર સિસ્ટમ (જનરેશન મીટર\nસાથે) ની જાળવણી, સુરક્ષા અને લોડ-મેઈન\nજોડાણની જવાબદારી સોલાર પ્લાન્ટ\nધારકની હોય છે.",
            "રૂફટોપ સોલાર સિસ્ટમ (જનરેશન મીટર સાથે) ની જાળવણી, સુરક્ષા અને લોડ-મેઈન જોડાણની જવાબદારી સોલાર પ્લાન્ટ ધારકની હોય છે.",
        ),
        (
            384.0, 635.0,
            "સોલાર પ્લાન્ટ ધારકે નિયમિતપણે સોલાર\nજનરેશન તેમજ ઈમ્પોર્ટ/એક્સપોર્ટ મીટરના\nરીડિંગ ચકાસવા હિતાવહ છે.",
            "સોલાર પ્લાન્ટ ધારકે નિયમિતપણે સોલાર જનરેશન તેમજ ઈમ્પોર્ટ/એક્સપોર્ટ મીટરના રીડિંગ ચકાસવા હિતાવહ છે.",
        ),
        (
            198.0, 691.0,
            "ઇલેક્ટ્રિક મીટરબોક્સ પર લાગેલ MCB\nસ્વિચ જાતે 'ચાલુ/બંધ' કરવી નહીં.",
            f'ઇલેક્ટ્રિક મીટરબોક્સ પર લાગેલ <font name="{f_reg}">MCB</font> સ્વિચ જાતે \'ચાલુ/બંધ\' કરવી નહીં.',
        ),
        (
            384.0, 691.0,
            "વીજ સલામતી અધિનિયમ (CEA) 2023\nઅનુસાર, આપના વીજ સંસ્થાપનમાં RCD\nલગાવવી ફરજિયાત છે.",
            f'વીજ સલામતી અધિનિયમ (<font name="{f_reg}">CEA</font>) 2023 અનુસાર, આપના વીજ સંસ્થાપનમાં <font name="{f_reg}">RCD</font> લગાવવી ફરજિયાત છે.',
        ),
    ]
    for idx, (cx0, cy_top, plain_txt, markup_txt) in enumerate(cards):
        c.setFillColorRGB(0.925, 0.933, 0.922)
        c.roundRect(cx0, _y(cy_top + card_h), card_w, card_h, 7.5, stroke=0, fill=1)
        _draw_solar_banner_illustrations(c, cx0, cy_top, card_h, idx)
        p_card = Paragraph(
            markup_txt,
            ParagraphStyle("SolarCard", fontName=guj_reg, fontSize=7.4, leading=9.6, textColor=HexColor("#1B243C")),
        )
        _draw_shaped_gujarati_block(
            c, cx0 + 21.5, cy_top, 127.0,
            plain_txt, 7.4, False, p_card, center_in_h=card_h,
        )

    # Subtle outer border around banner
    c.setStrokeColorRGB(0.72, 0.74, 0.72)
    c.setLineWidth(0.55)
    c.rect(36.0, _y(748.0), 524.0, 122.0, stroke=1, fill=0)
    c.restoreState()

    # 6. Payment Coupon (Bottom)
    c.setDash(3, 3)
    c.setStrokeColorRGB(0.45, 0.45, 0.45)
    c.line(36.0, _y(760.0), 560.0, _y(760.0))
    c.setDash()

    c.setFillColorRGB(*DARK_CHARCOAL)
    c.setFont(f_bold, 6.8)
    c.drawCentredString(PAGE_W / 2.0, _y(771.0), "PLEASE ATTACH THIS COUPON WITH CHEQUE/DD FOR PAYMENT")

    bc_val = str(values.get("customer_id") or "743206455")
    bc = Code128(bc_val, barHeight=20.0, barWidth=1.15)
    bc.drawOn(c, (PAGE_W - bc.width) / 2.0, _y(798.0))

    floored_due = float(math.floor(bill.total_amount_due))
    raw_grp = str(values.get("coupon_group_no") or "").strip()
    if not raw_grp or raw_grp == "DI070010":
        grp_no = "DM030016" if is_daman else "DI030016"
    else:
        grp_no = raw_grp

    c.setFont(f_bold, 7.2)
    c.drawString(42.0, _y(812.0), f"GROUP NO.: {grp_no}")
    c.drawString(175.0, _y(812.0), f"CUSTOMER ID: {bc_val}")
    c.drawString(315.0, _y(812.0), f"DUE DATE: {values.get('due_by_date') or ''}")
    c.drawRightString(554.0, _y(812.0), f"BILL AMOUNT: {floored_due:,.2f}")

    c.setFont(f_reg, 6.2)
    c.drawCentredString(PAGE_W / 2.0, _y(824.0), "CHEQUE/DD should be in favour of DNHDD POWER DISTRIBUTION CORPORATION LIMITED")


def generate_dnhdd_bill_pdf(consumer: dict, bill, values: dict, output_path: str) -> str:
    """Generate the 2-page DNHDD Torrent Power bill PDF matching dddemobill.pdf."""
    fonts = _resolve_fonts()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)

    _draw_page1(c, consumer, bill, values, fonts)
    c.showPage()
    _draw_page2(c, consumer, bill, values, fonts)
    c.showPage()
    c.save()

    buf.seek(0)
    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    with open(output_path, "wb") as f_out:
        f_out.write(buf.getvalue())
    return output_path
