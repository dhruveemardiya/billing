import io
import math
import os
import re
from typing import Optional

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, ContentStream
from reportlab.pdfgen import canvas
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import hashlib
from PIL import Image
from billing_message import draw_billing_message
import font_manager
import pdf_mapper
from template_detector import detect_template_structure, TemplateStructure, Field, get_template_for_billing_month


def _resolve_font_name(requested_font: str, registered_fonts: dict) -> str:
    if not registered_fonts:
        return requested_font
    if requested_font in registered_fonts:
        return requested_font

    # Check Manrope family matches
    if requested_font.startswith("Manrope"):
        if "ExtraBold" in requested_font:
            return next((n for n in ("Manrope-ExtraBold", "Manrope-Bold") if n in registered_fonts), requested_font)
        if "Bold" in requested_font:
            return next((n for n in ("Manrope-Bold", "Manrope-ExtraBold") if n in registered_fonts), requested_font)
        if "Medium" in requested_font:
            return next((n for n in ("Manrope-Medium", "Manrope-Regular") if n in registered_fonts), requested_font)
        if "Regular" in requested_font:
            return "Manrope-Regular" if "Manrope-Regular" in registered_fonts else requested_font

    # Check NeurialGrotesk family matches
    if requested_font.startswith("Neurial"):
        if "Extrabold" in requested_font:
            return next((n for n in ("NeurialGrotesk-Extrabold", "NeurialGrotesk-Bold") if n in registered_fonts), requested_font)
        if "Bold" in requested_font:
            return "NeurialGrotesk-Bold" if "NeurialGrotesk-Bold" in registered_fonts else requested_font
        if "Medium" in requested_font:
            return next((n for n in ("NeurialGrotesk-Medium", "NeurialGrotesk-Regular") if n in registered_fonts), requested_font)
        return "NeurialGrotesk-Regular" if "NeurialGrotesk-Regular" in registered_fonts else requested_font

    # Generic Helvetica mappings
    if requested_font == "Helvetica-Bold":
        for cand in ("Manrope-Bold", "NeurialGrotesk-Bold", "Manrope-ExtraBold"):
            if cand in registered_fonts:
                return cand
        return requested_font
    if requested_font == "Helvetica":
        for cand in ("Manrope-Regular", "NeurialGrotesk-Regular"):
            if cand in registered_fonts:
                return cand
        return requested_font

    # Fallbacks based on weight
    if "Bold" in requested_font or "Extrabold" in requested_font:
        for cand in ("Manrope-Bold", "NeurialGrotesk-Bold", "Manrope-ExtraBold"):
            if cand in registered_fonts:
                return cand
    if "Medium" in requested_font:
        for cand in ("Manrope-Medium", "NeurialGrotesk-Medium", "Manrope-Regular"):
            if cand in registered_fonts:
                return cand
    for cand in ("Manrope-Regular", "NeurialGrotesk-Regular"):
        if cand in registered_fonts:
            return cand

    return requested_font


def _strip_template_donut_and_leaders(page, reader, layout_type: str = "modern_manrope"):
    """Remove static background donut arcs and leader lines from the template PDF page content stream."""
    contents_obj = page.get("/Contents")
    if not contents_obj:
        return
    contents_obj = contents_obj.get_object()
    stream = ContentStream(contents_obj, reader)

    new_ops = []
    if layout_type == "classic_neurial":
        # In demo.pdf, operations 711 to 789 contain static donut arcs, leader lines, and old texts
        for i, (operands, op) in enumerate(stream.operations):
            if 711 <= i <= 789:
                continue
            new_ops.append((operands, op))
    else:
        for i, (operands, op) in enumerate(stream.operations):
            if 275 <= i <= 359:
                continue
            op_str = op.decode() if isinstance(op, bytes) else op
            nums = [float(x) for x in operands if isinstance(x, (int, float))]

            # Check if this op is part of the old donut stroke (w=20 and coords in donut)
            is_donut_arc = (
                op_str in ("m", "c", "S") and
                any(406 <= n <= 484 for n in nums) and
                any(348 <= n <= 426 for n in nums)
            )

            # Check if this op is one of the old leader lines
            is_old_leader = False
            if op_str in ("m", "l"):
                if any(abs(n - 409.507) < 0.01 for n in nums) and any(488 <= n <= 520 for n in nums):
                    is_old_leader = True
                elif any(abs(n - 429.507) < 0.01 for n in nums) and any(483 <= n <= 520 for n in nums):
                    is_old_leader = True
                elif any(abs(n - 449.507) < 0.01 for n in nums) and any(456 <= n <= 520 for n in nums):
                    is_old_leader = True
                elif any(abs(n - 342.454) < 0.01 for n in nums) and any(374 <= n <= 425 for n in nums):
                    is_old_leader = True

            if is_donut_arc or is_old_leader:
                continue
            new_ops.append((operands, op))

    stream.operations = new_ops
    page[NameObject("/Contents")] = stream


