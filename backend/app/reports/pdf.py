"""Render a run's report as a PDF file (ReportLab).

ReportLab's "Platypus" layout engine works like a word processor: we hand it a
list of flowables (paragraphs, tables, spacers) and it breaks them into pages.
The PDF has the same sections as the Report tab, then an appendix that shows
how the answer was made: the plan, the SQL that ran and the computed metrics.

Fonts: the built-in PDF fonts know only Western European letters, but answers
can be in Azerbaijani (ə, ş, ğ, ı) or other languages, so we embed Noto Sans
(SIL Open Font License, see fonts/OFL.txt).
"""

import datetime as dt
import io
import re
from html import escape
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    CondPageBreak,
    KeepTogether,
    ListFlowable,
    ListItem,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models.agent_outputs import JsonScalar, Metric, QueryOutput
from app.models.enums import RunStatus

from .content import ReportContent

APP_NAME = "AI Analytics Workflow"
DATA_SOURCE_LABEL = "Olist e-commerce"  # the only data source so far (see app/datasource)

# Colours of the interface's light theme (frontend/src/styles.css).
TEXT = colors.HexColor("#131815")
MUTED = colors.HexColor("#56615b")
BORDER = colors.HexColor("#e1e6e3")
SURFACE = colors.HexColor("#f2f5f3")
PRIMARY = colors.HexColor("#0f7a50")
OK, OK_SOFT = colors.HexColor("#11734f"), colors.HexColor("#e6f5ec")
WAIT, WAIT_SOFT = colors.HexColor("#b4500b"), colors.HexColor("#fff1e5")
HYP, HYP_SOFT = colors.HexColor("#7445c7"), colors.HexColor("#f2ecfc")

MAX_SAMPLE_ROWS = 5
MAX_SAMPLE_COLUMNS = 6
MAX_CELL_CHARS = 40

_FONT_DIR = Path(__file__).parent / "fonts"
_FONTS = {
    "Sans": "NotoSans-Regular.ttf",
    "Sans-Bold": "NotoSans-Bold.ttf",
    "Mono": "NotoSansMono-Regular.ttf",
}


def _register_fonts() -> None:
    """Register the embedded fonts once per process (ReportLab keeps a global registry)."""
    if "Sans" in pdfmetrics.getRegisteredFontNames():
        return
    for name, file in _FONTS.items():
        pdfmetrics.registerFont(TTFont(name, str(_FONT_DIR / file)))
    # <b> inside a paragraph picks the bold face (the report uses no italics).
    pdfmetrics.registerFontFamily("Sans", normal="Sans", bold="Sans-Bold", italic="Sans", boldItalic="Sans-Bold")


def _styles() -> dict[str, ParagraphStyle]:
    base = ParagraphStyle("body", fontName="Sans", fontSize=10, leading=14.5, textColor=TEXT, spaceAfter=6)
    small = ParagraphStyle("small", parent=base, fontSize=8.5, leading=12, textColor=MUTED, spaceAfter=0)
    return {
        "body": base,
        "small": small,
        "eyebrow": ParagraphStyle("eyebrow", parent=small, fontName="Sans-Bold", textColor=PRIMARY, spaceAfter=4),
        "title": ParagraphStyle("title", parent=base, fontName="Sans-Bold", fontSize=17, leading=22, spaceAfter=8),
        "h2": ParagraphStyle(
            "h2", parent=base, fontName="Sans-Bold", fontSize=12, leading=16, spaceBefore=12, spaceAfter=6
        ),
        "h3": ParagraphStyle("h3", parent=base, fontName="Sans-Bold", fontSize=10, spaceBefore=6, spaceAfter=3),
        "tile_value": ParagraphStyle("tile_value", parent=base, fontName="Sans-Bold", fontSize=15, leading=19),
        "tile_caption": ParagraphStyle("tile_caption", parent=small, spaceAfter=0),
        "code": ParagraphStyle(
            "code", parent=base, fontName="Mono", fontSize=7.8, leading=10.5, spaceAfter=0, textColor=TEXT
        ),
        "cell": ParagraphStyle("cell", parent=base, fontSize=7.8, leading=10, spaceAfter=0),
        "cell_head": ParagraphStyle(
            "cell_head", parent=base, fontName="Sans-Bold", fontSize=7.8, leading=10, spaceAfter=0
        ),
        "num": ParagraphStyle("num", parent=base, fontSize=8.5, leading=11, spaceAfter=0, alignment=TA_RIGHT),
        "num_head": ParagraphStyle(
            "num_head", parent=base, fontName="Sans-Bold", fontSize=7.8, leading=10, spaceAfter=0, alignment=TA_RIGHT
        ),
    }


