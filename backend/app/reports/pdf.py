"""Render a run's report as a PDF file (ReportLab).

ReportLab's "Platypus" layout engine works like a word processor: we hand it a
list of flowables (paragraphs, tables, spacers) and it breaks them into pages.
The layout follows the "answer first" convention of business reports (BLUF,
the pyramid principle): title, the question as subtitle, key numbers, a short
summary, figures that each state their message, findings and recommendations.
How the report was made (approach, calculations, data quality, SQL, run
details) follows in an appendix on its own page. The Report tab in the
interface shows the same sections in the same order.

Fonts: the built-in PDF fonts know only Western European letters, but answers
can be in Azerbaijani (ə, ş, ğ, ı) or other languages, so we embed Noto Sans
(SIL Open Font License, see fonts/OFL.txt).
"""

import datetime as dt
import io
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
    HRFlowable,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from app.models.agent_outputs import ChartSpec, JsonScalar, Metric, QueryOutput
from app.models.enums import RunStatus

from .charts import chart_caption, draw_chart
from .content import FinalReportContent, ReportContent
from .text import duration as _duration
from .text import evidence_text
from .text import format_metric as _format_metric
from .text import humanize as _humanize
from .text import meta as _meta
from .text import paragraphs as _paragraphs
from .text import quality_notes as _quality_notes
from .text import scalar as _scalar

APP_NAME = "AI Analytics Workflow"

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
        "body_tight": ParagraphStyle("body_tight", parent=base, spaceAfter=2),
        "title": ParagraphStyle("title", parent=base, fontName="Sans-Bold", fontSize=18, leading=23, spaceAfter=6),
        "subtitle": ParagraphStyle("subtitle", parent=base, fontSize=11.5, leading=16, textColor=MUTED, spaceAfter=6),
        "h2": ParagraphStyle(
            "h2", parent=base, fontName="Sans-Bold", fontSize=12, leading=16, spaceBefore=12, spaceAfter=6,
            keepWithNext=1,
        ),
        "h3": ParagraphStyle(
            "h3", parent=base, fontName="Sans-Bold", fontSize=10, spaceBefore=6, spaceAfter=3, keepWithNext=1
        ),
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


def report_filename(content: ReportContent, extension: str = "pdf") -> str:
    return f"analytics-report-{content.created_at:%Y-%m-%d}-{str(content.run_id)[:8]}.{extension}"


def final_filename(content: FinalReportContent, extension: str = "pdf") -> str:
    return f"final-report-{content.created_at:%Y-%m-%d}-{str(content.analysis_id)[:8]}-v{content.version}.{extension}"


def render_final_pdf(content: FinalReportContent, generated_at: dt.datetime | None = None) -> bytes:
    """The final report: the Report Agent's overall answer, one part per result, one appendix."""
    _register_fonts()
    generated_at = generated_at or dt.datetime.now(dt.UTC)
    s = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=20 * mm,
        title=content.headline, author=APP_NAME, subject=content.brief, creator=APP_NAME,
    )
    width = doc.width
    labels = {section.seq: section.label for section in content.sections}
    meta = [content.dataset_name, f"{len(content.sections)} results", f"{content.created_at:%d %b %Y}",
            f"Version {content.version}"]
    story: list = [
        Paragraph("FINAL REPORT", s["eyebrow"]),
        Paragraph(_text(content.headline), s["title"]),
        Paragraph(_text(content.brief), s["subtitle"]),
        Paragraph(" · ".join(_text(part) for part in meta), s["small"]),
        Spacer(0, 6),
        HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=10),
        Paragraph("Summary", s["h2"]),
    ]
    story += [Paragraph(_text(p), s["body"]) for p in _paragraphs(content.summary)]
    if content.unmatched:
        note = f"Not found in the results, check before using: {', '.join(content.unmatched)}"
        story.append(Paragraph(_text(note), s["small"]))
    story.append(Paragraph("Key takeaways", s["h2"]))
    for statement, seqs in content.takeaways:
        sources = "; ".join(f"Result {n}: {labels[n]}" for n in seqs if n in labels)
        parts = [Paragraph(_text(statement), s["body_tight"])]
        if sources:
            parts.append(Paragraph(f"From: {_text(sources)}", s["small"]))
        story.append(_marked(parts, width, OK, OK_SOFT))
    if content.recommendations:
        story += [Paragraph("Recommendations", s["h2"]), _bullets(content.recommendations, s["body"])]
    if content.next_questions:
        story += [Paragraph("Questions to ask next", s["h2"]), _bullets(content.next_questions, s["body"])]

    figure = 1
    for section in content.sections:
        story += [
            PageBreak(),
            Paragraph(f"RESULT {section.seq}", s["eyebrow"]),
            Paragraph(_text(section.label), s["title"]),
            *([Paragraph(_text(section.content.question), s["subtitle"])]
              if section.content.question != section.label else []),
            HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=8),
            Paragraph(f"<b>{_text(section.content.insight.headline)}</b>", s["body"]),
        ]
        body, figure = _result_story(section.content, s, width, figure, summary_title="Answer")
        story += body

    story += [
        PageBreak(),
        Paragraph("APPENDIX", s["eyebrow"]),
        Paragraph("How this report was made", s["title"]),
        Paragraph(
            "Each result was calculated by its own run of the agents: the Orchestrator planned it, the SQL &amp; "
            "Data Agent queried the approved data (read-only) and computed every number with code, and the "
            "Insight Agent wrote its report. The Report Agent wrote the summary, takeaways and recommendations "
            f"from those results ({_text(content.model)}); our code checked their numbers against the results.",
            s["small"],
        ),
    ]
    for section in content.sections:
        story.append(Paragraph(f"Result {section.seq}: {_text(section.label)}", s["h2"]))
        story += _method_story(section.content, s, width, lambda title: Paragraph(_text(title), s["h3"]))
        story.append(_run_details(section.content, s, width))
    footer = (f"{APP_NAME} · Final report v{content.version} · Analysis {str(content.analysis_id)[:8]} · "
              f"Generated {generated_at:%Y-%m-%d %H:%M} UTC")
    doc.build(story, canvasmaker=_numbered_canvas(footer))
    return buffer.getvalue()


