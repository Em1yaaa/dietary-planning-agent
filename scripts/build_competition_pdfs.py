"""Render submission PDFs with reportlab, inspect them with pypdf and pdftoppm."""
from __future__ import annotations

import html
import re
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/pdf"
TMP = ROOT / "tmp/pdfs"


def render(source: Path, name: str):
    OUT.mkdir(parents=True, exist_ok=True)
    pdfmetrics.registerFont(TTFont("Chinese", "C:/Windows/Fonts/simhei.ttf"))
    pdfmetrics.registerFont(TTFont("Mono", "C:/Windows/Fonts/consola.ttf"))
    base = {"fontName": "Chinese", "wordWrap": "CJK", "alignment": TA_LEFT, "textColor": colors.HexColor("#20342e")}
    body = ParagraphStyle("body", fontSize=10, leading=14.2, spaceAfter=4, **base)
    heading = ParagraphStyle("heading", fontSize=15, leading=21, spaceBefore=12, spaceAfter=8, keepWithNext=True, **base)
    title = ParagraphStyle("title", fontSize=24, leading=34, spaceAfter=17, **base)
    code = ParagraphStyle("code", fontSize=8.2, leading=12, spaceAfter=1, **base)
    cell = ParagraphStyle("cell", fontSize=8.5, leading=13, **base)
    story = []
    lines = source.read_text(encoding="utf-8").splitlines()
    inside_code = False
    code_block = []
    index = 0

    def clean(text):
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        return html.escape(text.replace("`", "").replace("**", ""))

    while index < len(lines):
        line = lines[index]
        index += 1
        if line.startswith("```"):
            inside_code = not inside_code
            if inside_code:
                code_block = [Spacer(1, 7)]
                for previous in reversed(story):
                    if isinstance(previous, Paragraph):
                        previous.keepWithNext = True
                        break
                    previous.keepWithNext = True
            else:
                story.append(KeepTogether([*code_block, Spacer(1, 7)]))
        elif inside_code:
            # CJK-aware wrapping through Paragraph avoids clipping long JSON/URLs.
            escaped = html.escape(line).replace(" ", "&#160;")
            code_block.append(Paragraph(escaped or "&#160;", code))
        elif line.startswith("# "):
            story.append(Spacer(1, 18))
            story.append(Paragraph(clean(line[2:]), title))
        elif line.startswith("## "):
            story.append(Paragraph(clean(line[3:]), heading))
        elif line.startswith("| "):
            rows = [line]
            while index < len(lines) and lines[index].startswith("|"):
                rows.append(lines[index])
                index += 1
            values = [[Paragraph(clean(value.strip()), cell) for value in row.strip("|").split("|")]
                      for row in rows if not re.match(r"^\|[\s:|\-]+\|$", row)]
            columns = len(values[0])
            widths = [110, 145, 236] if columns == 3 else [130, 361]
            table = Table(values, colWidths=widths, repeatRows=1, hAlign="LEFT", splitByRow=0)
            table.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e0eee7")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f5f7f6")]),
                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9), ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, 0), .7, colors.HexColor("#97b7a7")),
            ]))
            previous_index = len(story) - 1
            while previous_index >= 0 and isinstance(story[previous_index], Spacer):
                previous_index -= 1
            if previous_index >= 0 and isinstance(story[previous_index], Paragraph) and story[previous_index].style is heading:
                group = story[previous_index:]
                del story[previous_index:]
                story.append(KeepTogether([*group, table]))
            else:
                story.append(table)
            story.append(Spacer(1, 10))
        elif line.strip():
            story.append(Paragraph(clean(line), body))
        else:
            spacer = Spacer(1, 3)
            if story and story[-1].getKeepWithNext():
                spacer.keepWithNext = True
            story.append(spacer)
    def footer(canvas, doc):
        canvas.setFont("Chinese", 8)
        canvas.setFillColor(colors.HexColor("#62776f"))
        canvas.drawString(52, 30, "方太家庭膳食智能决策 Agent  |  接口协议 2026-10-08   文档修订 2026-11-29")
        canvas.drawRightString(A4[0] - 52, 30, f"{doc.page}")
        canvas.setStrokeColor(colors.HexColor("#d0dcd6"))
        canvas.line(52, 43, A4[0] - 52, 43)

    target = OUT / name
    document = SimpleDocTemplate(str(target), pagesize=A4, leftMargin=52, rightMargin=52,
                                 topMargin=45, bottomMargin=57, title=source.stem, author="方太膳食项目团队")
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return target


def main():
    targets = [render(ROOT / "docs/competition-api.md", "正式评测接口与调用说明.pdf"),
               render(ROOT / "docs/competition-technical-plan.md", "正式评测系统技术方案.pdf")]
    import subprocess

    from pypdf import PdfReader
    TMP.mkdir(parents=True, exist_ok=True)
    for target in targets:
        prefix = "api" if "接口" in target.name else "technical"
        subprocess.run(["pdftoppm", "-r", "100", "-png", str(target), str(TMP / prefix)], check=True)
        print(f"{target}: {len(PdfReader(target).pages)} pages")


if __name__ == "__main__":
    main()
