"""
Export van WerkdagData naar PDF (via ReportLab) en Excel (via openpyxl).
"""
from pathlib import Path
from typing import List

from ritten_logica import WerkdagData, RitRegel, rit_secties

# ── Type-labels Nederlands ──────────────────────────────────────────────────
_LABELS = {
    "START_DAG":           "Start dag",
    "VERTREK":             "Vertrek",
    "MOTOR_UIT":           "Motor uit",
    "AANKOMST_WERF":       "Aankomst werf",
    "WERF_VERPLAATSING":   "Verplaatsing",
    "VERTREK_WERF":        "Vertrek werf",
    "WISSEL_VOERTUIG":     "Voertuigwissel",
    "STOP_WERKDAG":        "Einde werkdag",
}

def _label(type_: str) -> str:
    return _LABELS.get(type_, type_)


# ════════════════════════════════════════════════════════════════════════════
# PDF
# ════════════════════════════════════════════════════════════════════════════
def exporteer_pdf(werkdagen: List[WerkdagData], pad: str):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak,
        Image as RLImage,
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT

    doc = SimpleDocTemplate(
        pad,
        pagesize=A4,
        rightMargin=15 * mm,
        leftMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
    )
    styles = getSampleStyleSheet()
    titel_stijl     = ParagraphStyle("Titel",  fontSize=20, fontName="Helvetica-Bold", alignment=TA_LEFT,  spaceAfter=2)
    sub_stijl       = ParagraphStyle("Sub",    fontSize=13, fontName="Helvetica",      alignment=TA_LEFT,  spaceAfter=4)
    info_stijl      = ParagraphStyle("Info",   fontSize=10, fontName="Helvetica",      alignment=TA_LEFT,  spaceAfter=3)
    logo_pad        = str(Path(__file__).parent / "logo.png")
    beschikb_br     = A4[0] - 30 * mm   # 180 mm
    logo_br         = 45 * mm

    type_kleuren = {
        "START_DAG":          colors.HexColor("#e0e0e0"),
        "VERTREK":            colors.HexColor("#cce5ff"),
        "AANKOMST_WERF":      colors.HexColor("#d4edda"),
        "WERF_VERPLAATSING":  colors.HexColor("#b8dfc6"),
        "VERTREK_WERF":       colors.HexColor("#fff3cd"),
        "WISSEL_VOERTUIG":    colors.HexColor("#e8d5f5"),
        "STOP_WERKDAG":       colors.HexColor("#f8d7da"),
    }

    story = []

    for idx, wd in enumerate(werkdagen):
        if idx > 0:
            story.append(PageBreak())

        # Header: naam + datum links, logo rechts
        logo_img = RLImage(logo_pad, width=logo_br, height=15 * mm, kind="proportional")
        hdr_tbl = Table(
            [[
                [Paragraph(wd.persoon, titel_stijl), Spacer(1, 2 * mm), Paragraph(wd.datum, sub_stijl)],
                logo_img,
            ]],
            colWidths=[beschikb_br - logo_br, logo_br],
        )
        hdr_tbl.setStyle(TableStyle([
            ("VALIGN",  (0, 0), (-1, -1), "MIDDLE"),
            ("ALIGN",   (1, 0), (1, 0),   "RIGHT"),
            ("LEFTPADDING",  (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ]))
        story.append(hdr_tbl)
        story.append(Spacer(1, 3 * mm))

        # Secties bepalen
        secties = rit_secties(wd.regels)
        werkplaatsen = list(dict.fromkeys(t.replace("Werken in ", "") for t, _ in secties if t.startswith("Werken in ")))
        werken_str = ", ".join(werkplaatsen) if werkplaatsen else "–"

        eind_uur = wd.regels[-1].tijd.strftime("%H:%M") if wd.regels else "–"
        story.append(Paragraph(
            f"<b>Gewerkt van:</b> {wd.start_uur.strftime('%H:%M')} – {eind_uur}"  
            f"&nbsp;&nbsp;&nbsp;&nbsp;<b>Werken in:</b> {werken_str}",
            info_stijl,
        ))
        story.append(Spacer(1, 4 * mm))

        # Tabel opbouwen met sectie-titelrijen
        headers = ["Type", "Tijd", "KM-stand", "Voertuig", "Straat", "Gemeente"]
        col_w = [28*mm, 13*mm, 18*mm, 45*mm, 45*mm, 30*mm]

        data = [headers]
        row_styles = []
        current_row = 1

        for titel, bloc in secties:
            # Sectie-titelrij (overspant alle kolommen)
            data.append([titel, "", "", "", "", ""])
            row_styles += [
                ("SPAN",       (0, current_row), (5, current_row)),
                ("BACKGROUND", (0, current_row), (-1, current_row), colors.HexColor("#1a3b5c")),
                ("TEXTCOLOR",  (0, current_row), (-1, current_row), colors.white),
                ("FONTNAME",   (0, current_row), (-1, current_row), "Helvetica-Bold"),
                ("FONTSIZE",   (0, current_row), (-1, current_row), 8),
            ]
            current_row += 1

            for r in bloc:
                data.append([
                    _label(r.type),
                    r.tijd.strftime("%H:%M"),
                    f"{r.km_stand:.1f}",
                    r.wagen,
                    r.straat,
                    r.gemeente,
                ])
                kleur = type_kleuren.get(r.type)
                if kleur:
                    row_styles.append(
                        ("BACKGROUND", (0, current_row), (-1, current_row), kleur)
                    )
                current_row += 1

        tbl = Table(data, colWidths=col_w, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND",    (0, 0), (-1, 0),  colors.HexColor("#1a3b5c")),
            ("TEXTCOLOR",     (0, 0), (-1, 0),  colors.white),
            ("FONTNAME",      (0, 0), (-1, 0),  "Helvetica-Bold"),
            ("FONTSIZE",      (0, 0), (-1, 0),  9),
            ("FONTSIZE",      (0, 1), (-1, -1), 8),
            ("GRID",          (0, 0), (-1, -1), 0.4, colors.HexColor("#aaaaaa")),
            ("VALIGN",        (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING",    (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ] + row_styles))

        story.append(tbl)

    doc.build(story)


# ════════════════════════════════════════════════════════════════════════════
# Excel
# ════════════════════════════════════════════════════════════════════════════
def exporteer_excel(werkdagen: List[WerkdagData], pad: str):
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    thin = Side(style="thin", color="AAAAAA")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    type_fill = {
        "START_DAG":          PatternFill("solid", fgColor="E0E0E0"),
        "VERTREK":            PatternFill("solid", fgColor="CCE5FF"),
        "MOTOR_UIT":          PatternFill("solid", fgColor="FFEEBA"),
        "AANKOMST_WERF":      PatternFill("solid", fgColor="D4EDDA"),
        "WERF_VERPLAATSING":  PatternFill("solid", fgColor="B8DFC6"),
        "VERTREK_WERF":       PatternFill("solid", fgColor="FFF3CD"),
        "WISSEL_VOERTUIG":    PatternFill("solid", fgColor="E8D5F5"),
        "STOP_WERKDAG":       PatternFill("solid", fgColor="F8D7DA"),
    }
    header_fill = PatternFill("solid", fgColor="1A3B5C")
    header_font = Font(bold=True, color="FFFFFF", size=10)

    for wd in werkdagen:
        sheet_naam = f"{wd.persoon[:20]} {wd.datum.replace('/', '-')}"[:31]
        ws = wb.create_sheet(title=sheet_naam)

        secties = rit_secties(wd.regels)
        werkplaatsen = list(dict.fromkeys(t.replace("Werken in ", "") for t, _ in secties if t.startswith("Werken in ")))
        werken_str = ", ".join(werkplaatsen) if werkplaatsen else "–"
        eind_uur = wd.regels[-1].tijd.strftime("%H:%M") if wd.regels else "–"

        ws.merge_cells("A1:E1")
        ws["A1"] = wd.persoon
        ws["A1"].font = Font(bold=True, size=18)
        ws["A1"].alignment = Alignment(horizontal="center")

        ws.merge_cells("A2:E2")
        ws["A2"] = wd.datum
        ws["A2"].font = Font(size=13)
        ws["A2"].alignment = Alignment(horizontal="center")

        # Logo rechts boven (kolom G, rij 1)
        from openpyxl.drawing.image import Image as XLImage
        logo_pad = str(Path(__file__).parent / "logo.png")
        xl_logo = XLImage(logo_pad)
        xl_logo.width  = 130
        xl_logo.height = 50
        xl_logo.anchor = "G1"
        ws.add_image(xl_logo)

        ws.merge_cells("A3:F3")
        ws["A3"] = f"Gewerkt van: {wd.start_uur.strftime('%H:%M')} – {eind_uur}    Werken in: {werken_str}"
        ws["A3"].font = Font(size=10)
        ws["A3"].alignment = Alignment(horizontal="left")

        headers = ["Type", "Tijd", "KM-stand", "Voertuig", "Straat", "Gemeente"]
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=5, column=col, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
            cell.border = border

        section_fill = PatternFill("solid", fgColor="1A3B5C")
        section_font = Font(bold=True, color="FFFFFF", size=9)
        current_row = 6
        for titel, bloc in secties:
            ws.merge_cells(f"A{current_row}:F{current_row}")
            cell = ws.cell(row=current_row, column=1, value=titel)
            cell.font = section_font
            cell.fill = section_fill
            cell.alignment = Alignment(horizontal="left")
            current_row += 1

            for r in bloc:
                waarden = [
                    _label(r.type),
                    r.tijd.strftime("%H:%M"),
                    round(r.km_stand, 1),
                    r.wagen,
                    r.straat,
                    r.gemeente,
                ]
                fill = type_fill.get(r.type)
                for col, val in enumerate(waarden, 1):
                    cell = ws.cell(row=current_row, column=col, value=val)
                    cell.border = border
                    cell.alignment = Alignment(horizontal="left", wrap_text=True)
                    if fill:
                        cell.fill = fill
                current_row += 1

        for col_cells in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col_cells[0].column)
            for cell in col_cells:
                if cell.value is not None:
                    lengte = len(str(cell.value))
                    if lengte > max_len:
                        max_len = lengte
            ws.column_dimensions[col_letter].width = max_len + 2

    wb.save(pad)
