#!/usr/bin/env python3
"""Render the audit or migration priorities to a linked PDF (ReportLab required)."""
import argparse
from html import escape
from pathlib import Path
import re
from urllib.parse import urljoin

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'doc/guide/legacy-modernization-audit.md'
OUTPUT = ROOT / 'output/pdf/legacy-modernization-audit.pdf'
REPOSITORY = 'https://github.com/open64-compiler/opencti/blob/master/doc/guide/'
INK = colors.HexColor('#182f45')
BLUE = colors.HexColor('#12658b')


def inline(value):
    """Convert the Markdown subset used by this report into Paragraph markup."""
    value = value.replace('\u2014', ' - ').replace('\u2013', '-')
    value = value.replace('\u2011', '-').replace('\u2019', "'")
    tokens = re.split(r'(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|`[^`]+`)', value)
    result = []
    for token in tokens:
        match = re.fullmatch(r'\[([^\]]+)\]\(([^)]+)\)', token)
        if match:
            label, target = match.groups()
            if target.startswith('#'):
                href = target[1:]
                result.append(f'<link href="#{escape(href, quote=True)}" color="#12658b">{escape(label)}</link>')
            else:
                href = target if '://' in target else urljoin(REPOSITORY, target)
                result.append(f'<link href="{escape(href, quote=True)}" color="#12658b">{escape(label)}</link>')
        elif token.startswith('**'):
            result.append('<b>' + escape(token[2:-2]) + '</b>')
        elif token.startswith('`'):
            result.append('<font color="#314e63">' + escape(token[1:-1]) + '</font>')
        else:
            result.append(escape(token))
    return ''.join(result)


class AuditDocument(SimpleDocTemplate):
    def afterFlowable(self, flowable):
        anchor = getattr(flowable, 'audit_anchor', None)
        if anchor:
            self.canv.bookmarkPage(anchor)
            self.canv.addOutlineEntry(flowable.getPlainText(), anchor, level=0)


def footer(canvas, doc):
    canvas.saveState()
    width, height = letter
    canvas.setStrokeColor(colors.HexColor('#ccd8e0'))
    canvas.line(48, height - 35, width - 48, height - 35)
    canvas.line(48, 38, width - 48, 38)
    canvas.setFont('AuditSans', 8)
    canvas.setFillColor(colors.HexColor('#536b7e'))
    canvas.drawString(48, height - 27, doc.report_header)
    canvas.drawString(48, 25, doc.report_footer)
    canvas.drawRightString(width - 48, 25, str(doc.page))
    canvas.restoreState()


