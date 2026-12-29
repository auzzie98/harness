"""Word report components and Pandoc reference document builder."""

import argparse
from pathlib import Path

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

INK = "18334B"
TEAL = "006B67"
MIST = "E6F4F1"


def header_footer(doc, label):
    section = doc.sections[-1]
    section.header.paragraphs[0].text = label
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.text = "Page "
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), "PAGE")
    footer._p.append(field)


def new_report(label=""):
    doc = Document()
    section = doc.sections[0]
    section.left_margin = section.right_margin = Inches(1)
    for name in ("Author", "Date", "First Paragraph", "Compact"):
        style = doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = doc.styles["Normal"]
    doc.styles["Compact"].paragraph_format.space_after = Pt(3)
    table = doc.styles.add_style("Table", WD_STYLE_TYPE.TABLE)
    table.base_style = doc.styles["Light Shading Accent 1"]
    for name, size, color in [
        ("Author", 12, TEAL), ("Date", 10, INK),
        ("Normal", 11, INK), ("Title", 30, INK), ("Subtitle", 14, TEAL),
        ("Heading 1", 20, INK), ("Heading 2", 15, TEAL), ("Heading 3", 12, INK),
        ("Header", 9, TEAL), ("Footer", 9, INK),
    ]:
        style = doc.styles[name]
        style.font.name = "Calibri"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string(color)
        if name.startswith("Heading"):
            style.font.bold = True
            style.paragraph_format.space_before = Pt(16)
            style.paragraph_format.space_after = Pt(6)
    normal = doc.styles["Normal"].paragraph_format
    normal.line_spacing = 1.15
    normal.space_after = Pt(7)
    header_footer(doc, label)
    return doc


def heading(doc, text, level=1):
    return doc.add_heading(text, level)


def _shade(cell, color):
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), color)
    cell._tc.get_or_add_tcPr().append(shading)


def callout(doc, title, text):
    box = doc.add_table(rows=1, cols=1)
    cell = box.cell(0, 0)
    _shade(cell, MIST)
    paragraph = cell.paragraphs[0]
    paragraph.paragraph_format.space_before = Pt(7)
    label = paragraph.add_run(title + "\n")
    label.bold = True
    label.font.color.rgb = RGBColor.from_string(TEAL)
    paragraph.add_run(text)
    return box


def styled_table(doc, headers, rows):
    table = doc.add_table(rows=1, cols=len(headers))
    first = table.rows[0]
    first._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for cell, title in zip(first.cells, headers):
        _shade(cell, INK)
        run = cell.paragraphs[0].add_run(str(title))
        run.bold = True
        run.font.color.rgb = RGBColor.from_string("FFFFFF")
    for index, values in enumerate(rows):
        if len(values) != len(headers):
            raise ValueError("Row width must match the header count")
        for cell, value in zip(table.add_row().cells, values):
            cell.text = str(value)
            if index % 2 == 0:
                _shade(cell, "F0F5F8")
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a styled Pandoc reference DOCX")
    parser.add_argument("output", nargs="?", type=Path,
                        default=Path(__file__).with_name("reference.docx"))
    args = parser.parse_args()
    new_report().save(args.output)