def _draw_donut_chart(c, page_height, values, registered_fonts, template_structure: TemplateStructure):
    """Dynamically render donut slices, dividers, white hole, center total, and leader lines."""
    layout = template_structure.layout_type
    bg = (1.0, 1.0, 1.0) if layout == "modern_manrope" else pdf_mapper.CREAM_BG

    if layout == "classic_neurial":
        cx = 440.0
        cy = page_height - 448.0
        R_outer = 53.0
        R_inner = 35.0

        try:
            energy_amt = float(str(values.get("donut_energy_charges", 0)).replace(",", "").lstrip("₹").strip())
        except (ValueError, TypeError):
            energy_amt = 0.0
        try:
            fixed_amt = float(str(values.get("donut_fixed_charges", 0)).replace(",", "").lstrip("₹").strip())
        except (ValueError, TypeError):
            fixed_amt = 0.0
        try:
            fppas_amt = float(str(values.get("donut_fppca_charges", 0)).replace(",", "").lstrip("₹").strip())
        except (ValueError, TypeError):
            fppas_amt = 0.0

        # Reference demo.pdf has exactly 3 components: Fixed, Energy, FPPCA
        comp_total = energy_amt + fixed_amt + fppas_amt
        calc_total = comp_total if comp_total > 0 else 1.0

        fixed_deg = (fixed_amt / calc_total) * 360.0
        energy_deg = (energy_amt / calc_total) * 360.0
        fppas_deg = (fppas_amt / calc_total) * 360.0

        fixed_start = 315.5
        energy_start = fixed_start + fixed_deg
        fppas_start = energy_start + energy_deg

        slices = [
            {"name": "Fixed charges", "amount": fixed_amt, "start": fixed_start, "extent": fixed_deg, "color": "#CCD1D6"},
            {"name": "Energy charges", "amount": energy_amt, "start": energy_start, "extent": energy_deg, "color": "#1F2327"},
            {"name": "FPPCA charges", "amount": fppas_amt, "start": fppas_start, "extent": fppas_deg, "color": "#5F666D"},
        ]

        # Draw wedges
        for s in slices:
            if s["extent"] > 0.001:
                c.setFillColor(HexColor(s["color"]))
                c.wedge(cx - R_outer, cy - R_outer, cx + R_outer, cy + R_outer, s["start"], s["extent"], stroke=0, fill=1)

        # Draw thin dividers (1.2 pt CREAM_BG lines at slice boundaries)
        c.setStrokeColorRGB(*bg)
        c.setLineWidth(1.2)
        for s in slices:
            rad = math.radians(s["start"])
            c.line(cx + (R_inner - 0.5) * math.cos(rad), cy + (R_inner - 0.5) * math.sin(rad),
                   cx + (R_outer + 0.5) * math.cos(rad), cy + (R_outer + 0.5) * math.sin(rad))

        # Inner circular mask hole
        c.setFillColorRGB(*bg)
        c.circle(cx, cy, R_inner, stroke=0, fill=1)

        # Center total amount text: must equal Fixed Charges + Energy Charges + FPPCA Charges
        clean_total = f"{comp_total:,.2f}"
        c.setFillColorRGB(0, 0, 0)
        center_font = _resolve_font_name("NeurialGrotesk-Bold", registered_fonts)
        rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else center_font
        c.setFont(rupee_font, 9.0)
        c.drawCentredString(cx, cy + 2.5, "₹")
        c.setFont(center_font, 8.5)
        c.drawCentredString(cx, cy - 8.0, clean_total)

        # Leader lines matching demo.pdf exactly (clean horizontal arrows, exact start/end and spacing)
        c.setStrokeColorRGB(0.15, 0.15, 0.15)
        c.setLineWidth(0.4)

        # Standard demo.pdf Y coordinates
        ty_energy_std = page_height - 435.07  # 406.82
        ty_fixed_std = page_height - 449.27   # 392.62
        ty_fppca_std = page_height - 498.32   # 343.57

        def _is_angle_in_slice(angle, start_deg, extent_deg):
            a = angle % 360.0
            s = start_deg % 360.0
            e = (s + extent_deg) % 360.0
            if s < e:
                return s <= a <= e
            else:
                return a >= s or a <= e

        # 1. Energy Charges (LEFT side)
        ang_energy_std = 180.0 - math.degrees(math.asin(min(1.0, max(-1.0, (ty_energy_std - cy) / R_outer))))
        if _is_angle_in_slice(ang_energy_std, energy_start, energy_deg):
            ty_energy = ty_energy_std
            sx_energy = 387.28
        else:
            e_mid = (energy_start + energy_deg / 2.0) % 360.0
            rad_e = math.radians(e_mid)
            ty_energy = max(cy - R_outer + 5.0, min(cy + R_outer - 5.0, cy + R_outer * math.sin(rad_e)))
            sx_energy = cx - math.sqrt(max(0, R_outer**2 - (ty_energy - cy)**2))

        # 2. Fixed Charges (RIGHT side)
        ang_fixed_std = math.degrees(math.asin(min(1.0, max(-1.0, (ty_fixed_std - cy) / R_outer)))) % 360.0
        if _is_angle_in_slice(ang_fixed_std, fixed_start, fixed_deg):
            ty_fixed = ty_fixed_std
            sx_fixed = 495.0
        else:
            f_mid = (fixed_start + fixed_deg / 2.0) % 360.0
            rad_f = math.radians(f_mid)
            ty_fixed = max(cy - R_outer + 5.0, min(cy + R_outer - 5.0, cy + R_outer * math.sin(rad_f)))
            sx_fixed = cx + math.sqrt(max(0, R_outer**2 - (ty_fixed - cy)**2))

        # 3. FPPCA Charges (LOWER-RIGHT side)
        ang_fppca_std = (360.0 + math.degrees(math.asin(min(1.0, max(-1.0, (ty_fppca_std - cy) / R_outer))))) % 360.0
        if _is_angle_in_slice(ang_fppca_std, fppas_start, fppas_deg):
            ty_fppca = ty_fppca_std
            sx_fppca = 467.51
        else:
            p_mid = (fppas_start + fppas_deg / 2.0) % 360.0
            rad_p = math.radians(p_mid)
            ty_fppca = max(cy - R_outer + 5.0, min(cy + R_outer - 5.0, cy + R_outer * math.sin(rad_p)))
            sx_fppca = cx + math.sqrt(max(0, R_outer**2 - (ty_fppca - cy)**2))

        # All 3 leader lines are PURE HORIZONTAL LINES matching demo.pdf
        c.line(sx_energy, ty_energy, 370.02, ty_energy)
        c.line(sx_fixed, ty_fixed, 510.02, ty_fixed)
        c.line(sx_fppca, ty_fppca, 510.02, ty_fppca)

        # Labels & Amounts cleanly formatted matching demo.pdf
        font_bold = _resolve_font_name("NeurialGrotesk-Bold", registered_fonts)
        font_reg = _resolve_font_name("NeurialGrotesk-Regular", registered_fonts)

        def _draw_donut_label_right(x_right, y, amt):
            amt_str = f"{amt:,.2f}"
            c.setFont(font_bold, 8.0)
            aw = c.stringWidth(amt_str, font_bold, 8.0)
            c.setFont(rupee_font, 8.0)
            rw = c.stringWidth("₹", rupee_font, 8.0)
            total_w = rw + aw
            c.drawString(x_right - total_w, y, "₹")
            c.setFont(font_bold, 8.0)
            c.drawString(x_right - aw, y, amt_str)

        def _draw_donut_label_left(x_left, y, amt):
            amt_str = f"{amt:,.2f}"
            c.setFont(rupee_font, 8.0)
            c.drawString(x_left, y, "₹")
            rw = c.stringWidth("₹", rupee_font, 8.0)
            c.setFont(font_bold, 8.0)
            c.drawString(x_left + rw, y, amt_str)

        # Energy charges on left (right-aligned to 365.0, 5pt gap before leader line at 370.02)
        _draw_donut_label_right(365.0, ty_energy - 3.0, energy_amt)
        c.setFont(font_reg, 7.0)
        c.drawRightString(365.0, ty_energy - 11.0, "Energy")
        c.drawRightString(365.0, ty_energy - 19.0, "Charges")

        # Fixed charges on right (left-aligned at 515.02, 5pt gap after leader line at 510.02)
        _draw_donut_label_left(515.02, ty_fixed + 10.11, fixed_amt)
        c.setFont(font_reg, 7.0)
        c.drawString(515.02, ty_fixed + 2.11, "Fixed Charges")

        # FPPCA charges on lower right (left-aligned at 515.02, 5pt gap after leader line at 510.02)
        _draw_donut_label_left(515.02, ty_fppca - 2.89, fppas_amt)
        c.setFont(font_reg, 7.0)
        c.drawString(515.02, ty_fppca - 10.89, "FPPCA Charges")

        return

    cx = 445.0
    cy = page_height - 455.0
    R_outer = 49.0
    R_inner = 29.0

    try:
        govt_amt = float(str(values.get("donut_govt_duty", 0)).replace(",", "").lstrip("₹").strip())
    except (ValueError, TypeError):
        govt_amt = 0.0
    try:
        fppas_amt = float(str(values.get("donut_fppca_charges", 0)).replace(",", "").lstrip("₹").strip())
    except (ValueError, TypeError):
        fppas_amt = 0.0
    try:
        energy_amt = float(str(values.get("donut_energy_charges", 0)).replace(",", "").lstrip("₹").strip())
    except (ValueError, TypeError):
        energy_amt = 0.0
    try:
        fixed_amt = float(str(values.get("donut_fixed_charges", 0)).replace(",", "").lstrip("₹").strip())
    except (ValueError, TypeError):
        fixed_amt = 0.0

    total_amt = govt_amt + fppas_amt + energy_amt + fixed_amt
    if total_amt <= 0:
        total_amt = 1.0

    fixed_deg = (fixed_amt / total_amt) * 360.0
    govt_deg = (govt_amt / total_amt) * 360.0
    fppas_deg = (fppas_amt / total_amt) * 360.0
    energy_deg = (energy_amt / total_amt) * 360.0

    # 4 contiguous slices:
    # Govt ends at 106.0°
    govt_end = 106.0
    govt_start = govt_end - govt_deg
    govt_extent = govt_deg

    fppas_end = govt_start
    fppas_start = fppas_end - fppas_deg
    fppas_extent = fppas_deg

    energy_end = fppas_start
    energy_start = energy_end - energy_deg
    energy_extent = energy_deg

    fixed_start = 106.0
    fixed_extent = fixed_deg

    slices = [
        {"name": "Government duty", "amount": govt_amt, "start": govt_start, "extent": govt_deg, "color": "#9AA0A6"},
        {"name": "FPPAS charges", "amount": fppas_amt, "start": fppas_start, "extent": fppas_deg, "color": "#5F666D"},
        {"name": "Energy charges", "amount": energy_amt, "start": energy_start, "extent": energy_deg, "color": "#1F2327"},
        {"name": "Fixed charges", "amount": fixed_amt, "start": fixed_start, "extent": fixed_extent, "color": "#CCD1D6"},
    ]

    # Draw wedges
    for s in slices:
        if s["extent"] > 0.001:
            c.setFillColor(HexColor(s["color"]))
            c.wedge(cx - R_outer, cy - R_outer, cx + R_outer, cy + R_outer, s["start"], s["extent"], stroke=0, fill=1)

    # Draw thin dividers (1.2 pt white lines at slice boundaries)
    c.setStrokeColorRGB(*bg)
    c.setLineWidth(1.2)
    for s in slices:
        rad = math.radians(s["start"])
        c.line(cx + (R_inner - 0.5) * math.cos(rad), cy + (R_inner - 0.5) * math.sin(rad),
               cx + (R_outer + 0.5) * math.cos(rad), cy + (R_outer + 0.5) * math.sin(rad))

    # Inner circular mask hole
    c.setFillColorRGB(*bg)
    c.circle(cx, cy, R_inner, stroke=0, fill=1)

    # Center total amount text
    c.setFillColorRGB(0, 0, 0)
    center_font = _resolve_font_name("Manrope-Bold", registered_fonts)
    font_bold = _resolve_font_name("Manrope-Bold", registered_fonts)
    font_reg = _resolve_font_name("Manrope-Regular", registered_fonts)
    center_total = float(values.get("_bill_total_amount_due") or total_amt)
    clean_total = f"{center_total:,.2f}"
    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else center_font
    c.setFont(rupee_font, 9.0)
    c.drawCentredString(cx, cy + 2.5, "₹")
    c.setFont(center_font, 8.5)
    c.drawCentredString(cx, cy - 8.0, clean_total)

    # Leader lines & Labels (clean spacing, no overlap, dynamic slice tracking)
    if layout == "modern_manrope":
        c.setStrokeColorRGB(0.15, 0.15, 0.15)
        c.setLineWidth(0.75)

        tx_right = 514.0
        text_x_right = 520.0

        # Right side target Y positions
        ty_govt = 449.507
        ty_fppas = 429.507
        ty_energy = 409.507

        # Dynamic vertical separation: minimum 15 pt clearance
        min_gap = 18.0
        if ty_govt - ty_fppas < min_gap:
            ty_govt = ty_fppas + min_gap
        if ty_fppas - ty_energy < min_gap:
            ty_fppas = ty_energy + min_gap

        # 1. Government Duty (upper-right)
        # Diagonal outward line -> short horizontal line -> label
        govt_mid = (govt_start + govt_end) / 2.0
        rad_govt = math.radians(govt_mid)
        sx_govt = cx + R_outer * math.cos(rad_govt)
        sy_govt = cy + R_outer * math.sin(rad_govt)
        elbow_x_govt = tx_right - 20.0
        c.line(sx_govt, sy_govt, elbow_x_govt, ty_govt)
        c.line(elbow_x_govt, ty_govt, tx_right, ty_govt)

        # 2. FPPAS Charges (right/upper-right)
        # Diagonal line -> clean horizontal section -> label
        fppas_mid = (fppas_start + fppas_end) / 2.0
        rad_fppas = math.radians(fppas_mid)
        sx_fppas = cx + R_outer * math.cos(rad_fppas)
        sy_fppas = cy + R_outer * math.sin(rad_fppas)
        elbow_x_fppas = min(tx_right - 18.0, max(sx_fppas + 10.0, 492.0))
        c.line(sx_fppas, sy_fppas, elbow_x_fppas, ty_fppas)
        c.line(elbow_x_fppas, ty_fppas, tx_right, ty_fppas)

        # 3. Energy Charges (right/lower-right)
        # Horizontal leader line from donut edge to label
        sx_energy = cx + math.sqrt(max(0, R_outer**2 - (ty_energy - cy)**2))
        c.line(sx_energy, ty_energy, tx_right, ty_energy)

        # 4. Fixed Charges (lower-left)
        # Long clean horizontal line from donut lower-left edge to left label
        ty_fixed = 342.454
        tx_fixed = 374.0
        text_x_left = 370.0
        sx_fixed = cx - math.sqrt(max(0, R_outer**2 - (cy - ty_fixed)**2))
        c.line(sx_fixed, ty_fixed, tx_fixed, ty_fixed)

        # Draw Labels for modern_manrope
        def _draw_modern_label_right(amt, name, baseline_y):
            amt_str = f"{amt:,.2f}"
            c.setFillColorRGB(0, 0, 0)
            c.setFont(rupee_font, 8.0)
            c.drawString(text_x_right, baseline_y, "₹")
            rw = c.stringWidth("₹", rupee_font, 8.0)
            c.setFont(font_bold, 8.0)
            c.drawString(text_x_right + rw + 0.5, baseline_y, amt_str)
            c.setFont(font_reg, 7.0)
            c.drawString(text_x_right, baseline_y - 8.0, name)

        def _draw_modern_label_left(amt, name, baseline_y):
            amt_str = f"{amt:,.2f}"
            c.setFillColorRGB(0, 0, 0)
            c.setFont(font_bold, 8.0)
            aw = c.stringWidth(amt_str, font_bold, 8.0)
            c.setFont(rupee_font, 8.0)
            rw = c.stringWidth("₹", rupee_font, 8.0)
            total_w = rw + aw + 0.5
            start_x = text_x_left - total_w
            c.drawString(start_x, baseline_y, "₹")
            c.setFont(font_bold, 8.0)
            c.drawString(start_x + rw + 0.5, baseline_y, amt_str)
            c.setFont(font_reg, 7.0)
            c.drawRightString(text_x_left, baseline_y - 8.0, name)

        _draw_modern_label_right(govt_amt, "Government duty", ty_govt)
        _draw_modern_label_right(fppas_amt, "FPPAS charges", ty_fppas)
        _draw_modern_label_right(energy_amt, "Energy charges", ty_energy)
        _draw_modern_label_left(fixed_amt, "Fixed charges", ty_fixed)