# -- the report -------------------------------------------------------------------------


def _report_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float) -> list:
    """The report itself: the answer first, the way it was made in the appendix (BLUF order)."""
    story: list = [
        Paragraph("ANALYTICS REPORT", s["eyebrow"]),
        Paragraph(_text(content.insight.headline), s["title"]),
        Paragraph(_text(content.question), s["subtitle"]),
        Paragraph(" · ".join(_text(part) for part in _meta(content)), s["small"]),
        Spacer(0, 6),
        HRFlowable(width="100%", thickness=0.6, color=BORDER, spaceAfter=10),
    ]
    body, _ = _result_story(content, s, width)
    return story + body


def _result_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float, first_figure: int = 1,
                  summary_title: str = "Summary") -> tuple[list, int]:
    """One result: key numbers, summary, figures, findings, recommendations, gaps and possible causes.

    Returns the flowables and the number of the next figure (figures are numbered
    across a final report).
    """
    report = content.insight
    story: list = []
    if content.status is RunStatus.NEEDS_REVIEW:
        note = "Check this result before you use it."
        if content.review_note:
            note += f" {content.review_note}"
        story += [_box([Paragraph(_text(note), s["body"])], width, WAIT_SOFT, WAIT), Spacer(0, 10)]

    metrics = content.key_metrics
    if metrics:
        story += [_metric_tiles(metrics, s, width), Spacer(0, 4)]

    story.append(Paragraph(summary_title, s["h2"]))
    story += [Paragraph(_text(p), s["body"]) for p in _paragraphs(report.answer)]

    queries = {q.purpose: q for q in content.analysis.queries} if content.analysis else {}
    number = first_figure
    for spec in content.charts:
        query = queries.get(spec.query)
        if query is not None:
            story.append(_chart_block(number, spec, query, s, width))
            number += 1

    story.append(Paragraph("Key findings", s["h2"]))
    if not report.verified_findings:
        story.append(Paragraph("No finding could be verified with the data.", s["small"]))
    for finding in report.verified_findings:
        story.append(
            _marked(
                [
                    Paragraph(_text(finding.statement), s["body_tight"]),
                    Paragraph(f"Calculated from: {_text(evidence_text(finding.evidence, content))}", s["small"]),
                ],
                width,
                OK,
                OK_SOFT,
            )
        )

    if report.recommendations:
        story += [Paragraph("Recommendations", s["h2"]), _bullets(report.recommendations, s["body"])]

    if content.gaps:
        story += [
            Paragraph("Not possible yet", s["h2"]),
            _bullets([f"{gap.request}. {gap.reason}" for gap in content.gaps], s["body"]),
        ]

    if report.hypotheses:
        story.append(Paragraph("Possible causes to check", s["h2"]))
        story.append(Paragraph("Explanations that fit the results but that the data does not prove.", s["small"]))
        story.append(Spacer(0, 4))
        for h in report.hypotheses:
            story.append(
                _marked(
                    [
                        Paragraph(
                            f"{_text(h.statement)} <font color='{HYP.hexval()}' size='8.5'>"
                            f"· {h.confidence.value} confidence</font>",
                            s["body_tight"],
                        ),
                        Paragraph(f"<b>Why:</b> {_text(h.rationale)}", s["small"]),
                        Paragraph(f"<b>How to check:</b> {_text(h.how_to_verify)}", s["small"]),
                    ],
                    width,
                    HYP,
                    HYP_SOFT,
                )
            )
    return story, number




