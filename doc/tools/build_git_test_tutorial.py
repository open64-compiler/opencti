#!/usr/bin/env python3
"""Build the linked Git tutorial from Markdown with ReportLab, or verify it with --check.

Install the same dependency as for the compiler guide in compiler-testing-requirements.txt.
Run python3 -B doc/tools/build_git_test_tutorial.py from the repository root.
"""

import argparse
from html import escape
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import urljoin

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table

from build_docs import slug

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "doc/guide/git-test-tutorial.md"
OUTPUT = ROOT / "output/pdf/git-test-tutorial.pdf"
GUIDE = "https://github.com/open64-compiler/opencti/blob/master/doc/guide/"
NAVY, TEAL, INK, MUTED = "#12324A", "#00716E", "#223A49", "#486377"
MARGIN = 42
WIDTH = A4[0] - 2 * MARGIN
HEIGHT = A4[1] - 108

# Keep each exercise together, especially shell here-documents and their closing lines.
STARTS = {
    "Already have a dashboard?", "Create a results store and register two repositories",
    "Repeat these steps for each example", "1. Add a GCC regression",
    "Register the compile-only case", "Add execution and output comparison", "2. Add an application",
    "Enroll and run the smaller application", "3. Add a benchmark",
    "Enroll a SPEC CPU2017 benchmark", "Create a small wrapper repository entry",
    "Give each attempt a private SPEC configuration", "Provide the site adapter",
    "Change a test without changing its history", "Keep a team suite current",
}


def inline(text):
    """Keep anchors in the PDF and resolve source links against the public repository."""
    parts = re.split(r"(\[[^]]+\]\([^)]+\)|`[^`]+`)", text.replace("→", "->"))
    for i, part in enumerate(parts):
        link = re.fullmatch(r"\[([^]]+)\]\(([^)]+)\)", part)
        if link:
            url = link[2] if link[2].startswith("#") else urljoin(GUIDE, link[2])
            parts[i] = f'<link href="{escape(url)}" color="{TEAL}"><u>{escape(link[1])}</u></link>'
        elif part.startswith("`"):
            parts[i] = f'<font name="Courier-Bold" color="{NAVY}">{escape(part[1:-1])}</font>'
        else:
            parts[i] = escape(part)
    return "".join(parts)


def pages(markdown):
    """Read the same headings, tables, paragraphs and fenced blocks as the HTML guide."""
    result = [[]]
    lines = iter(markdown.splitlines())
    for line in lines:
        if not line or line == "<!-- copy-command -->":
            continue
        if line.startswith("#"):
            marker, heading = line.split(" ", 1)
            if heading in STARTS:
                result.append([])
            result[-1].append((marker, heading))
        elif line.startswith("```"):
            code = []
            for item in lines:
                if item == "```":
                    break
                code.append(item.replace("→", ">"))
            else:
                raise ValueError("Unclosed code fence")
            result[-1].append(("code", code))
        elif line.startswith("|"):
            rows = [[s.strip() for s in line.strip("|").split("|")]]
            for item in lines:
                if not item.startswith("|"):
                    if item:
                        raise ValueError("Expected a blank line after the table")
                    break
                rows.append([s.strip() for s in item.strip("|").split("|")])
            result[-1].append(("table", rows[:1] + rows[2:]))
        else:
            line = line.replace("[Download PDF](../../output/pdf/git-test-tutorial.pdf) · ", "")
            result[-1].append(("body", line))
    return result