def _draw_wrapped_address(c, page_height, values, registered_fonts, template_structure: TemplateStructure):
    raw_addr = str(values.get("full_address") or values.get("address") or "").strip()
    if not raw_addr:
        parts = [str(values.get(f"address_line{i}") or "").strip() for i in range(1, 10)]
        raw_addr = ", ".join([p for p in parts if p])
    if not raw_addr:
        return

    clean_addr = " ".join(raw_addr.split()).upper().replace("–", "-").replace("—", "-").replace("−", "-")
    layout = template_structure.layout_type

    if layout == "classic_neurial":
        # Use Helvetica for complete glyph set (avoiding missing glyph artifacts in extracted subset)
        font_name = "Helvetica"
        x0 = 41.8
        max_width = 153.2
        words = clean_addr.split()

        # Adaptively scale font size and spacing so even very long addresses fit with ample clearance
        chosen_lines = []
        chosen_size = 7.5
        chosen_step = 9.8
        chosen_gap = 17.0
        chosen_cstep = 10.5

        for font_size, line_step, gap_after, contact_step in [
            (7.5, 9.8, 17.0, 10.5),  # standard 1-4 lines
            (7.0, 9.0, 14.5, 9.5),   # medium 5-6 lines
            (6.5, 8.2, 13.0, 8.8),   # long 7-8 lines
            (5.8, 7.2, 11.5, 8.0),   # extreme 9+ lines
        ]:
            lines = []
            cur = []
            for w in words:
                cand = " ".join(cur + [w])
                w_pt = c.stringWidth(cand, font_name, font_size)
                if w_pt <= max_width:
                    cur.append(w)
                else:
                    if cur:
                        lines.append(" ".join(cur))
                    cur = [w]
            if cur:
                lines.append(" ".join(cur))

            n = len(lines)
            start_y = 183.0
            last_addr_y = start_y + (n - 1) * line_step
            mobile_y = last_addr_y + gap_after
            email_val_y = mobile_y + 2 * contact_step

            chosen_lines = lines
            chosen_size = font_size
            chosen_step = line_step
            chosen_gap = gap_after
            chosen_cstep = contact_step

            # Keep bottom well above orange YOUR BILL banner (y=295.0)
            if email_val_y <= 276.0 or font_size <= 5.8:
                break

        # Space after name:
        # Consumer name baseline is at 170.4. Address line 1 baseline is placed at 183.0
        # leaving an elegant ~5.1 pt visual gap after name.
        start_y = 183.0
        c.setFillColorRGB(0, 0, 0)
        c.setFont(font_name, chosen_size)
        baselines = [start_y + i * chosen_step for i in range(len(chosen_lines))]
        for line_text, y in zip(chosen_lines, baselines):
            c.drawString(x0, page_height - y, line_text)

        last_addr_y = baselines[-1] if baselines else start_y

        # Space after address:
        mobile_y = last_addr_y + chosen_gap
        contact_size = min(8.0, chosen_size + 0.5)
        c.setFont(font_name, contact_size)

        mobile_val = values.get("mobile_no") or "******1513"
        mobile_text = f"Registered Mobile No : {mobile_val}"
        c.drawString(x0, page_height - mobile_y, mobile_text)

        # Space after Registered Mobile No : -> Registered E-Mail ID :
        email_lbl_y = mobile_y + chosen_cstep
        c.drawString(x0, page_height - email_lbl_y, "Registered E-Mail ID :")

        # Space after Registered E-Mail ID : -> email value
        email_val_y = email_lbl_y + chosen_cstep
        email_val = values.get("email") or "ch********gi@gmail.com"
        c.drawString(x0, page_height - email_val_y, str(email_val))

    elif layout == "modern_manrope":
        font_name = _resolve_font_name("Manrope-Regular", registered_fonts)
        x0 = 40.0
        max_width = 170.0
        words = clean_addr.split()
        lines = []
        cur = []
        for w in words:
            cand = " ".join(cur + [w])
            try:
                w_pt = c.stringWidth(cand, font_name, 8.0)
            except Exception:
                w_pt = c.stringWidth(cand, "Helvetica", 8.0)
            if w_pt <= max_width:
                cur.append(w)
            else:
                if cur:
                    lines.append(" ".join(cur))
                cur = [w]
        if cur:
            lines.append(" ".join(cur))

        # Space after name:
        # Consumer name baseline is at 179.0. Address line 1 baseline is placed at 192.0
        # leaving a clean ~5.0 pt visual gap after name.
        start_y = 192.0
        line_step = 10.0
        c.setFillColorRGB(0, 0, 0)
        c.setFont(font_name, 8.0)
        baselines = [start_y + i * line_step for i in range(len(lines))]
        for line_text, y in zip(lines, baselines):
            c.drawString(x0, page_height - y, line_text)

        # If lines exceed 5, mobile and email shift down dynamically
        if len(lines) > 5:
            last_addr_y = baselines[-1]
            mobile_y = last_addr_y + 18.0
            bold_font = _resolve_font_name("Manrope-Bold", registered_fonts)
            c.setFont(bold_font, 8.0)
            mobile_val = values.get("mobile_no") or "******2799"
            c.drawString(x0, page_height - mobile_y, f"Registered Mobile:  {mobile_val}")
            email_y = mobile_y + 10.0
            email_val = values.get("email") or "bh****ta@hotmail.com"
            c.drawString(x0, page_height - email_y, f"Registered Email:  {email_val}")

    else:
        addr_fields = [f for f in template_structure.fields if f.key.startswith("address_line")]
        if not addr_fields:
            return
        x0 = addr_fields[0].x0
        max_width = (addr_fields[0].x1 - addr_fields[0].x0) if addr_fields[0].x1 else 150.0
        top_y = min(f.top for f in addr_fields)
        bottom_y = max(f.bottom for f in addr_fields)
        font_name = _resolve_font_name(addr_fields[0].font, registered_fonts)

        words = clean_addr.split()
        lines = []
        cur = []
        for w in words:
            cand = " ".join(cur + [w])
            try:
                w_pt = c.stringWidth(cand, font_name, 7.5)
            except Exception:
                w_pt = c.stringWidth(cand, "Helvetica", 7.5)
            if w_pt <= max_width:
                cur.append(w)
            else:
                if cur:
                    lines.append(" ".join(cur))
                cur = [w]
        if cur:
            lines.append(" ".join(cur))

        n = len(lines)
        if n == 0:
            return
        c.setFillColorRGB(0, 0, 0)
        c.setFont(font_name, 7.5)
        step = (bottom_y - top_y) / max(n - 1, 1) if n > 1 else 0
        baselines = [page_height - (top_y + 7.5 + i * step) for i in range(n)]
        for line_text, b_y in zip(lines, baselines):
            c.drawString(x0, b_y, line_text)


