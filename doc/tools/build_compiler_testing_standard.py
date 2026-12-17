#!/usr/bin/env python3
"""Build the compiler-testing PDF and portable ZIP from checked-in sources.

Requires ReportLab for the PDF only; does not run tests, install skills or
configure OpenCTI. --check compares deterministic products without writing.
"""
import argparse
import io
from pathlib import Path
import re
import sys
import zipfile
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'doc/guide/compiler-testing-standard.md'
SKILL = ROOT / 'skills/opencti-compiler-testing'
PDF = ROOT / 'output/pdf/compiler-testing-standard.pdf'
ZIP = ROOT / 'output/skills/opencti-compiler-testing.zip'


def inline(text):
    """Convert the guide's small inline Markdown vocabulary to PDF markup."""
    parts = re.split(r'(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*)', text)
    out = []
    for part in parts:
        link = re.fullmatch(r'\[([^\]]+)\]\(([^)]+)\)', part)
        if link:
            out.append('<link href="' + escape(link[2], {'"': '&quot;'}) + '" color="#007C83">' + escape(link[1]) + '</link>')
        elif part.startswith('**') and part.endswith('**'):
            out.append('<b>' + escape(part[2:-2]) + '</b>')
        else:
            out.append(escape(part))
    return ''.join(out)


def pdf_bytes():
    """Render the maintained guide, preserving section and table boundaries."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Preformatted, Table, TableStyle, PageBreak, Spacer
    import reportlab
    fonts = Path(reportlab.__file__).parent / 'fonts'
    for name, file in [('Guide', 'Vera.ttf'), ('GuideBold', 'VeraBd.ttf')]:
        pdfmetrics.registerFont(TTFont(name, str(fonts / file)))
    pdfmetrics.registerFontFamily('Guide', normal='Guide', bold='GuideBold')
    navy, teal, ink = '#15334B', '#007C83', '#243746'
    styles = {
        'body': ParagraphStyle('body', fontName='Guide', fontSize=9.5, leading=14, textColor=ink, spaceAfter=7),
        'title': ParagraphStyle('title', fontName='GuideBold', fontSize=21, leading=26, textColor=navy, spaceAfter=12),
        'sub': ParagraphStyle('sub', fontName='GuideBold', fontSize=11.5, leading=15, textColor=teal, spaceBefore=10, spaceAfter=5, keepWithNext=True),
        'cell': ParagraphStyle('cell', fontName='Guide', fontSize=8.5, leading=12, textColor=ink),
        'code': ParagraphStyle('code', fontName='Guide', fontSize=8, leading=11.5, spaceAfter=10),
    }
    width = A4[0] - 108
    story = []
    lines = SOURCE.read_text().splitlines()
    i, section = 0, 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith('# ') or line.startswith('Version 1.1 -') or line.startswith('[PDF]('):
            i += 1
            continue
        if line.startswith('## '):
            if section:
                story.append(PageBreak())
            story.append(Paragraph(inline(line[3:]), styles['title']))
            section += 1
            i += 1
        elif line.startswith('### '):
            story.append(Paragraph(inline(line[4:]), styles['sub']))
            i += 1
        elif line.startswith('```'):
            code = []
            i += 1
            while i < len(lines) and not lines[i].startswith('```'):
                code.append(lines[i])
                i += 1
            if i == len(lines):
                raise ValueError('Unclosed code fence')
            story.append(Preformatted('\n'.join(code), styles['code']))
            i += 1
        elif line.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].startswith('|'):
                rows.append([v.strip() for v in lines[i].strip('|').split('|')])
                i += 1
            data = [[Paragraph(inline(v), styles['cell']) for v in row] for row in [rows[0], *rows[2:]]]
            table = Table(data, colWidths=[width * .28, width * .72], repeatRows=1)
            table.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#DAE7ED')), ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.HexColor('#EFF5F7'), colors.white]), ('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 9), ('RIGHTPADDING', (0, 0), (-1, -1), 9), ('TOPPADDING', (0, 0), (-1, -1), 7), ('BOTTOMPADDING', (0, 0), (-1, -1), 7)]))
            story.extend([table, Spacer(1, 6)])
        else:
            story.append(Paragraph(inline(line.removeprefix('> ')), styles['body']))
            i += 1

    class GuideCanvas(Canvas):
        """Fix metadata for reproducibility and number every rendered page."""
        def __init__(self, *args, **kwargs):
            kwargs['invariant'] = 1
            super().__init__(*args, **kwargs)

    def furniture(canvas, doc):
        """Draw consistent running labels without changing the source content."""
        canvas.saveState()
        canvas.setFillColor(colors.HexColor(teal))
        canvas.setFont('GuideBold', 7.5)
        canvas.drawString(54, A4[1] - 34, 'OPENCTI / COMPILER TESTING STANDARD / v1.1')
        canvas.setFillColor(colors.HexColor('#607380'))
        canvas.setFont('Guide', 7)
        canvas.drawString(54, 30, 'Recommended practice and portable instructional skill')
        canvas.drawRightString(A4[0] - 54, 30, str(doc.page))
        canvas.restoreState()
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=54, rightMargin=54, topMargin=58, bottomMargin=56, title='OpenCTI Compiler Testing Standard v1.1', author='OpenCTI')
    document.build(story, onFirstPage=furniture, onLaterPages=furniture, canvasmaker=GuideCanvas)
    return buffer.getvalue()


def zip_bytes():
    """Package only maintained skill sources with stable metadata and paths."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(SKILL.rglob('*.md')):
            name = str(path.relative_to(SKILL.parent))
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, path.read_bytes(), compresslevel=9)
    return buffer.getvalue()


def main():
    """Build or verify both deliverables; report stale products with nonzero exit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    failures = []
    for path, content in [(PDF, pdf_bytes()), (ZIP, zip_bytes())]:
        if args.check:
            if not path.exists() or path.read_bytes() != content:
                failures.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
    if failures:
        print('Stale outputs: ' + ', '.join(failures), file=sys.stderr)
        return 1
    print('Checked PDF and skill ZIP.' if args.check else 'Built PDF and skill ZIP.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