def render_report_pdf(content: ReportContent, generated_at: dt.datetime | None = None) -> bytes:
    """Build the PDF in memory and return its bytes."""
    _register_fonts()
    generated_at = generated_at or dt.datetime.now(dt.UTC)
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=20 * mm,
        title=content.insight.headline,
        author=APP_NAME,
        subject=content.question,
        creator=APP_NAME,
    )
    story = _report_story(content, styles, doc.width) + _appendix_story(content, styles, doc.width)
    footer = f"{APP_NAME} · Run {str(content.run_id)[:8]} · Generated {generated_at:%Y-%m-%d %H:%M} UTC"
    doc.build(story, canvasmaker=_numbered_canvas(footer))
    return buffer.getvalue()


def report_filename(content: ReportContent) -> str:
    return f"analytics-report-{content.created_at:%Y-%m-%d}-{str(content.run_id)[:8]}.pdf"


# -- the report -------------------------------------------------------------------------


def _report_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float) -> list:
    report = content.insight
    story: list = [
        Paragraph("ANALYTICS REPORT", s["eyebrow"]),
        Paragraph(_text(report.headline), s["title"]),
        _box([Paragraph(f"<b>Question</b><br/>{_text(content.question)}", s["body"])], width, SURFACE, BORDER),
        Spacer(0, 6),
        Paragraph(" · ".join(_text(part) for part in _meta(content)), s["small"]),
        Spacer(0, 10),
    ]

    if content.status is RunStatus.NEEDS_REVIEW:
        note = "Check this result before you use it."
        if content.review_note:
            note += f" {content.review_note}"
        story += [_box([Paragraph(_text(note), s["body"])], width, WAIT_SOFT, WAIT), Spacer(0, 10)]

    metrics = content.key_metrics
    if metrics:
        story.append(_metric_tiles(metrics, s, width))

    story.append(Paragraph("Answer", s["h2"]))
    story += [Paragraph(_text(p), s["body"]) for p in _paragraphs(report.answer)]

    story.append(Paragraph("Verified findings", s["h2"]))
    if not report.verified_findings:
        story.append(Paragraph("No finding could be verified with the data.", s["small"]))
    for finding in report.verified_findings:
        story.append(
            _marked(
                [
                    Paragraph(_text(finding.statement), s["body"]),
                    Paragraph(f"Based on: {_text(', '.join(finding.evidence))}", s["small"]),
                ],
                width,
                OK,
                OK_SOFT,
            )
        )

    if report.hypotheses:
        story.append(Paragraph("Hypotheses to check", s["h2"]))
        story.append(Paragraph("Possible explanations that the data does not prove.", s["small"]))
        story.append(Spacer(0, 4))
        for h in report.hypotheses:
            story.append(
                _marked(
                    [
                        Paragraph(
                            f"{_text(h.statement)} <font color='{HYP.hexval()}' size='8.5'>"
                            f"· {h.confidence.value} confidence</font>",
                            s["body"],
                        ),
                        Paragraph(f"<b>Why:</b> {_text(h.rationale)}", s["small"]),
                        Paragraph(f"<b>How to check:</b> {_text(h.how_to_verify)}", s["small"]),
                    ],
                    width,
                    HYP,
                    HYP_SOFT,
                )
            )

    if report.recommendations:
        story += [Paragraph("Recommendations", s["h2"]), _bullets(report.recommendations, s["body"])]
    if report.limitations:
        story += [Paragraph("Limitations", s["h2"]), _bullets(report.limitations, s["body"])]
    if report.follow_up_questions:
        story += [Paragraph("Questions to ask next", s["h2"]), _bullets(report.follow_up_questions, s["body"])]
    return story


def _meta(content: ReportContent) -> list[str]:
    parts = [DATA_SOURCE_LABEL, f"{content.created_at:%d %b %Y}"]
    if content.analysis is not None:
        rows = sum(q.row_count for q in content.analysis.queries)
        parts.append(f"{rows:,} result rows")
    if content.duration_ms is not None:
        parts.append(_duration(content.duration_ms))
    parts.append(content.model)
    parts.append(f"Status: {content.status.value.replace('_', ' ')}")
    return parts


