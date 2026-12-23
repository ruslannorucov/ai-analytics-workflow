"""Render a report as a PowerPoint deck (python-pptx).

The deck follows the same order as the PDF and the Report tab (answer first): a
title slide, the summary with the key numbers, one slide per figure, the findings,
the recommendations and possible causes, then how it was made. A figure is a
native PowerPoint chart built from the stored rows (not a picture), so it can be
restyled or edited in PowerPoint; the slide title is the chart's message.

A final report adds the Report Agent's summary and takeaways in front, then the
slides of each result after a divider slide.

Slides are 16:9 and built on the blank layout with our own text boxes, so they look
the same in PowerPoint, Keynote and Google Slides. Text is kept short (the exports
come from the same report the interface shows); the full SQL and data are in the
PDF appendix and the Excel export.
"""

import io

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.dml import MSO_LINE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from app.models.agent_outputs import ChartSpec, QueryOutput

from .charts import chart_caption, chart_colors, chart_series
from .content import FinalReportContent, ReportContent
from .text import (
    evidence_text,
    format_metric,
    humanize,
    meta,
    paragraphs,
    quality_notes,
)

APP_NAME = "AI Analytics Workflow"

TEXT = RGBColor(0x13, 0x18, 0x15)
MUTED = RGBColor(0x56, 0x61, 0x5B)
PRIMARY = RGBColor(0x0F, 0x7A, 0x50)
SURFACE = RGBColor(0xF2, 0xF5, 0xF3)
BORDER = RGBColor(0xE1, 0xE6, 0xE3)
GRID = RGBColor(0xE1, 0xE6, 0xE3)
OK_SOFT = RGBColor(0xE6, 0xF5, 0xEC)

WIDTH, HEIGHT = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.6)
BODY_TOP = Inches(1.75)
ITEMS_PER_SLIDE = 4  # findings, takeaways, causes: more go to a next slide
LINE_MARKERS = 40  # a line with more points than this has no markers (as the PDF)


def render_report_pptx(content: ReportContent) -> bytes:
    deck = _Deck(content.dataset_name)
    deck.title_slide("ANALYTICS REPORT", content.insight.headline, content.question, " · ".join(meta(content)))
    deck.result_slides(content, first_figure=1)
    deck.method_slide(content, "How this report was made")
    return deck.save()


def render_final_pptx(content: FinalReportContent) -> bytes:
    deck = _Deck(content.dataset_name)
    labels = {section.seq: section.label for section in content.sections}
    info = [content.dataset_name, f"{len(content.sections)} results", f"{content.created_at:%d %b %Y}",
            f"Version {content.version}"]
    deck.title_slide("FINAL REPORT", content.headline, content.brief, " · ".join(info))
    summary = paragraphs(content.summary)
    if content.unmatched:
        summary.append(f"Not found in the results, check before using: {', '.join(content.unmatched)}")
    deck.text_slide("SUMMARY", "The overall answer", summary)
    items = []
    for statement, seqs in content.takeaways:
        sources = "; ".join(f"Result {n}: {labels[n]}" for n in seqs if n in labels)
        items.append((statement, f"From: {sources}" if sources else ""))
    deck.item_slides("KEY TAKEAWAYS", "Key takeaways", items)
    if content.recommendations or content.next_questions:
        deck.two_lists_slide("WHAT TO DO", "Recommendations", content.recommendations,
                             "Questions to ask next", content.next_questions)
    figure = 1
    for section in content.sections:
        question = section.content.question if section.content.question != section.label else ""
        deck.title_slide(f"RESULT {section.seq}", section.label, question, section.content.insight.headline,
                         divider=True)
        figure = deck.result_slides(section.content, first_figure=figure, title_slide=False)
    for section in content.sections:
        deck.method_slide(section.content, f"How result {section.seq} was made")
    return deck.save()