def block(kind, text, scale):
    """Measure each block at the page's type size before drawing."""
    def paragraph(value, font, size, leading, color, **options):
        style = ParagraphStyle("guide", fontName=font, fontSize=size * scale,
                               leading=leading * scale, textColor=color, **options)
        return Paragraph(inline(value), style)

    if kind == "code":
        size = min(9.5 * scale, (WIDTH - 21) / (.6 * max(map(len, text))))
        if size < 8:
            raise ValueError(f"Wrap the long example starting with {text[0]}")
        style = [("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F0F5F8")),
                 ("LINEBEFORE", (0, 0), (0, -1), 2, colors.HexColor(TEAL)),
                 ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor(NAVY)),
                 ("FONT", (0, 0), (-1, -1), "Courier", size, size * 1.28),
                 ("LEFTPADDING", (0, 0), (-1, -1), 10),
                 ("TOPPADDING", (0, 0), (-1, -1), 8),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]
        return Table([["\n".join(text)]], colWidths=[WIDTH], style=style)
    if kind == "table":
        widths = {2: [.34, .66], 3: [.22, .43, .35], 4: [.15, .135, .45, .265]}[len(text[0])]
        if text[0][0] == "Location":
            widths = [.56, .44] if len(text[0]) == 2 else [.23, .36, .41]
        rows = [[paragraph(cell, "Bold" if not i else "Body", 9.5, 13,
                           "white" if not i else INK) for cell in row] for i, row in enumerate(text)]
        style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(NAVY)),
                 ("ROWBACKGROUNDS", (0, 1), (-1, -1), ["#EAF2F5", "#F6F9FA"]),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 6 * scale),
                 ("BOTTOMPADDING", (0, 0), (-1, -1), 6 * scale)]
        return Table(rows, colWidths=[WIDTH * f for f in widths], style=style)
    if kind.startswith("#"):
        size = [26, 19, 15, 12][len(kind) - 1]
        return paragraph(text, "Bold", size, size * 1.25, NAVY if len(kind) < 3 else TEAL)
    indent = 14 if re.match(r"(-|\d+\.) ", text) else 0
    return paragraph(text, "Body", 10.5, 15, INK, leftIndent=indent, firstLineIndent=-indent)


def layout(items):
    for step in range(9):
        scale = 1.04 - .02 * step
        blocks, used = [], 0
        for kind, text in items:
            if used:
                used += (15 if kind.startswith("#") else 9) * scale
            item = block(kind, text, scale)
            height = item.wrap(WIDTH, HEIGHT)[1]
            blocks.append((kind, text, item, used, height))
            used += height
        if used <= HEIGHT:
            return blocks
    raise ValueError(f"Add a page break for {items[0][1]!r} ({used:.0f} points)")


def build():
    fonts = Path(reportlab.__file__).parent / "fonts"
    for name, filename in (("Body", "Vera.ttf"), ("Bold", "VeraBd.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))
    content = pages(SOURCE.read_text(encoding="utf-8"))
    out = BytesIO()
    canvas = Canvas(out, pagesize=A4, invariant=1, pageCompression=1)
    canvas.setTitle(content[0][0][1])
    canvas.setAuthor("OpenCTI")
    for number, items in enumerate(content, 1):
        canvas.setFillColor(colors.HexColor(TEAL))
        canvas.setFont("Bold", 9)
        canvas.drawString(MARGIN, A4[1] - 32, "OpenCTI   /   GIT TUTORIAL")
        canvas.setFillColor(colors.HexColor(MUTED))
        canvas.setFont("Body", 8.5)
        canvas.drawRightString(A4[0] - MARGIN, A4[1] - 32, "Test enrollment and execution")
        canvas.drawString(MARGIN, 26, "OpenCTI   /   User guide")
        canvas.drawRightString(A4[0] - MARGIN, 26, f"{number}   /   {len(content)}")
        canvas.setStrokeColor(colors.HexColor("#B7CFD5"))
        canvas.setLineWidth(.7)
        for y in (A4[1] - 41, 41):
            canvas.line(MARGIN, y, A4[0] - MARGIN, y)
        for kind, text, item, top, height in layout(items):
            y = A4[1] - 54 - top
            if kind.startswith("#"):
                anchor = slug(text)
                canvas.bookmarkHorizontalAbsolute(anchor, y + 8)
                canvas.addOutlineEntry(text, anchor, max(0, len(kind) - 2))
            item.drawOn(canvas, MARGIN, y - height)
        canvas.showPage()
    canvas.save()
    return out.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check for a stale PDF without writing")
    args = parser.parse_args()
    data = build()
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_bytes() != data:
            raise SystemExit("Regenerate output/pdf/git-test-tutorial.pdf")
    else:
        OUTPUT.parent.mkdir(parents=True, exist_ok=True)
        OUTPUT.write_bytes(data)
    print(f"{'Verified' if args.check else 'Built'} {OUTPUT.relative_to(ROOT)}")