def _metric_tiles(metrics: list[Metric], s: dict[str, ParagraphStyle], width: float) -> Table:
    gap = 6
    col = (width - gap * (len(metrics) - 1)) / len(metrics)
    cells, widths = [], []
    for i, metric in enumerate(metrics):
        if i:
            cells.append("")
            widths.append(gap)
        caption = metric.description or _humanize(metric.name)
        cells.append(
            [Paragraph(_text(_format_metric(metric)), s["tile_value"]), Paragraph(_text(caption), s["tile_caption"])]
        )
        widths.append(col)
    table = Table([cells], colWidths=widths)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]
    for i in range(0, len(cells), 2):
        style += [("BACKGROUND", (i, 0), (i, 0), SURFACE), ("BOX", (i, 0), (i, 0), 0.6, BORDER)]
    table.setStyle(TableStyle(style))
    return table


# -- appendix: how the answer was made ------------------------------------------------------


def _appendix_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float) -> list:
    if content.plan is None and content.analysis is None:
        return []
    story: list = [
        CondPageBreak(60 * mm),
        Spacer(0, 8),
        Paragraph("How this answer was made", s["h2"]),
        Paragraph(
            "Three AI agents worked on this question. The Orchestrator planned the analysis, the SQL &amp; Data "
            "Agent queried the approved database views (read-only) and computed the metrics, and the Insight "
            "Agent wrote the report from those results.",
            s["small"],
        ),
        Spacer(0, 6),
    ]

    plan = content.plan
    if plan is not None:
        story.append(Paragraph("Plan", s["h3"]))
        story.append(Paragraph(f"<b>Objective:</b> {_text(plan.objective)}", s["body"]))
        story.append(_bullets([f"{step.step_id}. {step.task}" for step in plan.steps], s["body"], bullet=False))
        if plan.assumptions:
            story.append(Paragraph("<b>Assumptions</b>", s["body"]))
            story.append(_bullets(plan.assumptions, s["body"]))
        if plan.relationship_checks:
            story.append(Paragraph("<b>Relationships checked</b>", s["body"]))
            story.append(_bullets(
                [f"{c.first_measure} vs {c.second_measure}, across {c.across}" for c in plan.relationship_checks],
                s["body"],
            ))

    analysis = content.analysis
    if analysis is not None:
        for number, query in enumerate(analysis.queries, start=1):
            story += _query_section(number, query, s, width)
        if analysis.metrics:
            story.append(Paragraph("Computed metrics", s["h3"]))
            story.append(_metrics_table(analysis.metrics, s, width))
        if analysis.notes:
            story.append(Paragraph("Data notes", s["h3"]))
            story.append(_bullets(analysis.notes, s["body"]))
    return story


def _query_section(number: int, query: QueryOutput, s: dict[str, ParagraphStyle], width: float) -> list:
    facts = f"{query.row_count:,} rows · {len(query.columns)} columns · {_duration(query.duration_ms)}"
    if query.hit_row_limit:
        facts += " · cut at the row limit"
    head = [
        Paragraph(f"Query {number}: {_text(query.purpose)}", s["h3"]),
        Paragraph(facts, s["small"]),
        Spacer(0, 4),
        _box([Paragraph(_code(query.sql), s["code"])], width, SURFACE, BORDER),
    ]
    story: list = [KeepTogether(head)]
    sample = _sample_table(query, s, width)
    if sample is not None:
        shown = min(MAX_SAMPLE_ROWS, len(query.sample_rows))
        caption = Paragraph(f"First {shown} of {query.row_count:,} rows", s["small"])
        story += [Spacer(0, 4), KeepTogether([caption, Spacer(0, 2), sample])]
    story.append(Spacer(0, 6))
    return story


def _sample_table(query: QueryOutput, s: dict[str, ParagraphStyle], width: float) -> Table | None:
    rows = query.sample_rows[:MAX_SAMPLE_ROWS]
    if not rows or not query.columns:
        return None
    columns = query.columns[:MAX_SAMPLE_COLUMNS]
    data = [[Paragraph(_text(c), s["cell_head"]) for c in columns]]
    data += [[Paragraph(_text(_cell(row.get(c))), s["cell"]) for c in columns] for row in rows]
    table = Table(data, colWidths=[width / len(columns)] * len(columns), repeatRows=1)
    table.setStyle(_grid_style())
    return table


