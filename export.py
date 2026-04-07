"""
Export van WerkdagData naar PDF (via ReportLab) en Excel (via openpyxl).
"""
from pathlib import Path
from typing import List

from ritten_logica import WerkdagData, RitRegel

# ── Type-labels Nederlands ──────────────────────────────────────────────────
_LABELS = {
    "START_DAG":      "Start dag",
    "VERTREK":        "Vertrek",
    "TRANSPORT":      "Transport rit",
    "STOP_RIT":       "Stop",
    "NAAR_WERF":      "Rijden naar werf",
    "WERKEN":         "Werken",
    "AANKOMST_WERF":  "Aankomst werf",
    "VERTREK_WERF":   "Vertrek werf",
    "STOP_WERKDAG":   "Einde werkdag",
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
    )
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT

    doc = SimpleDocTemplate(
        pad,
        pagesize=A4,
        rightMargin=15 * mm,
        leftMargin=15 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
    )
    styles = getSampleStyleSheet()
    titel_stijl = ParagraphStyle("Titel", fontSize=20, fontName="Helvetica-Bold", alignment=TA_CENTER, spaceAfter=4)
    sub_stijl   = ParagraphStyle("Sub",   fontSize=13, fontName="Helvetica",      alignment=TA_CENTER, spaceAfter=8)
    info_stijl  = ParagraphStyle("Info",  fontSize=10, fontName="Helvetica",      alignment=TA_LEFT,   spaceAfter=3)

    story = []

    for idx, wd in enumerate(werkdagen):
        if idx > 0:
            story.append(PageBreak())

        story.append(Paragraph(wd.persoon, titel_stijl))
        story.append(Paragraph(wd.datum, sub_stijl))
        story.append(Paragraph(f"<b>Wagen:</b> {wd.wagen}", info_stijl))
        story.append(Paragraph(
            f"<b>Start uur:</b> {wd.start_uur.strftime('%H:%M')}",
            info_stijl,
        ))
        story.append(Spacer(1, 6 * mm))

        # Tabel
        headers = ["Type", "Tijd", "KM-stand", "Straat", "Gemeente", "Bestuurder"]
        data = [headers]
        for r in wd.regels:
            data.append([
                _label(r.type),
                r.tijd.strftime("%H:%M"),
                f"{r.km_stand:.1f}",
                r.straat,
                r.gemeente,
                r.bestuurder,
            ])

        col_w = [32*mm, 13*mm, 18*mm, 52*mm, 35*mm, 28*mm]
        tbl = Table(data, colWidths=col_w, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND",  (0, 0), (-1, 0),  colors.HexColor("#1a3b5c")),
            ("TEXTCOLOR",   (0, 0), (-1, 0),  colors.white),
            ("FONTNAME",    (0, 0), (-1, 0),  "Helvetica-Bold"),
            ("FONTSIZE",    (0, 0), (-1, 0),  9),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#e8f0fa")]),
            ("FONTSIZE",    (0, 1), (-1, -1), 8),
            ("GRID",        (0, 0), (-1, -1), 0.4, colors.HexColor("#aaaaaa")),
            ("VALIGN",      (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING",  (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]))

        # Kleur per type
        type_kleuren = {
            "NAAR_WERF":     colors.HexColor("#fff3cd"),
            "WERKEN":        colors.HexColor("#d4edda"),
            "STOP_WERKDAG":  colors.HexColor("#f8d7da"),
            "VERTREK_WERF":  colors.HexColor("#cce5ff"),
        }
        for row_idx, r in enumerate(wd.regels, start=1):
            kleur = type_kleuren.get(r.type)
            if kleur:
                tbl.setStyle(TableStyle([("BACKGROUND", (0, row_idx), (-1, row_idx), kleur)]))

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
    wb.remove(wb.active)  # verwijder lege standaard sheet

    thin = Side(style="thin", color="AAAAAA")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    type_fill = {
        "NAAR_WERF":    PatternFill("solid", fgColor="FFF3CD"),
        "WERKEN":       PatternFill("solid", fgColor="D4EDDA"),
        "STOP_WERKDAG": PatternFill("solid", fgColor="F8D7DA"),
        "VERTREK_WERF": PatternFill("solid", fgColor="CCE5FF"),
    }
    header_fill = PatternFill("solid", fgColor="1A3B5C")
    header_font = Font(bold=True, color="FFFFFF", size=10)

    for wd in werkdagen:
        sheet_naam = f"{wd.persoon[:20]} {wd.datum.replace('/', '-')}"[:31]
        ws = wb.create_sheet(title=sheet_naam)

        # Titel
        ws.merge_cells("A1:F1")
        ws["A1"] = wd.persoon
        ws["A1"].font = Font(bold=True, size=18)
        ws["A1"].alignment = Alignment(horizontal="center")

        ws.merge_cells("A2:F2")
        ws["A2"] = wd.datum
        ws["A2"].font = Font(size=13)
        ws["A2"].alignment = Alignment(horizontal="center")

        ws["A3"] = "Wagen:"
        ws["B3"] = wd.wagen
        ws["A4"] = "Start uur:"
        ws["B4"] = wd.start_uur.strftime("%H:%M")

        # Headers
        headers = ["Type", "Tijd", "KM-stand", "Straat", "Gemeente", "Bestuurder"]
        for col, h in enumerate(headers, 1):
            cell = ws.cell(row=6, column=col, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center")
            cell.border = border

        # Data
        for row_idx, r in enumerate(wd.regels, start=7):
            waarden = [
                _label(r.type),
                r.tijd.strftime("%H:%M"),
                round(r.km_stand, 1),
                r.straat,
                r.gemeente,
                r.bestuurder,
            ]
            fill = type_fill.get(r.type)
            for col, val in enumerate(waarden, 1):
                cell = ws.cell(row=row_idx, column=col, value=val)
                cell.border = border
                cell.alignment = Alignment(horizontal="left", wrap_text=True)
                if fill:
                    cell.fill = fill

        # Kolombreedte
        breedtes = [22, 8, 10, 35, 22, 20]
        for col, breedte in enumerate(breedtes, 1):
            ws.column_dimensions[get_column_letter(col)].width = breedte

    wb.save(pad)