class _Deck:
    def __init__(self, dataset_name: str):
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = WIDTH, HEIGHT
        self.footer = f"{APP_NAME} · {dataset_name}"

    def save(self) -> bytes:
        buffer = io.BytesIO()
        self.prs.save(buffer)
        return buffer.getvalue()

    # -- slide kinds ------------------------------------------------------------------------

    def title_slide(self, eyebrow: str, title: str, subtitle: str, info: str, divider: bool = False) -> None:
        slide = self._blank()
        bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(0.25), HEIGHT)
        _fill(bar, PRIMARY)
        top = Inches(2.0 if not divider else 2.3)
        self._text(slide, eyebrow, MARGIN + Inches(0.3), top, size=14, bold=True, color=PRIMARY)
        self._text(slide, title, MARGIN + Inches(0.3), top + Inches(0.5), height=Inches(1.6), size=34 if not divider
                   else 30, bold=True)
        self._text(slide, subtitle, MARGIN + Inches(0.3), top + Inches(2.2), height=Inches(1.0), size=18, color=MUTED)
        self._text(slide, info, MARGIN + Inches(0.3), top + Inches(3.3), height=Inches(0.9), size=14,
                   color=TEXT if divider else MUTED, bold=divider)
        self._footer(slide)

    def result_slides(self, content: ReportContent, first_figure: int, title_slide: bool = True) -> int:
        """Summary, figures, findings, recommendations and possible causes of one result."""
        report = content.insight
        self.summary_slide(content)
        queries = {q.purpose: q for q in content.analysis.queries} if content.analysis else {}
        figure = first_figure
        for spec in content.charts:
            query = queries.get(spec.query)
            if query is not None:
                self.figure_slide(figure, spec, query)
                figure += 1
        findings = [(f.statement, f"Calculated from: {evidence_text(f.evidence, content)}")
                    for f in report.verified_findings]
        if not findings:
            findings = [("No finding could be verified with the data.", "")]
        self.item_slides("KEY FINDINGS", "What the data shows", findings)
        gaps = [f"{gap.request}. {gap.reason}" for gap in content.gaps]
        if report.recommendations or gaps:
            self.two_lists_slide("WHAT TO DO", "Recommendations", list(report.recommendations),
                                 "Not possible yet", gaps)
        if report.hypotheses:
            causes = [(f"{h.statement} ({h.confidence.value} confidence)", f"How to check: {h.how_to_verify}")
                      for h in report.hypotheses]
            self.item_slides("POSSIBLE CAUSES TO CHECK", "Explanations the data does not prove", causes)
        return figure

    def summary_slide(self, content: ReportContent) -> None:
        slide = self._slide("SUMMARY", content.insight.headline)
        top = BODY_TOP
        metrics = content.key_metrics
        if metrics:
            gap = Inches(0.25)
            width = (WIDTH - 2 * MARGIN - gap * (len(metrics) - 1)) / len(metrics)
            for i, metric in enumerate(metrics):
                left = MARGIN + i * (width + gap)
                tile = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, Inches(1.25))
                tile.adjustments[0] = 0.08
                _fill(tile, SURFACE, BORDER)
                self._text(slide, format_metric(metric), left + Inches(0.2), top + Inches(0.12), width=width - Inches(0.4),
                           height=Inches(0.55), size=26, bold=True)
                self._text(slide, metric.description or humanize(metric.name), left + Inches(0.2), top + Inches(0.68),
                           width=width - Inches(0.4), height=Inches(0.5), size=12, color=MUTED)
            top += Inches(1.55)
        if content.status.value == "needs_review":
            self._text(slide, "Check this result before you use it.", MARGIN, top, height=Inches(0.4), size=14,
                       bold=True, color=RGBColor(0xB4, 0x50, 0x0B))
            top += Inches(0.45)
        self._paragraphs(slide, paragraphs(content.insight.answer), top, size=16)
        self._footer(slide)

    def figure_slide(self, number: int, spec: ChartSpec, query: QueryOutput) -> None:
        slide = self._slide(f"FIGURE {number}", spec.title)
        top = BODY_TOP
        if spec.caption:
            self._text(slide, spec.caption, MARGIN, top - Inches(0.15), height=Inches(0.5), size=15, color=MUTED)
            top += Inches(0.45)
        chart_height = HEIGHT - top - Inches(1.0)
        labels, series = chart_series(spec, query)
        data = CategoryChartData()
        data.categories = labels
        for name, values in series:
            data.add_series(name, values)
        kind = {
            "line": XL_CHART_TYPE.LINE_MARKERS if len(labels) <= LINE_MARKERS else XL_CHART_TYPE.LINE,
            "bar": XL_CHART_TYPE.COLUMN_CLUSTERED,
            "hbar": XL_CHART_TYPE.BAR_CLUSTERED,
        }[spec.type]
        chart = slide.shapes.add_chart(kind, MARGIN, top, WIDTH - 2 * MARGIN, chart_height, data).chart
        _style_chart(chart, spec, series, *chart_colors(spec, query))
        self._text(slide, chart_caption(spec, query), MARGIN, HEIGHT - Inches(0.95), height=Inches(0.35), size=11,
                   color=MUTED)
        self._footer(slide)

    def item_slides(self, eyebrow: str, title: str, items: list[tuple[str, str]]) -> None:
        """Statements with a note under each (findings, takeaways, causes), a few per slide."""
        for start in range(0, len(items), ITEMS_PER_SLIDE):
            part = items[start:start + ITEMS_PER_SLIDE]
            slide = self._slide(eyebrow, title if start == 0 else f"{title} (continued)")
            top = BODY_TOP
            height = (HEIGHT - BODY_TOP - Inches(0.9)) / ITEMS_PER_SLIDE
            for statement, note in part:
                box = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, MARGIN, top, Inches(0.07), height - Inches(0.15))
                _fill(box, PRIMARY)
                self._text(slide, statement, MARGIN + Inches(0.25), top, width=WIDTH - 2 * MARGIN - Inches(0.25),
                           height=Inches(0.7), size=17)
                if note:
                    self._text(slide, note, MARGIN + Inches(0.25), top + Inches(0.72),
                               width=WIDTH - 2 * MARGIN - Inches(0.25), height=height - Inches(0.9), size=12,
                               color=MUTED)
                top += height
            self._footer(slide)

    def text_slide(self, eyebrow: str, title: str, texts: list[str]) -> None:
        slide = self._slide(eyebrow, title)
        self._paragraphs(slide, texts, BODY_TOP, size=17)
        self._footer(slide)

    def two_lists_slide(self, eyebrow: str, left_title: str, left: list[str], right_title: str,
                        right: list[str]) -> None:
        """Recommendations next to what is not possible yet (or next questions); one list fills the slide."""
        lists = [(t, items) for t, items in ((left_title, left), (right_title, right)) if items]
        slide = self._slide(eyebrow, lists[0][0] if len(lists) == 1 else f"{left_title} and {right_title.lower()}")
        gap = Inches(0.5)
        width = (WIDTH - 2 * MARGIN - gap * (len(lists) - 1)) / len(lists)
        for i, (heading, items) in enumerate(lists):
            left_edge = MARGIN + i * (width + gap)
            top = BODY_TOP
            if len(lists) > 1:  # with one list the slide title says it
                self._text(slide, heading.upper(), left_edge, BODY_TOP - Inches(0.1), width=width,
                           height=Inches(0.4), size=12, bold=True, color=MUTED)
                top += Inches(0.35)
            self._bullets(slide, items, left_edge, top, width, size=16)
        self._footer(slide)

    def method_slide(self, content: ReportContent, title: str) -> None:
        """Approach and data quality side by side; the SQL and data stay in the PDF appendix and Excel."""
        slide = self._slide("APPENDIX", title)
        width = (WIDTH - 2 * MARGIN - Inches(0.5)) / 2
        steps = [f"{step.step_id}. {step.task}" for step in content.plan.steps] if content.plan else []
        self._text(slide, "APPROACH", MARGIN, BODY_TOP - Inches(0.1), width=width, height=Inches(0.4), size=12,
                   bold=True, color=MUTED)
        self._bullets(slide, steps or ["The plan was not recorded."], MARGIN, BODY_TOP + Inches(0.35), width,
                      size=13, bullet=False)
        notes = quality_notes(content) + list(content.insight.limitations)
        right = MARGIN + width + Inches(0.5)
        self._text(slide, "DATA QUALITY AND LIMITATIONS", right, BODY_TOP - Inches(0.1), width=width,
                   height=Inches(0.4), size=12, bold=True, color=MUTED)
        self._bullets(slide, notes or ["No data quality problems were found."], right, BODY_TOP + Inches(0.35),
                      width, size=13)
        details = [f"AI model: {content.model}", f"Run {str(content.run_id)[:8]}",
                   f"{content.created_at:%Y-%m-%d %H:%M} UTC"]
        if content.analysis is not None:
            details.append(f"{len(content.analysis.queries)} queries, read-only")
        if content.edit_version:
            details.append(f"Charts edited (version {content.edit_version}), numbers unchanged")
        self._text(slide, " · ".join(details) + ". SQL and data: the PDF appendix and the Excel export.", MARGIN,
                   HEIGHT - Inches(1.0), height=Inches(0.4), size=11, color=MUTED)
        self._footer(slide)

    # -- building blocks --------------------------------------------------------------------

    def _blank(self):
        return self.prs.slides.add_slide(self.prs.slide_layouts[6])

    def _slide(self, eyebrow: str, title: str):
        slide = self._blank()
        self._text(slide, eyebrow, MARGIN, Inches(0.45), height=Inches(0.35), size=12, bold=True, color=PRIMARY)
        self._text(slide, title, MARGIN, Inches(0.78), height=Inches(0.95), size=26, bold=True)
        return slide

    def _footer(self, slide) -> None:
        number = len(self.prs.slides)
        line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, MARGIN, HEIGHT - Inches(0.5), WIDTH - MARGIN, HEIGHT - Inches(0.5))
        line.line.color.rgb = BORDER
        line.line.width = Pt(0.75)
        self._text(slide, self.footer, MARGIN, HEIGHT - Inches(0.45), width=Inches(9), height=Inches(0.3), size=10,
                   color=MUTED)
        self._text(slide, str(number), WIDTH - MARGIN - Inches(1), HEIGHT - Inches(0.45), width=Inches(1),
                   height=Inches(0.3), size=10, color=MUTED, align=PP_ALIGN.RIGHT)

    def _text(self, slide, text: str, left, top, *, width=None, height=Inches(0.5), size=14, bold=False, color=TEXT,
              align=PP_ALIGN.LEFT):
        box = slide.shapes.add_textbox(left, top, width or (WIDTH - left - MARGIN), height)
        frame = box.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE  # PowerPoint shrinks text that does not fit
        _margins(frame)
        paragraph = frame.paragraphs[0]
        paragraph.alignment = align
        run = paragraph.add_run()
        run.text = text
        _font(run.font, size, bold, color)
        return box

    def _paragraphs(self, slide, texts: list[str], top, size: int) -> None:
        box = slide.shapes.add_textbox(MARGIN, top, WIDTH - 2 * MARGIN, HEIGHT - top - Inches(0.8))
        frame = box.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        _margins(frame)
        for i, text in enumerate(texts):
            paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            paragraph.space_after = Pt(10)
            run = paragraph.add_run()
            run.text = text
            _font(run.font, size, False, TEXT)

    def _bullets(self, slide, items: list[str], left, top, width, size: int, bullet: bool = True) -> None:
        box = slide.shapes.add_textbox(left, top, width, HEIGHT - top - Inches(1.1))
        frame = box.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        _margins(frame)
        for i, item in enumerate(items):
            paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            paragraph.space_after = Pt(8)
            run = paragraph.add_run()
            run.text = f"• {item}" if bullet else item
            _font(run.font, size, False, TEXT)