def _metrics_table(metrics: list[Metric], s: dict[str, ParagraphStyle], width: float) -> Table:
    data = [[Paragraph("Metric", s["cell_head"]), Paragraph("Value", s["num_head"])]]
    for m in metrics:
        label = _text(m.description or _humanize(m.name))
        data.append(
            [
                Paragraph(f"{label}<br/><font color='{MUTED.hexval()}'>{_text(m.name)}</font>", s["cell"]),
                Paragraph(_text(_format_metric(m, with_unit=True)), s["num"]),
            ]
        )
    table = Table(data, colWidths=[width * 0.75, width * 0.25], repeatRows=1)
    table.setStyle(_grid_style())
    return table


# -- building blocks ----------------------------------------------------------------------------


def _box(flowables: list, width: float, background, border) -> Table:
    table = Table([[flowables]], colWidths=[width])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), background),
                ("BOX", (0, 0), (-1, -1), 0.6, border),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return table


def _marked(flowables: list, width: float, accent, background) -> Table:
    """A block with a coloured bar on its left: green for verified findings, purple for hypotheses."""
    table = Table([["", flowables]], colWidths=[3, width - 3])
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), accent),
                ("BACKGROUND", (1, 0), (1, 0), background),
                ("LEFTPADDING", (0, 0), (0, 0), 0),
                ("RIGHTPADDING", (0, 0), (0, 0), 0),
                ("LEFTPADDING", (1, 0), (1, 0), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return KeepTogether([table, Spacer(0, 6)])


def _bullets(items: list[str], style: ParagraphStyle, bullet: bool = True) -> ListFlowable:
    flow = [ListItem(Paragraph(_text(i), style), leftIndent=12 if bullet else 0) for i in items]
    if bullet:
        return ListFlowable(flow, bulletType="bullet", start="•", leftIndent=12, bulletFontName="Sans")
    return ListFlowable(flow, bulletType="bullet", start="", leftIndent=0)


def _grid_style() -> TableStyle:
    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), SURFACE),
            ("LINEBELOW", (0, 0), (-1, -1), 0.5, BORDER),
            ("BOX", (0, 0), (-1, -1), 0.6, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
    )


def _numbered_canvas(footer: str):
    """A canvas that waits until the last page to write "Page n of N" on every page."""

    class NumberedCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for page in self._pages:
                self.__dict__.update(page)
                self._draw_footer(total)
                super().showPage()
            super().save()

        def _draw_footer(self, total: int) -> None:
            width, _ = self._pagesize
            self.saveState()
            self.setStrokeColor(BORDER)
            self.setLineWidth(0.6)
            self.line(18 * mm, 13 * mm, width - 18 * mm, 13 * mm)
            self.setFont("Sans", 7.5)
            self.setFillColor(MUTED)
            self.drawString(18 * mm, 9 * mm, footer)
            self.drawRightString(width - 18 * mm, 9 * mm, f"Page {self._pageNumber} of {total}")
            self.restoreState()

    return NumberedCanvas


# -- text helpers ------------------------------------------------------------------------------


def _text(value: str) -> str:
    """Plain text -> ReportLab paragraph markup (it reads <b>, &amp; ... like HTML)."""
    return escape(value, quote=False).replace("\n", "<br/>")


def _code(sql: str) -> str:
    """SQL keeps its line breaks and indentation; long lines still wrap at spaces."""
    lines = []
    for line in sql.strip().splitlines():
        stripped = line.lstrip(" ")
        lines.append("&nbsp;" * (len(line) - len(stripped)) + escape(stripped, quote=False))
    return "<br/>".join(lines)


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in text.split("\n\n") if p.strip()]


def _scalar(value: JsonScalar) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return _number(value)
    return str(value)


def _cell(value: JsonScalar) -> str:
    text = _scalar(value)
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 1] + "…"


def _number(value: float) -> str:
    """Like formatNumber() in the interface: thousands separators, at most 2 decimals."""
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _format_metric(metric: Metric, with_unit: bool = False) -> str:
    text = _scalar(metric.value)
    if metric.unit == "%":
        return f"{text}%"
    if with_unit and metric.unit:
        return f"{text} {metric.unit}"
    return text


def _humanize(name: str) -> str:
    """ "q1_late_delivery_pct_max" -> "Late delivery pct max" (as humanize() in the interface)."""
    text = re.sub(r"^q\d+_", "", name).replace("_", " ")
    return text[:1].upper() + text[1:]


def _duration(ms: int) -> str:
    if ms < 1000:
        return f"{ms} ms"
    seconds = max(0, round(ms / 1000))
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60} s"