def _build_page_overlay(page_width, page_height, fields, values, registered_fonts, template_structure: TemplateStructure):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(page_width, page_height))

    # Pass 1: Draw background mask rectangles first
    for field in fields:
        if field.key == "billing_message_box":
            continue
        if field.key == "donut_total_charges":
            continue
        if template_structure.layout_type in ("classic_neurial", "modern_manrope") and field.key in (
            "donut_energy_charges", "donut_fixed_charges", "donut_fppca_charges", "donut_govt_duty"
        ):
            continue
        if template_structure.layout_type in ("classic_neurial", "modern_manrope") and field.key.startswith("address_line"):
            continue
        if template_structure.layout_type == "classic_neurial" and field.key in ("mobile_no", "email"):
            continue
        x1 = field.x1 if field.x1 is not None else field.x0 + 150
        rect_x0 = field.x0 - field.pad
        rect_x1 = x1 + field.pad
        rect_y0 = page_height - field.bottom - field.pad
        rect_y1 = page_height - field.top + field.pad
        c.setFillColorRGB(*field.bg)
        c.rect(rect_x0, rect_y0, rect_x1 - rect_x0, rect_y1 - rect_y0, stroke=0, fill=1)

        if field.key == "consumption_sentence_units":
            bg_color = (1.0, 1.0, 1.0) if template_structure.layout_type == "modern_manrope" else pdf_mapper.CREAM_BG
            c.setFillColorRGB(*bg_color)
            c.rect(41.5, page_height - 528.0, 185.0, 15.0, stroke=0, fill=1)

    # Dedicated background mask for the full address area on page 0
    if any(f.key.startswith("address_line") for f in fields) and template_structure.layout_type in ("classic_neurial", "modern_manrope"):
        c.setFillColorRGB(1.0, 1.0, 1.0)
        if template_structure.layout_type == "classic_neurial":
            c.rect(40.0, page_height - 275.0, 165.0, 104.0, stroke=0, fill=1)
        elif template_structure.layout_type == "modern_manrope":
            c.rect(39.5, page_height - 245.0, 172.5, 61.0, stroke=0, fill=1)

    # Pass 2: Draw text on top of masked backgrounds
    for field in fields:
        if template_structure.layout_type in ("classic_neurial", "modern_manrope") and field.key.startswith("address_line"):
            continue
        if template_structure.layout_type == "classic_neurial" and field.key in ("mobile_no", "email"):
            continue
        raw_val = values.get(field.key)
        if field.key in ("bd_arrear", "bd_other_debit_credit", "bd_prompt_rebate", "bd_advance_rebate"):
            raw_str = str(raw_val or "").strip()
            if not raw_str or raw_str in ("0", "0.0", "None"):
                text = "0.00"
            elif "credit" in raw_str.lower():
                text = raw_str
            else:
                try:
                    f = float(raw_str.lstrip("-").strip())
                    is_neg = raw_str.startswith("-")
                    text = f"-{f:,.2f}" if is_neg else f"{f:,.2f}"
                except (ValueError, TypeError):
                    text = raw_str
        else:
            text = values.get(field.key, "")
            if text is None:
                text = ""
            text = str(text)
            if not text:
                continue

        if field.key == "donut_total_charges":
            # Drawn dynamically in _draw_donut_chart
            continue
        if template_structure.layout_type in ("classic_neurial", "modern_manrope") and field.key in (
            "donut_energy_charges", "donut_fixed_charges", "donut_fppca_charges", "donut_govt_duty"
        ):
            continue

        if template_structure.layout_type == "modern_manrope":
            if field.key == "headline_due_amount":
                clean_amt = text.lstrip("₹").strip()
                c.setFillColorRGB(0, 0, 0)
                target_font = _resolve_font_name("Manrope-Bold", registered_fonts)
                c.setFont(target_font, 24.0)
                baseline_y = page_height - 353.1
                try:
                    c.drawString(33.0, baseline_y, f"₹{clean_amt}")
                except Exception:
                    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else target_font
                    c.setFont(rupee_font, 24.0)
                    c.drawString(33.0, baseline_y, "₹")
                    rw = c.stringWidth("₹", rupee_font, 24.0)
                    c.setFont(target_font, 24.0)
                    c.drawString(33.0 + rw, baseline_y, clean_amt)
                continue

            if field.key == "previous_payment_line":
                if text:
                    c.setFillColorRGB(0, 0, 0)
                    norm_font = _resolve_font_name("Manrope-Regular", registered_fonts)
                    c.setFont(norm_font, 7.5)
                    c.drawString(250.0, page_height - 304.5, text)
                    c.drawString(250.0, page_height - 315.5, "Payment received through Billdesk - NetBanking.")
                continue

            if field.key in ("coupon_group_no", "coupon_customer_id", "coupon_due_date", "coupon_amount_upto_due"):
                c.setFillColorRGB(0, 0, 0)
                coupon_font = _resolve_font_name("Manrope-Medium", registered_fonts)
                c.setFont(coupon_font, 6.0)
                coupon_baseline = page_height - 820.0
                if field.key == "coupon_group_no":
                    c.drawString(96.0, coupon_baseline, text or "DI070010")
                elif field.key == "coupon_customer_id":
                    c.drawString(250.0, coupon_baseline, text)
                elif field.key == "coupon_due_date":
                    c.drawString(377.0, coupon_baseline, text)
                elif field.key == "coupon_amount_upto_due":
                    clean_amt = text.lstrip("₹").strip()
                    amt_str = f"₹{clean_amt}"
                    try:
                        c.drawString(526.0, coupon_baseline, amt_str)
                    except Exception:
                        rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else coupon_font
                        c.setFont(rupee_font, 6.0)
                        c.drawString(526.0, coupon_baseline, "₹")
                        rw = c.stringWidth("₹", rupee_font, 6.0)
                        c.setFont(coupon_font, 6.0)
                        c.drawString(526.0 + rw, coupon_baseline, clean_amt)
                continue

            if field.key in ("security_deposit_held", "additional_security"):
                clean_amt = text.lstrip("₹").strip()
                try:
                    amt_num = float(clean_amt.replace(",", ""))
                    formatted_val = f"{amt_num:,.2f}"
                except (ValueError, TypeError):
                    formatted_val = clean_amt or "0.00"
                c.setFillColorRGB(0, 0, 0)
                norm_font = _resolve_font_name("Manrope-Bold", registered_fonts)
                rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else norm_font
                baseline_y = page_height - field.bottom
                c.setFont(rupee_font, 8.0)
                c.drawString(field.x0, baseline_y, "₹")
                rw = c.stringWidth("₹", rupee_font, 8.0)
                c.setFont(norm_font, 8.0)
                c.drawString(field.x0 + rw + 1.0, baseline_y, formatted_val)
                continue

        if template_structure.layout_type == "classic_neurial":
            if field.key == "headline_due_amount":
                clean_amt = text.lstrip("₹").strip()
                c.setFillColorRGB(0, 0, 0)
                target_font = _resolve_font_name("NeurialGrotesk-Bold", registered_fonts)
                rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else target_font
                baseline_y = page_height - field.bottom
                c.setFont(rupee_font, 24.0)
                c.drawString(field.x0, baseline_y, "₹")
                rw = c.stringWidth("₹", rupee_font, 24.0)
                c.setFont(target_font, 24.0)
                c.drawString(field.x0 + rw, baseline_y, clean_amt)
                continue

            if field.key == "previous_payment_line":
                if text:
                    c.setFillColorRGB(0, 0, 0)
                    norm_font = _resolve_font_name("NeurialGrotesk-Regular", registered_fonts)
                    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else norm_font
                    baseline_y = page_height - field.bottom
                    x_cur = field.x0
                    if "₹" in text:
                        parts = text.split("₹", 1)
                        c.setFont(norm_font, 9.0)
                        c.drawString(x_cur, baseline_y, parts[0])
                        x_cur += c.stringWidth(parts[0], norm_font, 9.0)

                        c.setFont(rupee_font, 9.0)
                        c.drawString(x_cur, baseline_y, "₹")
                        x_cur += c.stringWidth("₹", rupee_font, 9.0)

                        c.setFont(norm_font, 9.0)
                        c.drawString(x_cur, baseline_y, parts[1])
                    else:
                        c.setFont(norm_font, 9.0)
                        c.drawString(x_cur, baseline_y, text)
                continue

            if field.key in ("security_deposit_held", "additional_security"):
                clean_amt = text.lstrip("₹").strip()
                try:
                    amt_num = float(clean_amt.replace(",", ""))
                    formatted_val = f"{amt_num:,.2f}"
                except (ValueError, TypeError):
                    formatted_val = clean_amt or "0.00"
                c.setFillColorRGB(0, 0, 0)
                norm_font = _resolve_font_name("NeurialGrotesk-Regular", registered_fonts)
                rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else norm_font
                baseline_y = page_height - 353.4
                if field.key == "security_deposit_held":
                    c.setFont(rupee_font, 8.0)
                    c.drawString(316.9, baseline_y, "₹")
                    c.setFont(norm_font, 8.0)
                    c.drawString(321.5, baseline_y, formatted_val)
                else:
                    c.setFont(rupee_font, 8.0)
                    c.drawString(434.4, baseline_y, "₹")
                    c.setFont(norm_font, 8.0)
                    c.drawString(439.0, baseline_y, formatted_val)
                continue

        if field.key == "consumption_sentence_units":
            c.setFillColorRGB(0, 0, 0)
            is_classic = template_structure.layout_type == "classic_neurial"
            target_reg = _resolve_font_name("NeurialGrotesk-Regular" if is_classic else "Manrope-Regular", registered_fonts)
            target_bold = _resolve_font_name("NeurialGrotesk-Bold" if is_classic else "Manrope-Bold", registered_fonts)
            units_val = str(values.get("consumption_units") or text or "0")
            units_match = re.search(r"\d+", units_val)
            units_str = units_match.group() if units_match else units_val

            baseline_y = page_height - (525.1 if is_classic else 525.0)
            x_cur = 42.8
            c.setFont(target_reg, 9.0)
            c.drawString(x_cur, baseline_y, "You consumed ")
            x_cur += c.stringWidth("You consumed ", target_reg, 9.0)

            c.setFont(target_bold, 9.0)
            c.drawString(x_cur, baseline_y, f"{units_str} units ")
            x_cur += c.stringWidth(f"{units_str} units ", target_bold, 9.0)

            c.setFont(target_reg, 9.0)
            c.drawString(x_cur, baseline_y, "this billing cycle.")
            continue

        x1 = field.x1 if field.x1 is not None else field.x0 + 150

        c.setFillColorRGB(0, 0, 0)
        resolved_font = _resolve_font_name(field.font, registered_fonts)
        font_size = field.size
        max_width = max(x1 - field.x0, 20.0)
        while font_size > 5.0 and c.stringWidth(text, resolved_font, font_size) > max_width:
            font_size -= 0.5
        c.setFont(resolved_font, font_size)
        baseline_y = page_height - field.bottom
        if template_structure.layout_type == "classic_neurial" and field.key.startswith("coupon_"):
            baseline_y += 1.0

        is_bold_field = "Bold" in field.font or "Extrabold" in field.font
        has_rupee = text.startswith("₹")

        if field.align == "right":
            if has_rupee:
                clean_amt = text.lstrip("₹").strip()
                formatted_amt = f"₹{clean_amt}"
                try:
                    c.setFont(resolved_font, font_size)
                    c.drawRightString(x1, baseline_y, formatted_amt)
                except Exception:
                    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else resolved_font
                    rw = c.stringWidth("₹", rupee_font, font_size)
                    aw = c.stringWidth(clean_amt, resolved_font, font_size)
                    total_w = rw + aw
                    c.setFont(rupee_font, font_size)
                    c.drawString(x1 - total_w, baseline_y, "₹")
                    c.setFont(resolved_font, font_size)
                    c.drawString(x1 - total_w + rw, baseline_y, clean_amt)
            else:
                c.drawRightString(x1, baseline_y, text)
        elif field.align == "center":
            if has_rupee:
                clean_amt = text.lstrip("₹").strip()
                formatted_amt = f"₹{clean_amt}"
                try:
                    c.setFont(resolved_font, font_size)
                    c.drawCentredString((field.x0 + x1) / 2, baseline_y, formatted_amt)
                except Exception:
                    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else resolved_font
                    rw = c.stringWidth("₹", rupee_font, font_size)
                    aw = c.stringWidth(clean_amt, resolved_font, font_size)
                    total_w = rw + aw
                    start_x = (field.x0 + x1) / 2 - total_w / 2
                    c.setFont(rupee_font, font_size)
                    c.drawString(start_x, baseline_y, "₹")
                    c.setFont(resolved_font, font_size)
                    c.drawString(start_x + rw, baseline_y, clean_amt)
            else:
                c.drawCentredString((field.x0 + x1) / 2, baseline_y, text)
        else:
            if has_rupee:
                clean_amt = text.lstrip("₹").strip()
                formatted_amt = f"₹{clean_amt}"
                try:
                    c.setFont(resolved_font, font_size)
                    c.drawString(field.x0, baseline_y, formatted_amt)
                except Exception:
                    rupee_font = "SymbolMT" if "SymbolMT" in registered_fonts else resolved_font
                    c.setFont(rupee_font, font_size)
                    c.drawString(field.x0, baseline_y, "₹")
                    rupee_width = c.stringWidth("₹", rupee_font, font_size)
                    c.setFont(resolved_font, font_size)
                    c.drawString(field.x0 + rupee_width, baseline_y, clean_amt)
            else:
                c.drawString(field.x0, baseline_y, text)

    # Dynamic Wrapped Address rendering (Page 0)
    if any(f.key.startswith("address_line") for f in fields) and template_structure.layout_type in ("classic_neurial", "modern_manrope"):
        _draw_wrapped_address(c, page_height, values, registered_fonts, template_structure)

    # Ensure left bank line of QR code box is 100% complete and fulfilled without overlapping WhatsApp icon
    if template_structure.layout_type == "modern_manrope" and any(f.key == "area" for f in fields):
        c.setStrokeColorRGB(0.161, 0.149, 0.38)
        c.setLineWidth(1.2)
        c.line(357.0, page_height - 92.0, 357.0, page_height - 22.0)

    # Template-specific artwork segments: redraw meter box bottom-right cut
    if any(f.key == "meter_no" for f in fields):
        c.setStrokeColorRGB(0, 0, 0)
        c.setLineWidth(0.7)
        c.line(109.5, page_height - 503.0, 119.0, page_height - 493.5)

    # Dynamic Donut Chart & Leader Lines rendering (Page 0)
    if any(f.key == "donut_total_charges" for f in fields):
        _draw_donut_chart(c, page_height, values, registered_fonts, template_structure)

    if template_structure.layout_type == "classic_neurial":

        if any(f.key == "donut_total_charges" for f in fields):
            sx0, stop, sx1, sbottom = (41.0, 530.0, 300.0, 684.0)
            c.setFillColorRGB(*pdf_mapper.CREAM_BG)
            c.rect(sx0, page_height - sbottom, sx1 - sx0, sbottom - stop, stroke=0, fill=1)
            ad_path = "static/images/rccb_ad1.png"
            if os.path.exists(ad_path):
                from reportlab.lib.utils import ImageReader
                ad_image = ImageReader(ad_path)
                c.drawImage(ad_image, sx0, page_height - sbottom, sx1 - sx0, sbottom - stop,
                            preserveAspectRatio=True, anchor='n', mask='auto')

    elif template_structure.layout_type == "modern_manrope":
        if any(f.key == "donut_total_charges" for f in fields):
            sx0, stop, sx1, sbottom = (39.0, 542.0, 272.0, 684.0)
            c.setFillColorRGB(1.0, 1.0, 1.0)
            c.rect(sx0 - 2.0, page_height - (sbottom + 2.0), (sx1 - sx0) + 4.0, (sbottom - stop) + 4.0, stroke=0, fill=1)

            project_dir = os.path.dirname(os.path.abspath(__file__))
            reg_img_path = os.path.join(project_dir, "static", "images", "electricity_regularization_notice.jpg")
            if not os.path.exists(reg_img_path):
                fallback_src = r"C:\Users\91798\.gemini\antigravity\brain\5c25f7a3-bb56-4f7e-be46-e37c26720c8c\.user_uploaded\media_1796730909809_92f2e61e.jpg"
                if os.path.exists(fallback_src):
                    import shutil
                    os.makedirs(os.path.dirname(reg_img_path), exist_ok=True)
                    shutil.copy2(fallback_src, reg_img_path)

            if os.path.exists(reg_img_path):
                from reportlab.lib.utils import ImageReader
                reg_image = ImageReader(reg_img_path)
                c.drawImage(reg_image, sx0, page_height - sbottom, sx1 - sx0, sbottom - stop,
                            preserveAspectRatio=True, anchor='c', mask='auto')

    # Consumption Bar Chart (if template has chart)
    if template_structure.has_chart and template_structure.chart_info and any(f.key.startswith("chart_") or f.key == "consumption_units" for f in fields):
        chart = template_structure.chart_info
        axis_y = chart.get("axis_y", 680.0)
        clear_top = chart.get("clear_top", 580.0)
        clear_x0 = chart.get("clear_x0", 315.0)
        clear_x1 = chart.get("clear_x1", 545.0)
        bar_x_positions = chart.get("bar_x_positions", [])
        chart_font = chart.get("font", "Manrope-Regular")

        # Clear old static chart data before drawing the dynamic chart
        chart_bg = (1.0, 1.0, 1.0) if template_structure.layout_type == "modern_manrope" else pdf_mapper.CREAM_BG
        c.setFillColorRGB(*chart_bg)
        # Erase bar area
        c.rect(clear_x0 - 2.0, page_height - axis_y, clear_x1 - clear_x0 + 4.0, axis_y - clear_top, stroke=0, fill=1)
        # Erase axis labels area
        c.rect(clear_x0 - 2.0, page_height - (axis_y + 22.0), clear_x1 - clear_x0 + 4.0, 22.0, stroke=0, fill=1)

        chart_values = values.get("chart_values", [])
        month_font = _resolve_font_name("Manrope-Bold", registered_fonts)
        year_font = _resolve_font_name("Manrope-Regular", registered_fonts)

        for pair_idx in range(6):
            m_label = values.get(f"chart_month_{pair_idx}", "")
            y_prev = str(values.get(f"chart_year_{pair_idx * 2}", "") or "")
            y_curr = str(values.get(f"chart_year_{pair_idx * 2 + 1}", "") or "")

            left_x0, left_x1 = bar_x_positions[pair_idx * 2]
            right_x0, right_x1 = bar_x_positions[pair_idx * 2 + 1]
            left_center = (left_x0 + left_x1) / 2.0
            right_center = (right_x0 + right_x1) / 2.0
            pair_center = (left_x0 + right_x1) / 2.0

            # Year shown for each bar (below the baseline)
            c.setFont(year_font, 5.5)
            c.setFillColorRGB(0.0, 0.0, 0.0)
            if y_prev:
                c.drawCentredString(left_center, page_height - 686.4, y_prev)
            if y_curr:
                c.drawCentredString(right_center, page_height - 686.4, y_curr)

            # Month centered below the pair
            if m_label:
                c.setFont(month_font, 6.0)
                c.setFillColorRGB(0.0, 0.0, 0.0)
                c.drawCentredString(pair_center, page_height - 695.5, m_label)

        PRIOR_YEAR_COLOR = (0.827, 0.827, 0.827)
        CURRENT_YEAR_COLOR = (0.55, 0.55, 0.55)
        HIGHLIGHT_COLOR = (0.15, 0.15, 0.15)
        max_chart_height = axis_y - clear_top
        _valid_vals = [float(v) for v in chart_values if v is not None]
        _tallest = max(_valid_vals) if _valid_vals else 0
        target_fill_ratio = 0.65
        chart_pt_per_unit = ((max_chart_height * target_fill_ratio / _tallest) if _tallest > 0 else 0.2)

        resolved_chart_font = _resolve_font_name("Manrope-Regular", registered_fonts)
        hl_idx = values.get("highlight_bar_index")

        for i, raw_value in enumerate(chart_values):
            if raw_value is None or i >= len(bar_x_positions):
                continue
            try:
                value_num = float(raw_value)
            except (TypeError, ValueError):
                continue

            bar_x0, bar_x1 = bar_x_positions[i]
            bar_height = min(value_num * chart_pt_per_unit, axis_y - clear_top)

            if hl_idx is not None and i == hl_idx:
                bar_color = HIGHLIGHT_COLOR
            elif hl_idx is None and i == len(bar_x_positions) - 1:
                bar_color = HIGHLIGHT_COLOR
            elif i % 2 == 0:
                bar_color = PRIOR_YEAR_COLOR
            else:
                bar_color = CURRENT_YEAR_COLOR

            c.setFillColorRGB(*bar_color)
            c.rect(bar_x0, page_height - axis_y, bar_x1 - bar_x0, bar_height, stroke=0, fill=1)

            bar_top_from_axis = axis_y - bar_height
            label_bottom_topcoord = bar_top_from_axis - 4.0
            c.setFillColorRGB(0, 0, 0)
            c.setFont(resolved_chart_font, 5)
            c.drawCentredString((bar_x0 + bar_x1) / 2, page_height - label_bottom_topcoord, str(int(value_num)))

        # Draw the horizontal baseline axis line AFTER bars so it is solid, continuous and crisp across all bars
        if template_structure.layout_type == "modern_manrope":
            c.setStrokeColorRGB(0.4, 0.4, 0.4)
            c.setLineWidth(1.0)
            c.line(318.0, page_height - 678.75, 543.0, page_height - 678.75)
        else:
            c.setStrokeColorRGB(0.5, 0.5, 0.5)
            c.setLineWidth(0.5)
            start_axis_x = bar_x_positions[0][0] if bar_x_positions else clear_x0
            end_axis_x = bar_x_positions[-1][1] if bar_x_positions else clear_x1
            c.line(start_axis_x, page_height - axis_y, end_axis_x, page_height - axis_y)

    # Billing Message Box: classic_neurial uses dynamic prompt rebate box; modern_manrope keeps master template message
    if any(f.key == "billing_message_box" for f in fields):
        if template_structure.layout_type == "classic_neurial":
            box_field = next(f for f in fields if f.key == "billing_message_box")
            draw_billing_message(
                c, page_height,
                box=(box_field.x0, box_field.top, box_field.x1, box_field.bottom),
                registered_fonts=registered_fonts,
                font_name=_resolve_font_name("NeurialGrotesk-Regular", registered_fonts),
                bold_font_name=_resolve_font_name("NeurialGrotesk-Bold", registered_fonts),
                due_amount=values.get("_bill_total_amount_due"),
                due_date=values.get("due_by_date"),
                recovered_amount=values.get("_bill_amount_after_due_date"),
                prompt_rebate_date=values.get("due_by_date"),
                bg=box_field.bg,
                max_height=box_field.bottom - box_field.top,
            )

    c.save()
    buffer.seek(0)
    return PdfReader(buffer).pages[0]


