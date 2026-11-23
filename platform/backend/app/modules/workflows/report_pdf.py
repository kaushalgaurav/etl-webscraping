"""A plain PDF from titled sections of paragraphs and tables.

Generic: the workflow type decides what the sections say. Text is escaped,
because reportlab reads `<` and `&` in a Paragraph as markup.
"""
import io
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


@dataclass
class ReportTable:
    headers: list[str]
    rows: list[list[str]]


@dataclass
class ReportSection:
    title: str
    paragraphs: list[str] = field(default_factory=list)
    tables: list[ReportTable] = field(default_factory=list)


TABLE_STYLE = TableStyle([
    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2d3748")),
    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
    ("FONTSIZE", (0, 0), (-1, -1), 8),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
])


def build_pdf(title: str, subtitle: str, sections: list[ReportSection]) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=0.75 * inch,
                            bottomMargin=0.75 * inch, title=title)
    styles = getSampleStyleSheet()
    cell = styles["BodyText"].clone("cell", fontSize=8, leading=10)
    story = [Paragraph(escape(title), styles["Title"]),
             Paragraph(escape(subtitle), styles["Normal"]), Spacer(1, 0.2 * inch)]
    for section in sections:
        story.append(Paragraph(escape(section.title), styles["Heading2"]))
        for text in section.paragraphs:
            story.append(Paragraph(escape(text), styles["BodyText"]))
            story.append(Spacer(1, 0.05 * inch))
        for table in section.tables:
            data = [[Paragraph(escape(str(h)), cell) for h in table.headers]]
            data += [[Paragraph(escape(str(c)), cell) for c in row] for row in table.rows]
            flowable = Table(data, repeatRows=1, hAlign="LEFT")
            flowable.setStyle(TABLE_STYLE)
            story += [Spacer(1, 0.05 * inch), flowable, Spacer(1, 0.1 * inch)]
        story.append(Spacer(1, 0.1 * inch))
    doc.build(story)
    return buffer.getvalue()