def _chart_block(number: int, spec: ChartSpec, query: QueryOutput, s: dict[str, ParagraphStyle],
                 width: float) -> KeepTogether:
    """Figure n: the message as title, one sentence to read it by, the chart, then its source."""
    parts: list = [
        Paragraph(f"<font color='{MUTED.hexval()}'>Figure {number}</font>  {_text(spec.title)}", s["h3"]),
    ]
    if spec.caption:
        parts.append(Paragraph(_text(spec.caption), s["body_tight"]))
    parts += [
        Spacer(0, 4),
        draw_chart(spec, query, width),
        Paragraph(_text(chart_caption(spec, query)), s["small"]),
        Spacer(0, 8),
    ]
    return KeepTogether(parts)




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


# -- appendix: how the report was made ------------------------------------------------------


def _appendix_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float) -> list:
    """Method, calculations, data quality and notes: after the report, on a page of their own."""
    story: list = [
        PageBreak(),
        Paragraph("APPENDIX", s["eyebrow"]),
        Paragraph("How this report was made", s["title"]),
        Paragraph(
            "Three AI agents worked on this question. The Orchestrator planned the analysis, the SQL &amp; Data "
            "Agent queried the approved data (read-only) and computed every number with code, and the Insight "
            "Agent wrote the report from those results. Each number in the report was checked against the "
            "computed results.",
            s["small"],
        ),
        Spacer(0, 4),
    ]
    section = _Sections(s)
    story += _method_story(content, s, width, section.next)
    report = content.insight
    if report.follow_up_questions:
        story += [section.next("Questions to ask next"), _bullets(report.follow_up_questions, s["body"])]
    story += [section.next("Run details"), _run_details(content, s, width)]
    return story


def _method_story(content: ReportContent, s: dict[str, ParagraphStyle], width: float, heading) -> list:
    """How one result was made: approach, calculations, data quality and limitations, queries."""
    report = content.insight
    story: list = []
    plan = content.plan
    if plan is not None:
        story.append(heading("Approach"))
        story.append(Paragraph(f"<b>Objective:</b> {_text(plan.objective)}", s["body"]))
        story.append(_bullets([f"{step.step_id}. {step.task}" for step in plan.steps], s["body"], bullet=False))
        if plan.assumptions:
            story += [Paragraph("<b>Assumptions</b>", s["body"]), _bullets(plan.assumptions, s["body"])]
        if plan.relationship_checks:
            story.append(Paragraph("<b>Relationships checked</b>", s["body"]))
            story.append(_bullets(
                [f"{c.first_measure} vs {c.second_measure}, across {c.across}" for c in plan.relationship_checks],
                s["body"],
            ))

    analysis = content.analysis
    if analysis is not None and analysis.metrics:
        story += [
            heading("Calculations"),
            Paragraph("Every metric was computed by code from the query results, not by the AI model.", s["small"]),
            Spacer(0, 4),
            _metrics_table(analysis.metrics, s, width),
        ]

    notes = _quality_notes(content) + list(report.limitations) + (list(analysis.notes) if analysis else [])
    if notes:
        story += [heading("Data quality and limitations"), _bullets(notes, s["body"])]

    if analysis is not None and analysis.queries:
        story.append(heading("Queries"))
        for number, query in enumerate(analysis.queries, start=1):
            story += _query_section(number, query, s, width)
    return story


class _Sections:
    """Numbers the appendix sections A, B, C ... in the order they appear."""

    def __init__(self, styles: dict[str, ParagraphStyle]):
        self._styles = styles
        self._count = 0

    def next(self, title: str) -> Paragraph:
        letter = chr(ord("A") + self._count)
        self._count += 1
        return Paragraph(f"{letter}. {_text(title)}", self._styles["h2"])




def _run_details(content: ReportContent, s: dict[str, ParagraphStyle], width: float) -> Table:
    rows = [
        ("Data", content.dataset_name),
        ("Run", str(content.run_id)),
        ("Started", f"{content.created_at:%Y-%m-%d %H:%M} UTC"),
        ("Status", content.status.value.replace("_", " ")),
        ("AI model", content.model),
    ]
    if content.duration_ms is not None:
        rows.append(("Duration", _duration(content.duration_ms)))
    if content.analysis is not None:
        rows.append(("Result rows", f"{sum(q.row_count for q in content.analysis.queries):,}"))
    if content.total_tokens:
        rows.append(("Tokens", f"{content.total_tokens:,}"))
    if content.edit_version:
        rows.append(("Edits", f"Charts edited by a person (version {content.edit_version}); the numbers are unchanged."))
    data = [[Paragraph(_text(k), s["cell_head"]), Paragraph(_text(v), s["cell"])] for k, v in rows]
    table = Table(data, colWidths=[width * 0.22, width * 0.78])
    table.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return table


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






def _cell(value: JsonScalar) -> str:
    text = _scalar(value)
    return text if len(text) <= MAX_CELL_CHARS else text[: MAX_CELL_CHARS - 1] + "…"