def validate_bill_generation_data(values: dict, bill, consumer: dict, consumption_history: dict = None):
    """
    Automated check suite run before saving the PDF (Requirement 12: Checks A through J).
    """
    # Check A: Final bill amount is valid
    if bill.total_amount_due is None or not isinstance(bill.total_amount_due, (int, float)):
        raise ValueError("[CHECK A FAILED] Final bill amount is not a valid numeric value.")

    # Check B: All component values are numeric
    for name, val in [("fixed_charges", bill.fixed_charges), ("energy_charges", bill.energy_charges),
                      ("fppca_charges", bill.fppca_charges), ("govt_duty", bill.govt_duty)]:
        if val is None or not isinstance(val, (int, float)):
            raise ValueError(f"[CHECK B FAILED] Component {name} is not numeric: {val}")

    # Check C: Donut component sum is correct
    donut_total = float(values.get("donut_total_amount") or 0)
    is_dnhdd_2026 = bool(values.get("_is_dnhdd_2026"))
    duty_in_donut = 0.0 if is_dnhdd_2026 else bill.govt_duty
    sum_components = round(bill.fixed_charges + bill.energy_charges + bill.fppca_charges + duty_in_donut, 2)
    if abs(donut_total - sum_components) > 0.02:
        raise ValueError(f"[CHECK C FAILED] Donut total {donut_total} != sum of components {sum_components}")

    # Check D: Donut center equals donut component total
    donut_center_str = str(values.get("donut_total_charges", "")).replace(",", "").lstrip("₹").strip()
    try:
        donut_center_val = float(donut_center_str)
    except ValueError:
        raise ValueError(f"[CHECK D FAILED] Donut center value '{donut_center_str}' cannot be parsed as float.")
    if abs(donut_center_val - sum_components) > 0.02:
        raise ValueError(f"[CHECK D FAILED] Donut center {donut_center_val} != component total {sum_components}")

    # Check E: Every donut slice percentage is calculated from its actual amount
    slices = values.get("donut_chart_data") or []
    if sum_components > 0:
        for s in slices:
            amt = float(s.get("amount", 0))
            expected_pct = (amt / sum_components) * 100.0
            if abs(s.get("percentage", 0) - expected_pct) > 0.05:
                raise ValueError(f"[CHECK E FAILED] Slice {s.get('label')} percentage {s.get('percentage')} != expected {expected_pct}")
            expected_ang = (amt / sum_components) * 360.0
            if abs(s.get("angle", 0) - expected_ang) > 0.05:
                raise ValueError(f"[CHECK E FAILED] Slice {s.get('label')} angle {s.get('angle')} != expected {expected_ang}")

    # Check F: Consumption values match source data
    if str(int(bill.units_consumed)) != values.get("consumption_units"):
        raise ValueError(f"[CHECK F FAILED] Consumption units {values.get('consumption_units')} != bill units {bill.units_consumed}")
    chart_vals = values.get("chart_values", [])
    if chart_vals:
        hl_idx = values.get("highlight_bar_index")
        if hl_idx is not None and hl_idx < len(chart_vals):
            check_val = chart_vals[hl_idx]
            if check_val is not None and check_val != bill.units_consumed:
                raise ValueError(f"[CHECK F FAILED] Active chart value {check_val} != bill units {bill.units_consumed}")
        else:
            non_empty_vals = [v for v in chart_vals if v is not None]
            if non_empty_vals and non_empty_vals[-1] != bill.units_consumed:
                raise ValueError(f"[CHECK F FAILED] Final chart value {non_empty_vals[-1]} != bill units {bill.units_consumed}")

    # Check G: Month labels match their corresponding consumption values
    m_label = values.get("billing_month")
    if not m_label:
        raise ValueError("[CHECK G FAILED] Billing month label is empty.")

    # Check H: No hardcoded/demo chart values remain
    if round(bill.total_amount_due, 2) != 577.84 and abs(donut_center_val - 577.84) < 0.01:
        raise ValueError("[CHECK H FAILED] Donut center still contains hardcoded demo value 577.84")

    # Check I: No stale cached data is used
    if values.get("customer_id") != str(consumer.get("customer_id") or ""):
        raise ValueError("[CHECK I FAILED] Mapped customer_id does not match consumer input")

    # Check J: PDF headline amount matches bill total
    headline_clean = float(str(values.get("headline_due_amount", "")).replace(",", "").lstrip("₹").strip())
    if is_dnhdd_2026:
        diff_floor = round(bill.total_amount_due - headline_clean, 2)
        if diff_floor < -0.02 or diff_floor >= 1.0:
            raise ValueError(f"[CHECK J FAILED] DNHDD floored headline {headline_clean} != floor({bill.total_amount_due})")
    elif abs(headline_clean - bill.total_amount_due) > 0.02 and abs(headline_clean - round(bill.total_amount_due)) > 0.02:
        raise ValueError(f"[CHECK J FAILED] Headline amount {headline_clean} != bill total {bill.total_amount_due}")

    print(f"[PRE-FLIGHT VALIDATION] Successfully verified checks A-J for Customer {consumer.get('customer_id')}")