def build(source, output, *, document_kind='audit'):
    fonts = Path(reportlab.__file__).parent / 'fonts'
    for name, filename in [('AuditSans', 'Vera.ttf'), ('AuditSansBold', 'VeraBd.ttf'),
                           ('AuditSansItalic', 'VeraIt.ttf'), ('AuditSansBoldItalic', 'VeraBI.ttf')]:
        pdfmetrics.registerFont(TTFont(name, str(fonts / filename)))
    pdfmetrics.registerFontFamily('AuditSans', normal='AuditSans', bold='AuditSansBold',
                                  italic='AuditSansItalic', boldItalic='AuditSansBoldItalic')
    body = ParagraphStyle('AuditBody', fontName='AuditSans', fontSize=9.5, leading=14,
                          textColor=INK, spaceAfter=8, splitLongWords=True,
                          allowWidows=0, allowOrphans=0)
    heading = ParagraphStyle('AuditHeading', parent=body, fontName='AuditSansBold',
                             fontSize=14, leading=19, spaceBefore=15, spaceAfter=9, keepWithNext=True)
    title = ParagraphStyle('AuditTitle', parent=heading, fontSize=24, leading=29,
                           spaceBefore=8, spaceAfter=15)
    finding = ParagraphStyle('AuditFinding', parent=heading, fontSize=12, leading=17,
                             spaceBefore=13, spaceAfter=4)
    subtitle = ParagraphStyle('AuditContract', parent=body, keepWithNext=True,
                              fontName='AuditSansBold', fontSize=10, leading=14)
    refs = ParagraphStyle('AuditReferences', parent=body, fontSize=8, leading=11)
    cell = ParagraphStyle('AuditCell', parent=body, fontSize=8, leading=11, spaceAfter=0)
    bullet = ParagraphStyle('AuditBullet', parent=body, leftIndent=12, firstLineIndent=-10)
    lines = source.read_text().splitlines()
    flow = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if line.startswith('|'):
            table_rows = [line]
            while i < len(lines) and lines[i].strip().startswith('|'):
                table_rows.append(lines[i].strip())
                i += 1
            raw_rows = []
            for row in table_rows:
                cells = [x.strip() for x in row.strip('|').split('|')]
                if all(re.fullmatch(r':?-+:?', x) for x in cells):
                    continue
                raw_rows.append(cells)
            if len(raw_rows[0]) == 6:
                # The plan's six-column web tables become readable print cards.
                for identifier, name, priority, disposition, phase, reason in raw_rows[1:]:
                    label = re.match(r'\[([^\]]+)\]', identifier).group(1)
                    paragraph = Paragraph(inline(identifier + ' - ' + name), finding)
                    paragraph.audit_anchor = label.lower()
                    flow.extend([
                        paragraph,
                        Paragraph(inline(f'Priority: **{priority}** | Recommendation: **{disposition}** | Phase: **{phase}**'), subtitle),
                        Paragraph(inline(reason), body),
                    ])
                continue
            data = [[Paragraph(inline(x), cell) for x in row] for row in raw_rows]
            widths = [42, 432, 42] if len(raw_rows[0]) == 3 else [38, 100, 292, 86]
            table = Table(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
            table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e6eef4')),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f5f8fa')]),
                ('LINEBELOW', (0, 0), (-1, 0), .6, colors.HexColor('#9eb5c4')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 6),
                ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            flow.extend([table, Spacer(1, 10)])
        elif line.startswith('#'):
            mark, text = line.split(' ', 1)
            style = title if len(mark) == 1 else heading if len(mark) == 2 else finding
            paragraph = Paragraph(inline(text), style)
            paragraph.audit_anchor = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')
            flow.append(paragraph)
        else:
            while i < len(lines) and lines[i].strip() and not re.match(r'^(#|\||- |\d+\. )', lines[i]):
                line += ' ' + lines[i].strip()
                i += 1
            if line == '[Documentation home](index.md)':
                continue
            if line.startswith('- '):
                flow.append(Paragraph('- ' + inline(line[2:]), bullet))
            else:
                style = refs if line.startswith(('Legacy evidence:', 'Native evidence:')) else subtitle if re.match(r'^\*\*.*\*\*$', line) else body
                flow.append(Paragraph(inline(line), style))
    # Keep each decision with its contract and evidence on one page.
    grouped = []
    pending = []
    for item in flow:
        anchor = getattr(item, 'audit_anchor', '')
        if anchor == 'detailed-contracts-and-evidence':
            grouped.append(PageBreak())
        if anchor:
            if pending:
                grouped.append(KeepTogether(pending))
                pending = []
            if re.fullmatch(r'lg\d{2}', anchor):
                pending.append(item)
                continue
        if pending:
            pending.append(item)
        else:
            grouped.append(item)
    if pending:
        grouped.append(KeepTogether(pending))
    output.parent.mkdir(parents=True, exist_ok=True)
    is_plan = document_kind == 'priorities'
    pdf_title = 'OpenCTI Prioritized Migration Plan' if is_plan else 'OpenCTI Legacy Functionality Migration Audit'
    pdf_subject = ('47 recommendations and phased dashboard/triage preservation plan, December 8, 2026'
                   if is_plan else '47 source-based migration decisions, December 8, 2026')
    document = AuditDocument(str(output), pagesize=letter, leftMargin=48, rightMargin=48,
                             topMargin=49, bottomMargin=52, title=pdf_title,
                             author='OpenCTI', subject=pdf_subject,
                             pageCompression=1, invariant=1)
    document.report_header = 'OPENCTI  /  PRIORITIZED MIGRATION PLAN' if is_plan else 'OPENCTI  /  LEGACY FUNCTIONALITY AUDIT'
    document.report_footer = ('December 8, 2026  |  Proposed roadmap  |  Dashboard and triage preservation'
                              if is_plan else 'December 8, 2026  |  Static source review  |  Migration decisions pending')
    document.build(grouped, onFirstPage=footer, onLaterPages=footer)
    print(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--document', choices=('audit', 'priorities'), default='audit')
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    is_plan = args.document == 'priorities'
    source = args.source or (ROOT / 'doc/guide/legacy-migration-priorities.md' if is_plan else SOURCE)
    output = args.output or (ROOT / 'output/pdf/legacy-migration-priorities.pdf' if is_plan else OUTPUT)
    build(source, output, document_kind=args.document)


if __name__ == '__main__':
    main()