def _style_chart(chart, spec: ChartSpec, series: list[tuple[str, list[float | None]]], series_hex: list[str],
                 bar_hex: list[str] | None) -> None:
    """Our colours (as on screen), recessive axes and grid, a legend only for 2 or 3 series, a zero-based axis."""
    chart.has_title = False  # the slide title states the message
    chart.font.size = Pt(12)
    chart.font.color.rgb = MUTED
    chart.has_legend = len(series) > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
    plot = chart.plots[0]
    if spec.type != "line":
        plot.gap_width = 60
    for i, s in enumerate(plot.series):
        color = RGBColor.from_string(series_hex[i].lstrip("#"))
        if spec.type == "line":
            s.format.line.color.rgb = color
            s.format.line.width = Pt(2.25)
            s.smooth = False
            if spec.y[i] == spec.benchmark:
                s.format.line.dash_style = MSO_LINE.DASH
                s.marker.style = XL_MARKER_STYLE.NONE
            elif s.marker is not None:
                s.marker.format.fill.solid()
                s.marker.format.fill.fore_color.rgb = color
                s.marker.format.line.color.rgb = color
        else:
            s.format.fill.solid()
            s.format.fill.fore_color.rgb = color
    if bar_hex and spec.type != "line":  # one colour per bar: by value, highlight, positive/negative
        plot.vary_by_categories = False
        for index, hex_color in enumerate(bar_hex):
            point = plot.series[0].points[index].format
            point.fill.solid()
            point.fill.fore_color.rgb = RGBColor.from_string(hex_color.lstrip("#"))
    values = [v for _, vs in series for v in vs if v is not None]
    axis = chart.value_axis
    axis.has_major_gridlines = True
    axis.major_gridlines.format.line.color.rgb = GRID
    axis.format.line.fill.background()
    axis.tick_labels.font.size = Pt(11)
    if values and min(values) >= 0:
        axis.minimum_scale = 0
    category = chart.category_axis
    category.format.line.color.rgb = BORDER
    category.tick_labels.font.size = Pt(11)
    if spec.type == "hbar":
        category.reverse_order = True  # the first row on top, as in the report


def _fill(shape, color: RGBColor, line: RGBColor | None = None) -> None:
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = Pt(0.75)
    shape.shadow.inherit = False


def _font(font, size: int, bold: bool, color: RGBColor) -> None:
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = color


def _margins(frame) -> None:
    frame.margin_left = frame.margin_right = Emu(0)
    frame.margin_top = frame.margin_bottom = Emu(0)