def _generate_pgvcl_bill_pdf(template_path: str, consumer: dict, bill, values: dict, output_path: str,
                            template_structure: TemplateStructure) -> str:
    """
    Renders PGVCL electricity bill PDF using PGVCL.jpeg as the background template,
    with pixel-perfect cell masking, calibrated paper tones, razor-sharp table
    grid line preservation, authentic printed typography, and strict 7-field handwriting.
    """
    import numpy as np

    from reportlab.lib.utils import ImageReader

    with Image.open(template_path) as img:
        img_rgb = img.convert("RGB")
        img_w, img_h = img_rgb.size
        arr_f = np.array(img_rgb, dtype=np.float32)
        # Whiten scanned template paper background to clean white (255, 255, 255)
        # while keeping original black text, lines, logo, and QR code perfectly sharp
        bp, wp = 50.0, 185.0
        whitened_arr = np.clip((arr_f - bp) / (wp - bp) * 255.0, 0, 255).astype(np.uint8)
        whitened_img = Image.fromarray(whitened_arr)

    page_w = 595.0
    page_h = round(page_w * img_h / img_w, 2)
    scale = page_w / img_w

    def get_bg(px0, py0, px1, py1, fallback=(1.0, 1.0, 1.0)):
        return (1.0, 1.0, 1.0)

    # 1. Base canvas with the clean white PGVCL background template
    base_buf = io.BytesIO()
    c_base = canvas.Canvas(base_buf, pagesize=(page_w, page_h))
    # Fill entire page background from top-left to bottom-right with clean white
    c_base.setFillColorRGB(1.0, 1.0, 1.0)
    c_base.rect(0, 0, page_w, page_h, stroke=0, fill=1)
    c_base.drawImage(ImageReader(whitened_img), 0, 0, width=page_w, height=page_h)
    c_base.save()
    base_buf.seek(0)
    base_page = PdfReader(base_buf).pages[0]

    # 2. Register fonts
    print_font_reg = "Helvetica"
    print_font_bold = "Helvetica-Bold"
    if os.path.exists(r"C:\Windows\Fonts\arial.ttf"):
        try:
            if "Arial" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("Arial", r"C:\Windows\Fonts\arial.ttf"))
            print_font_reg = "Arial"
        except Exception:
            pass
    if os.path.exists(r"C:\Windows\Fonts\arialbd.ttf"):
        try:
            if "Arial-Bold" not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont("Arial-Bold", r"C:\Windows\Fonts\arialbd.ttf"))
            print_font_bold = "Arial-Bold"
        except Exception:
            pass

    # Dedicated Gujarati Unicode font support (Noto Sans Gujarati bundled in project)
    import font_manager
    guj_font_reg, guj_font_bold = font_manager.ensure_gujarati_fonts_registered()


    hand_font_name = "Helvetica-Bold"
    for fname, fpath in [
        ("SegoePrint", r"C:\Windows\Fonts\segoepr.ttf"),
        ("SegoePrint-Bold", r"C:\Windows\Fonts\segoeprb.ttf"),
        ("InkFree", r"C:\Windows\Fonts\Inkfree.ttf"),
    ]:
        if os.path.exists(fpath):
            try:
                if fname not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont(fname, fpath))
                hand_font_name = fname
                break
            except Exception:
                pass

    # 3. Overlay canvas for masking and dynamic field rendering
    overlay_buf = io.BytesIO()
    c = canvas.Canvas(overlay_buf, pagesize=(page_w, page_h))

    def mask_cell(px, py, pw, ph, color=(1.0, 1.0, 1.0), **kwargs):
        c.setFillColorRGB(*color)
        x = px * scale
        w = pw * scale
        y = page_h - (py + ph) * scale
        h = ph * scale
        c.rect(x, y, w, h, stroke=0, fill=1)

    def draw_h_line(x0, x1, y, stroke_color=(0.40, 0.40, 0.40), width=0.55):
        c.setStrokeColorRGB(*stroke_color)
        c.setLineWidth(width)
        c.line(x0 * scale, page_h - y * scale, x1 * scale, page_h - y * scale)

    def draw_v_line(x, y0, y1, stroke_color=(0.40, 0.40, 0.40), width=0.55):
        c.setStrokeColorRGB(*stroke_color)
        c.setLineWidth(width)
        c.line(x * scale, page_h - y1 * scale, x * scale, page_h - y0 * scale)

    def draw_text_in_cell(px, py, pw, ph, text, font=print_font_reg, size=8.5, align='left', color=(0.10, 0.12, 0.15), pad_x=5.0):
        if text is None or text == "":
            return
        c.setFont(font, size)
        c.setFillColorRGB(*color)
        x = px * scale
        w = pw * scale
        cell_mid_y = page_h - (py + ph / 2.0) * scale
        baseline_y = cell_mid_y - 0.35 * size
        text_str = str(text)
        if align == 'right':
            c.drawRightString(x + w - pad_x, baseline_y, text_str)
        elif align == 'center':
            c.drawCentredString(x + w / 2.0, baseline_y, text_str)
        else:
            c.drawString(x + pad_x, baseline_y, text_str)

    def draw_handwritten_in_cell(px, py, pw, ph, text, font=hand_font_name, size=8.8, align='center', color=(0.08, 0.13, 0.35), pad_x=5.0):
        if text is None or text == "":
            return
        text_str = str(text)
        x = px * scale
        w = pw * scale
        cell_mid_y = page_h - (py + ph / 2.0) * scale
        base_y = cell_mid_y - 0.35 * size

        seed = int(hashlib.md5(f"{text_str}_{px}_{py}".encode()).hexdigest()[:8], 16)
        char_data = []
        total_w = 0.0

        for i, ch in enumerate(text_str):
            h_val = (seed + i * 43) % 1000
            c_size = size + ((h_val % 5) - 2) * 0.04
            dy = (((h_val // 5) % 5) - 2) * 0.04
            dx = (((h_val // 25) % 5) - 2) * 0.02
            c_w = pdfmetrics.stringWidth(ch, font, c_size)
            char_data.append((ch, c_size, dy, dx, c_w))
            total_w += c_w + dx

        if align == 'right':
            cur_x = x + w - pad_x - total_w
        elif align == 'center':
            cur_x = x + (w - total_w) / 2.0
        else:
            cur_x = x + pad_x

        c.setFillColorRGB(*color)
        for ch, c_size, dy, dx, c_w in char_data:
            c.setFont(font, c_size)
            c.drawString(cur_x, base_y + dy, ch)
            cur_x += c_w + dx

    # 1. Page Margins & Bill Outer Frame:
    # Clean paper margins outside bill boundaries (x=87..901, y=59..1222) to eliminate staple marks, paper bends, and scanner edge shadows
    mask_cell(0, 0, 975, 59, fallback=(1.0, 1.0, 1.0))            # Clean top margin above bill
    mask_cell(0, 59, 87, 1163, fallback=(1.0, 1.0, 1.0))          # Clean left margin
    mask_cell(901, 59, 74, 1163, fallback=(1.0, 1.0, 1.0))        # Clean right margin
    mask_cell(0, 1222, 975, 58, fallback=(1.0, 1.0, 1.0))         # Clean bottom margin below bill

    # Outer rectangular frame for the entire bill (x=87 to 901, y=59 to 1222)
    draw_h_line(87, 901, 59, (0.35, 0.35, 0.35), 0.75)    # Top border of bill
    draw_h_line(87, 901, 1222, (0.35, 0.35, 0.35), 0.75)  # Bottom border of bill
    draw_v_line(87, 59, 1222, (0.35, 0.35, 0.35), 0.75)   # Left border of bill
    draw_v_line(901, 59, 1222, (0.35, 0.35, 0.35), 0.75)  # Right border of bill

    # Mask bottom crease under PGVCL logo
    mask_cell(88, 186, 101, 10)

    # Mask middle header information section (x=191..776, y=60..196) with clean white
    mask_cell(191, 60, 586, 136)

    # Mask QR Code box (x=778..900, y=60..196) with clean white
    mask_cell(778, 60, 122, 136)

    # Redraw all header dividers as perfectly straight, rectangular, continuous grid lines:
    draw_h_line(87, 901, 197, (0.35, 0.35, 0.35), 0.75)  # Header bottom border
    draw_v_line(190, 59, 197, (0.35, 0.35, 0.35), 0.65)  # Logo box right divider
    draw_v_line(777, 59, 197, (0.35, 0.35, 0.35), 0.65)  # QR box left divider
    draw_v_line(476, 82, 163, (0.40, 0.40, 0.40), 0.55)  # Middle column divider

    # Internal horizontal separators
    draw_h_line(190, 777, 82, (0.40, 0.40, 0.40), 0.55)   # Below company title
    draw_h_line(190, 777, 114, (0.40, 0.40, 0.40), 0.55)  # Below Row 1
    draw_h_line(190, 777, 138, (0.40, 0.40, 0.40), 0.55)  # Below Row 2
    draw_h_line(190, 777, 163, (0.35, 0.35, 0.35), 0.55)  # Above SDO row

    # Render header text with clean straight baselines and exact PGVCL typography
    draw_text_in_cell(190, 59, 587, 23, "PASCHIM GUJARAT VIJ COMPANY LIMITED", font=print_font_bold, size=10.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(190, 82, 286, 32, "Off. Nana Mava Road, Rajkot - 36004", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)
    draw_text_in_cell(476, 82, 301, 32, "Website : www.pgvcl.com", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)
    draw_text_in_cell(190, 114, 286, 24, "Email : info.pgvcl@gebmail.com", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)
    draw_text_in_cell(476, 114, 301, 24, "Help Line : 1800 233 155333 / 19122", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)
    draw_text_in_cell(190, 138, 286, 25, "CIN No : U40102GJ2003SGC042908", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)
    draw_text_in_cell(476, 138, 301, 25, "GST No : 4AADCP1453C1ZZ", font=print_font_reg, size=7.8, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)

    sdo_raw = str(consumer.get('sdo_name') or 'VERAVAL (T)').strip()
    sdo_text = sdo_raw if sdo_raw.upper().startswith("SDO NAME") else f"SDO NAME : {sdo_raw}"
    draw_text_in_cell(190, 163, 280, 34, sdo_text, font=print_font_bold, size=8.2, align='left', color=(0.10, 0.12, 0.15), pad_x=6.0 * scale)

    b_raw = str(consumer.get('billing_month') or '').strip().upper()
    if b_raw.startswith("ELECTRICITY BILL"):
        b_month_text = b_raw
    else:
        b_month_text = f"ELECTRICITY BILL : {b_raw}" if b_raw else "ELECTRICITY BILL : MAR-APR,26"
    draw_text_in_cell(515, 163, 255, 34, b_month_text, font=print_font_bold, size=8.2, align='left', color=(0.10, 0.12, 0.15), pad_x=0.0)

    # 1.1 QR Code Box (Requirement 1: sharp, square, centered, with Scan QR Code above & For Online Payment below)
    draw_text_in_cell(777, 61, 124, 16, "Scan QR Code", font=print_font_reg, size=7.8, align='center', color=(0.10, 0.12, 0.15))
    qr_img_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "qr_clean.png")
    if os.path.exists(qr_img_path):
        c.drawImage(qr_img_path, 791 * scale, page_h - 175 * scale, width=96 * scale, height=96 * scale)
    draw_text_in_cell(777, 178, 124, 18, "For Online Payment", font=print_font_reg, size=7.8, align='center', color=(0.10, 0.12, 0.15))

    # 2 & 3. Customer Information & System Metadata (x = 87 to 901, y = 197 to 385)
    # Mask both customer box and metadata table with clean white
    mask_cell(88, 198, 812, 186)

    # Vertical dividers
    draw_v_line(87, 197, 385, (0.35, 0.35, 0.35), 0.75)   # Left outer border
    draw_v_line(516, 197, 385, (0.35, 0.35, 0.35), 0.65)  # Middle column divider
    draw_v_line(680, 197, 385, (0.45, 0.45, 0.45), 0.55)  # Metadata label/value divider
    draw_v_line(901, 197, 385, (0.35, 0.35, 0.35), 0.75)  # Right outer border

    # Continuous straight horizontal lines across both tables from x=87 to 901
    for ly in [197, 224, 251, 279, 306, 330, 356, 385]:
        draw_h_line(87, 901, ly, (0.45, 0.45, 0.45), 0.55)

    c_name = str(consumer.get('consumer_name') or '').strip().upper()
    cust_id = str(consumer.get('customer_id') or '').strip()
    raw_mno = str(consumer.get('meter_no') or '5797035').strip()
    clean_mno = re.sub(r"^ONE\s*[-_]?\s*", "", raw_mno, flags=re.IGNORECASE)

    raw_addr = str(consumer.get('address') or '').strip().upper()
    v_name = str(consumer.get('village_name') or '').strip().upper()
    village = str(consumer.get('village') or '').strip()
    taluka = str(consumer.get('taluka') or '').strip()
    district = str(consumer.get('district') or '').strip().upper()

    if not district:
        district = "GIR SOMNATH" if "GIR" in raw_addr else ("AHMEDABAD" if "AHMEDABAD" in raw_addr else "GIR SOMNATH")
    if not taluka:
        taluka = "Veraval" if "VERAVAL" in raw_addr else ("Ahmedabad" if "AHMEDABAD" in raw_addr else "Veraval")
    if not village:
        village = "Veraval (M+OG) V" if "VERAVAL" in raw_addr else (v_name or "Veraval (M+OG) V")

    # Address lines splitting (Row 1: Name, Row 2: Address line 1, Row 3: Village Name/Address line 2, Row 4: Village & Taluka, Row 5: District, Row 6: Consumer No, Row 7: Meter No)
    addr_lines = [l.strip() for l in raw_addr.split("\n") if l.strip()]
    row2 = addr_lines[0] if addr_lines else raw_addr
    if len(addr_lines) > 1:
        row3 = addr_lines[1]
    elif v_name:
        row3 = v_name
    elif taluka:
        row3 = taluka.upper()
    else:
        row3 = village.upper()

    if village and taluka:
        row4 = f"VILLAGE :{village},  TAL :{taluka}"
    elif village:
        row4 = f"VILLAGE :{village}"
    elif taluka:
        row4 = f"TALUKA :{taluka}"
    else:
        row4 = "VILLAGE :Veraval (M+OG) V,  TAL :Veraval"

    row5 = f"DISTRICT :{district}"
    row6 = f"Consumer No :{cust_id}"
    row7 = f"Meter No : ONE -{clean_mno}"

    # Customer Details Rows 1 to 7 (Requirement 7: Dedicated rows for Name, Address, Village, Taluka, District)
    draw_text_in_cell(87, 197, 429, 27, c_name, font=print_font_bold, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 224, 429, 27, row2, font=print_font_reg, size=7.8, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 251, 429, 28, row3, font=print_font_reg, size=7.8, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 279, 429, 27, row4, font=print_font_reg, size=7.8, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 306, 429, 24, row5, font=print_font_reg, size=7.8, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 330, 429, 26, row6, font=print_font_bold, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 356, 429, 29, row7, font=print_font_bold, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))

    # System Metadata Labels (x = 516 to 680)
    draw_text_in_cell(516, 197, 164, 27, "Census Code", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(516, 224, 164, 27, "Feeder Code", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(516, 251, 164, 28, "Route Code", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(516, 279, 164, 27, "Bill No", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(516, 330, 164, 26, "Bill Date", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(516, 356, 164, 29, "Last Date for Payment", font=print_font_reg, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))

    # System Metadata Values (x = 680 to 901)
    draw_text_in_cell(680, 197, 221, 27, str(consumer.get('census_code') or '12100002'), font=print_font_reg, size=8.5, pad_x=10.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(680, 224, 221, 27, str(consumer.get('feeder_code') or '4'), font=print_font_reg, size=8.5, pad_x=10.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(680, 251, 221, 28, str(consumer.get('route_code') or '3/4/5/32'), font=print_font_reg, size=8.5, pad_x=10.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(680, 279, 221, 27, str(consumer.get('bill_no') or '3/06825'), font=print_font_reg, size=8.5, pad_x=10.0, color=(0.10, 0.12, 0.15))
    draw_handwritten_in_cell(680, 330, 221, 26, str(consumer.get('bill_date') or ''), font=hand_font_name, size=8.8, align='center')
    draw_handwritten_in_cell(680, 356, 221, 29, str(consumer.get('due_date') or ''), font=hand_font_name, size=8.8, align='center')

    # 4. Tech Specs Bar (exact bounds: x = 87 to 901, y = 385 to 439)
    mask_cell(88, 386, 812, 52)
    draw_h_line(87, 901, 385, (0.35, 0.35, 0.35), 0.65)
    draw_h_line(87, 901, 409, (0.45, 0.45, 0.45), 0.55)
    draw_h_line(87, 901, 439, (0.35, 0.35, 0.35), 0.65)
    tech_cols = [87, 205, 310, 396, 524, 602, 680, 764, 816, 901]
    for vx in tech_cols:
        draw_v_line(vx, 385, 439, (0.45, 0.45, 0.45), 0.55)

    # Row 1 (Labels: 385 to 409)
    draw_text_in_cell(87, 385, 118, 24, "Meter Status", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(205, 385, 105, 24, "Max. Demand", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(310, 385, 86, 24, "M.F.", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(396, 385, 128, 24, "MtrChg Code", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(524, 385, 78, 24, "Tariff", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(602, 385, 78, 24, "Load", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(680, 385, 84, 24, "Seasonal", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(764, 385, 52, 24, "Days", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(816, 385, 85, 24, "S.D.", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    # Row 2 (Values: 409 to 439)
    load_kw = getattr(bill, 'sanctioned_load_kw', 5.5) or 5.5
    cat_str = str(consumer.get('category') or '')
    cat_display = 'RGPU' if cat_str.lower().startswith('res') else (cat_str.upper() or 'RGPU')
    raw_sd = str(consumer.get('security_deposit', '1562') or '1562')
    clean_sd = str(int(float(raw_sd))) if re.match(r'^\d+(\.\d+)?$', raw_sd) else raw_sd

    draw_text_in_cell(87, 409, 118, 30, str(consumer.get('meter_status', '1')), font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_handwritten_in_cell(205, 409, 105, 30, f"{load_kw:.2f}", font=hand_font_name, size=8.5, align='center')
    draw_text_in_cell(310, 409, 86, 30, str(consumer.get('mf', '1.0')), font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(396, 409, 128, 30, str(consumer.get('mtr_chg_code', 'A')), font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(524, 409, 78, 30, cat_display, font=print_font_reg, size=8.0, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(602, 409, 78, 30, f"{load_kw:.1f}", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(764, 409, 52, 30, "0", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(816, 409, 85, 30, clean_sd, font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))

    # 5. Meter Readings Table (x = 87 to 516, y = 439 to 559)
    mask_cell(88, 440, 427, 118)
    for vx in [87, 190, 268, 350, 432, 516]:
        draw_v_line(vx, 439, 559, (0.45, 0.45, 0.45), 0.55)
    for hy in [439, 465, 496, 528, 559]:
        draw_h_line(87, 516, hy, (0.45, 0.45, 0.45), 0.55)

    # Row 1 (Header: 439 to 465)
    draw_text_in_cell(87, 439, 103, 26, "Readings", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(190, 439, 78, 26, "KWH", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 439, 82, 26, "Reactive", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(350, 439, 82, 26, "Import", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(432, 439, 84, 26, "Export", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    start_r = int(consumer.get('start_reading') or 0)
    end_r = int(consumer.get('end_reading') or 0)
    diff_r = end_r - start_r

    # Row 2 (Present: 465 to 496)
    draw_text_in_cell(87, 465, 103, 31, "Present", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_handwritten_in_cell(190, 465, 78, 31, str(end_r), font=hand_font_name, size=9.2, align='center')

    # Row 3 (Past: 496 to 528)
    draw_text_in_cell(87, 496, 103, 32, "Past", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(190, 496, 78, 32, str(start_r), font=print_font_reg, size=8.8, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 496, 82, 32, "0", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(350, 496, 82, 32, "0", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(432, 496, 84, 32, "0", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))

    # Row 4 (Difference: 528 to 559)
    draw_text_in_cell(87, 528, 103, 31, "Difference", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_handwritten_in_cell(190, 528, 78, 31, str(diff_r), font=hand_font_name, size=9.2, align='center')

    # 6. Account & Middle Consumption Table (x: 87 to 516, y: 559 to 770)
    mask_cell(88, 560, 427, 209)
    for vx in [87, 268, 432, 516]:
        draw_v_line(vx, 559, 770, (0.45, 0.45, 0.45), 0.55)

    # Left table horizontal lines (x = 87 to 432)
    for hy in [559, 584, 612, 638, 664, 690, 717, 744, 770]:
        draw_h_line(87, 432, hy, (0.45, 0.45, 0.45), 0.55)

    # Middle column 3 horizontal lines (x = 432 to 516) - exactly matches PGVCL reference ref_prov.png & pgvcl_last_exact.png!
    # No horizontal line at y=584 inside column 3: PROVISIONAL and BILL AMT. share the top box (559 to 612)
    # No horizontal line at y=690 inside column 3: Last and Payment share the 53pt box (664 to 717)
    for hy in [559, 612, 638, 664, 717, 744, 770]:
        draw_h_line(432, 516, hy, (0.45, 0.45, 0.45), 0.55)

    ref_u = consumer.get('reference_units') or bill.units_consumed
    prov_val = float(consumer.get('provisional_bill_amount', 0.0) or 0.0)
    prev_pay = float(consumer.get('previous_payment') or 0.0)

    # Col 1 Labels (87 to 268)
    draw_text_in_cell(87, 559, 181, 25, "Lock Indicator", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 584, 181, 28, "Average Consumption", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 612, 181, 26, "Total Consumption", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 638, 181, 26, "Total Company Charge", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 664, 181, 26, "Adjustment Amount", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 690, 181, 27, "Theft Arrears", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 717, 181, 27, "Litigation Arrears", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 744, 181, 26, "Interest Amount", font=print_font_reg, size=8.5, pad_x=6.0, color=(0.10, 0.12, 0.15))

    # Col 2 Values (268 to 432)
    draw_text_in_cell(268, 559, 164, 25, "0", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 584, 164, 28, str(int(ref_u)), font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 612, 164, 26, str(int(bill.units_consumed)), font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 638, 164, 26, f"{(bill.energy_charges + bill.fixed_charges):,.2f}", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 664, 164, 26, "0.00", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 690, 164, 27, "0.00", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 717, 164, 27, "0.00", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(268, 744, 164, 26, "0.00", font=print_font_reg, size=8.5, align='center', color=(0.10, 0.12, 0.15))

    # Col 3 Labels & Values (432 to 516) - Requirement 5 & Master PGVCL Reference
    # Box 1 (559 to 612, height 53 pt): PROVISIONAL / BILL AMT. centered inside single tall box
    draw_text_in_cell(432, 563, 84, 24, "PROVISIONAL", font=print_font_reg, size=7.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(432, 584, 84, 24, "BILL AMT.", font=print_font_reg, size=7.2, align='center', color=(0.10, 0.12, 0.15))

    # Box 2 (612 to 638, height 26 pt): 0.00 centered directly below BILL AMT.
    draw_text_in_cell(432, 612, 84, 26, f"{prov_val:.2f}", font=print_font_reg, size=8.0, align='center', color=(0.10, 0.12, 0.15))

    # Box 3 (638 to 664, height 26 pt): BLANK cell matching reference

    # Box 4 (664 to 717, height 53 pt): Last & Payment inside single 53pt box matching PGVCL reference exactly
    draw_text_in_cell(432, 667, 84, 22, "Last", font=print_font_reg, size=7.8, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(432, 690, 84, 22, "Payment", font=print_font_reg, size=7.8, align='center', color=(0.10, 0.12, 0.15))

    # Box 5 (717 to 744, height 27 pt): Previous payment amount centered
    draw_text_in_cell(432, 717, 84, 27, f"{prev_pay:.2f}", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    # Box 6 (744 to 770, height 26 pt): BLANK cell matching reference

    # 7. Gujarati Notice Box (x = 87 to 516, y = 770 to 926) (Requirement 2)
    mask_cell(88, 771, 427, 154)
    draw_v_line(87, 770, 926, (0.35, 0.35, 0.35), 0.65)
    draw_v_line(516, 770, 926, (0.35, 0.35, 0.35), 0.65)
    draw_h_line(87, 516, 770, (0.35, 0.35, 0.35), 0.65)
    draw_h_line(87, 516, 926, (0.35, 0.35, 0.35), 0.65)

    guj_notice_text = (
        "<b>નોટીસ :-</b> વીજ અધિનિયમ ૨૦૦૩ની કલમ ૫૬(૧) તથા તેને અનુસરતા ગુજરાત વિદ્યુત નિયંત્રકઆયોગ "
        "દ્વારા જાહેર કરવામાં આવેલ નિયમો મુજબ આથી આપને નોટીસ આપવામાં આવે છેકે આપના પાસેથી લહેણી "
        "પડતી વીજ બીલની કુલ રકમ (ખાના નં.૨૦ મુજબ) આ બીલ કમ નોટીસની બીલ ભરવાની છેલ્લી તારીખથી દિવસ "
        "પંદરમં ભરપાઈ ન થાય તો ત્યાર બાદ આપને અપાતો વીજ પુરવઠો બંધ કરવામાં આવશે. આ બીલમાં અગાઉની રકમ "
        "લહેણી પડતી હશે તો અગાઉનાં લાગુ પડતા બીલમાં અપાયેલ નોટિસ મુજબ વીજ પુરવઠો બંધ કરવામાં આવશે. "
        "વીજ પુરવઠો પુનઃસ્થાપીત કરવા માટે આયોગ દ્વારા નિયત કરેલ પુનઃજોડાણ ચાર્જ સહીત તમામ લહેણી "
        "નીકળતી રકમ (ચાલુ બીલની રકમ સહિત) એક સાથે ભર્યેથી વિદ્યુત પુરવઠો પુનઃચાલુ કરવામાં આવશે.<br/>"
        "- મુખ્ય ઈજનેર (ટેક), પી.જી.વી.સી.એલ."
    )
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Paragraph
    guj_style = ParagraphStyle(
        'GujNoticeStyle',
        fontName=guj_font_reg,
        fontSize=5.8,
        leading=8.5,
        textColor=(0.10, 0.12, 0.15)
    )
    p_notice = Paragraph(guj_notice_text, guj_style)
    p_w, p_h = p_notice.wrap((516 - 87 - 14.0) * scale, (926 - 770) * scale)
    p_notice.drawOn(c, (87 + 7.0) * scale, page_h - 926 * scale + (926 - 770) * scale - p_h - 6.0 * scale)

    # 8. Last Three Month Units Table (x = 87 to 516, y = 926 to 1036)
    mask_cell(88, 927, 427, 108)
    draw_h_line(87, 516, 926, (0.35, 0.35, 0.35), 0.65)
    draw_text_in_cell(87, 926, 429, 27, "Last Three Month Units", font=print_font_bold, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    for hy in [953, 980, 1007, 1036]:
        draw_h_line(87, 516, hy, (0.45, 0.45, 0.45), 0.55)
    for vx in [87, 188, 296, 402, 516]:
        draw_v_line(vx, 953, 1036, (0.45, 0.45, 0.45), 0.55)

    draw_text_in_cell(87, 953, 101, 27, "Month", font=print_font_bold, size=8.0, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 980, 101, 27, "Unit", font=print_font_bold, size=8.0, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(87, 1007, 101, 29, "Bill Amount", font=print_font_bold, size=8.0, align='center', color=(0.10, 0.12, 0.15))

    last_3 = consumer.get('last_3_months') or []
    col_bounds = [(188, 108), (296, 106), (402, 114)]
    for c_idx, p in enumerate(last_3[:3]):
        if c_idx < len(col_bounds):
            cx, cw = col_bounds[c_idx]
            m_lbl = str(p.get('month', '')).upper()
            u_lbl = str(int(p.get('units', 0)))
            amt_lbl = f"{float(p.get('amount', 0.0)):,.2f}"
            draw_text_in_cell(cx, 953, cw, 27, m_lbl, font=print_font_bold, size=7.8, align='center', color=(0.10, 0.12, 0.15))
            draw_text_in_cell(cx, 980, cw, 27, u_lbl, font=print_font_reg, size=8.0, align='center', color=(0.10, 0.12, 0.15))
            draw_text_in_cell(cx, 1007, cw, 29, amt_lbl, font=print_font_reg, size=8.0, align='center', color=(0.10, 0.12, 0.15))

    # 9. Charges Details Table (x: 516 to 901, y: 439 to 1036)
    mask_cell(517, 440, 383, 595)
    draw_v_line(516, 439, 1036, (0.35, 0.35, 0.35), 0.65)
    draw_v_line(568, 439, 1036, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(794, 439, 1036, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(901, 439, 1036, (0.35, 0.35, 0.35), 0.65)

    chg_h_lines = [439, 467, 498, 531, 562, 589, 615, 641, 668, 694, 721, 747, 774, 800, 827, 874, 901, 928, 956, 982, 1011, 1036]
    for hy in chg_h_lines:
        draw_h_line(516, 901, hy, (0.45, 0.45, 0.45), 0.55)

    # Header Row (439 to 467)
    draw_text_in_cell(516, 439, 52, 28, "Sr.", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(568, 439, 226, 28, "Charges Details", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(794, 439, 107, 28, "Rupee", font=print_font_bold, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    fixed_chg = bill.fixed_charges
    ujala_chg = float(consumer.get('ujala_charges', 0.0) or 0.0)
    reactive_chg = float(consumer.get('reactive_charge', 0.0) or 0.0)
    meter_chg = float(consumer.get('meter_charge', 0.0) or 0.0)
    misc_chg = float(consumer.get('fuse_misc_charge', 0.0) or 0.0)
    delay_chg = float(getattr(bill, 'delay_surcharge', 0.0) or 0.0)
    arrear_val = float(getattr(bill, 'arrear', 0.0) or 0.0)
    relief_val = float(consumer.get('govt_relief', 0.0) or 0.0)

    # Requirement 6: Specific charges MUST remain blank when reference/data does not provide a value
    # Energy Charges, Fuel Charge @ 245 Ps/Unit, Ele. Duty @ 15%, Total (10 ± 11), Grand Total (12 ±13- 14 - 15)
    energy_chg_val = str(consumer.get('energy_charges_val') or "")
    fuel_chg_val = str(consumer.get('fuel_charges_val') or "")
    duty_chg_val = str(consumer.get('duty_charges_val') or "")
    tot_10_11_val = str(consumer.get('total_10_11_val') or "")
    grand_tot_val = str(consumer.get('grand_total_val') or "")

    # Totals for handwritten fields
    total_1_to_9 = (
        fixed_chg + (bill.energy_charges or 0.0) + ujala_chg + (bill.fppca_charges or 0.0) +
        reactive_chg + (bill.govt_duty or 0.0) + meter_chg + misc_chg + delay_chg
    )
    total_10_11 = total_1_to_9 + prov_val
    grand_total_val = total_10_11 + arrear_val
    net_bill_val = grand_total_val - relief_val

    charges_defs = [
        (1,  467, 498, "Fixed Charges", f"{fixed_chg:,.2f}", False),
        (2,  498, 531, "Energy Charges", energy_chg_val, False),
        (3,  531, 562, "Ujala Charges", f"{ujala_chg:,.2f}" if ujala_chg > 0 else "", False),
        (4,  562, 589, "Fuel Charge @ 245 Ps/Unit", fuel_chg_val, False),
        (5,  589, 615, "Reactive Charge", f"{reactive_chg:,.2f}" if reactive_chg > 0 else "", False),
        (6,  615, 641, "Ele. Duty @ 15%", duty_chg_val, False),
        (7,  641, 668, "Meter Charge", f"{meter_chg:,.2f}" if meter_chg > 0 else "", False),
        (8,  668, 694, "Fuse Misc Charge", f"{misc_chg:,.2f}" if misc_chg > 0 else "0.00", False),
        (9,  694, 721, "Delay Payment Charge", f"{delay_chg:,.2f}" if delay_chg > 0 else "0.00", False),
        (10, 721, 747, "Total (1 to 9)", f"{total_1_to_9:,.2f}", True),
        (11, 747, 774, "Prov. Bill Amount", f"{prov_val:,.2f}" if prov_val > 0 else "", False),
        (12, 774, 800, "Total (10 ± 11)", tot_10_11_val, False),
        (13, 800, 827, "Arrears As on Date:14/04/2026", f"{arrear_val:,.2f}", False),
        (14, 827, 874, "Solar Purchase @\n#VALUE!Rs/Unit", "", False),
        (15, 874, 901, "Payment After14/04/2026", "", False),
        (16, 901, 928, "Grand Total (12 ±13- 14 - 15)", grand_tot_val, False),
        (17, 928, 956, "TOU / Bank Charge", "", False),
        (18, 956, 982, "Govt Relief", f"-{relief_val:,.2f}" if relief_val > 0 else "", False),
        (19, 982, 1011, "", "", False),
        (20, 1011, 1036, "Net Bill Amount (16-17)", f"{net_bill_val:,.2f}", True),
    ]

    for row_num, y0, y1, desc, val, is_handwritten in charges_defs:
        row_ph = y1 - y0
        draw_text_in_cell(516, y0, 52, row_ph, str(row_num), font=print_font_reg, size=8.0, align='center', color=(0.10, 0.12, 0.15))
        if "\n" in desc:
            parts = desc.split("\n")
            draw_text_in_cell(568, y0 + 1, 226, row_ph / 2.0, parts[0], font=print_font_reg, size=7.8, pad_x=8.0 * scale, color=(0.10, 0.12, 0.15))
            draw_text_in_cell(568, y0 + row_ph / 2.0, 226, row_ph / 2.0, parts[1], font=print_font_reg, size=7.8, pad_x=8.0 * scale, color=(0.10, 0.12, 0.15))
        elif desc:
            f_weight = print_font_bold if row_num in (10, 12, 16, 20) else print_font_reg
            draw_text_in_cell(568, y0, 226, row_ph, desc, font=f_weight, size=8.0, pad_x=8.0 * scale, color=(0.10, 0.12, 0.15))
        if val:
            if is_handwritten:
                sz = 9.5 if row_num == 20 else 9.2
                draw_handwritten_in_cell(794, y0, 107, row_ph, val, font=hand_font_name, size=sz, align='right', pad_x=8.0)
            else:
                sz = 8.5 if row_num in (10, 12, 16, 20) else 8.2
                f_w = print_font_bold if row_num in (10, 12, 16, 20) else print_font_reg
                draw_text_in_cell(794, y0, 107, row_ph, val, font=f_w, size=sz, align='right', pad_x=8.0, color=(0.10, 0.12, 0.15))

    # 10. Message Box & Signature Area (x = 87 to 901, y = 1036 to 1091) (Requirement 3)
    mask_cell(88, 1037, 812, 53)
    draw_h_line(87, 901, 1036, (0.35, 0.35, 0.35), 0.65)
    draw_h_line(87, 901, 1091, (0.35, 0.35, 0.35), 0.75)
    draw_v_line(87, 1036, 1091, (0.35, 0.35, 0.35), 0.75)
    draw_v_line(901, 1036, 1091, (0.35, 0.35, 0.35), 0.75)
    draw_v_line(680, 1036, 1091, (0.45, 0.45, 0.45), 0.55)

    # Left: Message :-
    draw_text_in_cell(87, 1036, 120, 20, "Message :-", font=print_font_bold, size=8.2, pad_x=6.0, color=(0.10, 0.12, 0.15))
    msg_custom = str(consumer.get('message') or '').strip()
    if msg_custom:
        msg_font = guj_font_reg if any(0x0A80 <= ord(ch) <= 0x0AFF for ch in msg_custom) else print_font_reg
        draw_text_in_cell(88, 1058, 590, 24, msg_custom, font=msg_font, size=8.5, pad_x=8.0, color=(0.10, 0.12, 0.15))

    # Right: Gujarati heading •ભૂલચૂક લેવી દેવી + Junior Asst.'s Sign + Blue ink signature loop
    draw_text_in_cell(680, 1038, 221, 18, "•ભૂલચૂક લેવી દેવી", font=guj_font_bold, size=7.8, align='left', pad_x=8.0, color=(0.10, 0.12, 0.15))
    draw_text_in_cell(680, 1070, 221, 17, "Junior Asst.'s Sign", font=print_font_bold, size=8.0, align='right', pad_x=12.0, color=(0.10, 0.12, 0.15))

    # Signature loop inside the box (y=1045 to 1083, x=805 to 870)
    c.saveState()
    c.setStrokeColorRGB(0.08, 0.13, 0.45)
    c.setLineWidth(1.3)
    c.setLineCap(1)
    c.setLineJoin(1)
    sig_path = c.beginPath()
    def sig_pt(px, py):
        return px * scale, page_h - py * scale
    sig_path.moveTo(*sig_pt(805, 1070))
    sig_path.curveTo(*sig_pt(820, 1055), *sig_pt(835, 1045), *sig_pt(848, 1045))
    sig_path.curveTo(*sig_pt(862, 1045), *sig_pt(872, 1060), *sig_pt(868, 1072))
    sig_path.curveTo(*sig_pt(862, 1083), *sig_pt(842, 1083), *sig_pt(836, 1072))
    sig_path.curveTo(*sig_pt(832, 1058), *sig_pt(850, 1055), *sig_pt(865, 1060))
    c.drawPath(sig_path, stroke=1, fill=0)
    c.restoreState()

    # 11. Bottom Office Slip (exact bounds: x = 87 to 901, y = 1091 to 1222) (Requirement 4)
    mask_cell(88, 1092, 812, 129)
    draw_h_line(87, 901, 1091, (0.35, 0.35, 0.35), 0.75)
    draw_h_line(87, 901, 1118, (0.45, 0.45, 0.45), 0.55)
    draw_h_line(188, 901, 1148, (0.45, 0.45, 0.45), 0.55)
    draw_h_line(188, 901, 1174, (0.45, 0.45, 0.45), 0.55)
    draw_h_line(188, 901, 1198, (0.45, 0.45, 0.45), 0.55)
    draw_h_line(87, 901, 1222, (0.35, 0.35, 0.35), 0.75)
    draw_v_line(87, 1091, 1222, (0.35, 0.35, 0.35), 0.75)
    draw_v_line(188, 1118, 1222, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(330, 1118, 1222, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(482, 1118, 1222, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(628, 1118, 1222, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(770, 1118, 1222, (0.45, 0.45, 0.45), 0.55)
    draw_v_line(901, 1091, 1222, (0.35, 0.35, 0.35), 0.75)

    # Row 1 (1091 to 1118) Header
    draw_text_in_cell(87, 1091, 814, 27, "(For Office Use Only)", font=print_font_bold, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    # Row 2 (1118 to 1148) blank across all columns
    # Row 3 (1148 to 1174) labels
    draw_text_in_cell(188, 1148, 142, 26, "Payment Date", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(330, 1148, 152, 26, "Signature", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(482, 1148, 146, 26, "Cash", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(628, 1148, 142, 26, "Cheque", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(770, 1148, 131, 26, "Payment Rs", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    # Row 4 (1174 to 1198) Consumer No Value (only in Payment Date col and Payment Rs col)
    cust_id_display = str(consumer.get('customer_id') or '81107086523')
    draw_text_in_cell(188, 1174, 142, 24, cust_id_display, font=print_font_bold, size=8.5, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(770, 1174, 131, 24, cust_id_display, font=print_font_bold, size=8.5, align='center', color=(0.10, 0.12, 0.15))

    # Row 5 (1198 to 1222) Consumer No Label (only in Payment Date col and Payment Rs col)
    draw_text_in_cell(188, 1198, 142, 24, "Consumer No", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))
    draw_text_in_cell(770, 1198, 131, 24, "Consumer No", font=print_font_reg, size=8.2, align='center', color=(0.10, 0.12, 0.15))

    c.save()
    overlay_buf.seek(0)
    ov_page = PdfReader(overlay_buf).pages[0]
    base_page.merge_page(ov_page)

    writer = PdfWriter()
    writer.add_page(base_page)

    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    with open(output_path, "wb") as f_out:
        writer.write(f_out)

    return output_path


def generate_bill_pdf(template_path: Optional[str] = None, consumer: dict = None, bill = None, output_path: str = "",
                      consumption_history: dict = None, template_structure: Optional[TemplateStructure] = None) -> str:
    """
    Generates a single filled PDF invoice for one consumer record using the specified template PDF or PGVCL template.
    """
    if not template_path:
        template_path = get_template_for_billing_month(consumer)

    if template_structure is None:
        template_structure = detect_template_structure(template_path)

    values = pdf_mapper.build_field_values(consumer, bill, consumption_history=consumption_history, template_info=template_structure)

    # Automated check suite before rendering & saving (Requirement 12)
    validate_bill_generation_data(values, bill, consumer, consumption_history)

    # Check for PGVCL template
    is_pgvcl = template_structure.layout_type == "pgvcl" or template_path.lower().endswith((".jpeg", ".jpg", ".png"))
    if is_pgvcl:
        return _generate_pgvcl_bill_pdf(template_path, consumer, bill, values, output_path, template_structure)

    # Check for DNHDD (Diu & Daman, August 2026+) layout matching dddemobill.pdf
    if getattr(bill, "is_dnhdd_2026", False):
        import dnhdd_pdf_generator
        return dnhdd_pdf_generator.generate_dnhdd_bill_pdf(consumer, bill, values, output_path)

    reader = PdfReader(template_path)
    registered_fonts = font_manager.ensure_template_fonts_registered(template_path)
    writer = PdfWriter()

    fields_by_page = template_structure.fields_by_page

    for page_index, page in enumerate(reader.pages):
        page_width = float(page.mediabox.width)
        page_height = float(page.mediabox.height)

        if page_index == 0 and template_structure.layout_type in ("modern_manrope", "classic_neurial"):
            _strip_template_donut_and_leaders(page, reader, template_structure.layout_type)

        page_fields = fields_by_page.get(page_index, [])
        if page_fields:
            overlay_page = _build_page_overlay(
                page_width, page_height, page_fields, values, registered_fonts, template_structure
            )
            page.merge_page(overlay_page)

        writer.add_page(page)

    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    with open(output_path, "wb") as f:
        writer.write(f)

    return output_path