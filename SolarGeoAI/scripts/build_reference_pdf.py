"""Render docs/TECHNICAL_REFERENCE.md to docs/TECHNICAL_REFERENCE.pdf with reportlab.

Local only: no content leaves the machine. Supports the Markdown subset used in the
reference: #/##/### headings, paragraphs, bullet lists, pipe tables, fenced code,
**bold**, *italic* and `code` spans.

    python scripts/build_reference_pdf.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    ListFlowable, ListItem, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
    Spacer, Table, TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "docs" / "TECHNICAL_REFERENCE.md"
OUT = ROOT / "docs" / "TECHNICAL_REFERENCE.pdf"

NAVY = colors.HexColor("#0f1b2d")
AMBER = colors.HexColor("#b7791f")

ss = getSampleStyleSheet()
BODY = ParagraphStyle("body", parent=ss["BodyText"], fontName="Helvetica", fontSize=9.2, leading=12.8, spaceAfter=5)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=8, leading=10, spaceAfter=0)
CELLH = ParagraphStyle("cellh", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)
H1 = ParagraphStyle("h1", parent=ss["Title"], fontName="Helvetica-Bold", fontSize=22, textColor=NAVY, spaceAfter=6, alignment=0)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=13.5, textColor=NAVY, spaceBefore=12, spaceAfter=5)
H3 = ParagraphStyle("h3", parent=ss["Heading3"], fontName="Helvetica-Bold", fontSize=10.5, textColor=AMBER, spaceBefore=8, spaceAfter=3)
CODE = ParagraphStyle("code", fontName="Courier", fontSize=7.6, leading=9.6, backColor=colors.HexColor("#f1f3f5"), borderPadding=4, spaceAfter=6)


def inline(text: str) -> str:
    t = escape(text)
    t = re.sub(r"`([^`]+)`", r'<font face="Courier" size="8">\1</font>', t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", t)
    return t


def table(rows: list[list[str]], width: float):
    ncol = len(rows[0])
    data = [[Paragraph(inline(c), CELLH if i == 0 else CELL) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[width / ncol] * ncol, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), NAVY),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#c4cad3")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f6f8fa")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
    ]))
    return t


def build() -> Path:
    lines = SRC.read_text(encoding="utf-8").splitlines()
    doc = SimpleDocTemplate(str(OUT), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm,
                            title="SolarGeoAI Technical Reference", author="SolarGeoAI")
    width = A4[0] - 36 * mm
    story: list = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            j = i + 1
            block = []
            while j < len(lines) and not lines[j].startswith("```"):
                block.append(lines[j]); j += 1
            story.append(Preformatted("\n".join(block), CODE))
            i = j + 1
        elif ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            story += [table(rows, width), Spacer(1, 6)]
        elif ln.startswith("### "):
            story.append(Paragraph(inline(ln[4:]), H3)); i += 1
        elif ln.startswith("## "):
            story.append(Paragraph(inline(ln[3:]), H2)); i += 1
        elif ln.startswith("# "):
            story.append(Paragraph(inline(ln[2:]), H1)); i += 1
        elif re.match(r"^\s*[*-] ", ln):
            items = []
            while i < len(lines) and re.match(r"^\s*[*-] ", lines[i]):
                items.append(ListItem(Paragraph(inline(re.sub(r"^\s*[*-] ", "", lines[i])), BODY)))
                i += 1
            story.append(ListFlowable(items, bulletType="bullet", leftIndent=12, bulletFontSize=7))
        elif ln.strip() == "":
            i += 1
        else:
            para = [ln]
            i += 1
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||```|\s*[*-] )", lines[i]):
                para.append(lines[i]); i += 1
            story.append(Paragraph(inline(" ".join(para)), BODY))

    def footer(canvas, d):
        canvas.saveState()
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.grey)
        canvas.drawString(18 * mm, 9 * mm, "SolarGeoAI Technical Reference")
        canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, f"Page {d.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return OUT


if __name__ == "__main__":
    out = build()
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB)")
    sys.exit(0)
