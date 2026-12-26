"""Render a report as an Excel workbook (openpyxl): the report, its numbers and its data.

Sheets, in order:

    Report        the report as text (answer first), like the PDF
    Metrics       every metric our code computed, with its value as a number
    Q1, Q2 ...    the rows of each query as an Excel table (filter, sort), with the
                  report's figures for that query as native Excel charts beside it
    SQL           the SQL that ran, as text
    Data quality  the Data Quality Agent's checks and the limitations
    About         run details: data, model, time, tokens, edits

A final report starts with a "Final report" sheet (the Report Agent's text) and
puts each result's sheets after it with an "R1 ", "R2 " ... prefix; Metrics, SQL and
Data quality are shared, with a Result column.

Rows: the run keeps the rows it showed and charted (QueryOutput.rows_for_charts,
up to CHART_ROWS), not every row of a large result; each data sheet says how many
of how many rows it has. Text that starts with "=", "+", "-" or "@" is written as
text, never as a formula (no CSV/formula injection from data).
"""

import io
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.marker import DataPoint
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from app.models.agent_outputs import JsonScalar, QueryOutput

from .charts import Plot, bar_colors, plot
from .content import FinalReportContent, ReportContent
from .text import (
    evidence_text,
    format_metric,
    humanize,
    meta,
    paragraphs,
    quality_notes,
)

GREEN = "0F7A50"
MUTED = "56615B"
SURFACE = PatternFill("solid", fgColor="F2F5F3")
TITLE = Font(bold=True, size=16)
HEAD = Font(bold=True, size=12)
EYEBROW = Font(bold=True, size=9, color=GREEN)
NOTE = Font(size=9, color=MUTED)
BOLD = Font(bold=True)
CODE = Font(name="Consolas", size=10)
WRAP = Alignment(wrap_text=True, vertical="top")
CHART_COLUMNS = 11  # the width of a chart, in columns
TEXT_WIDTH = 110  # the text column of report sheets
_FORMULA_START = ("=", "+", "-", "@")
_SHEET_CHARS = re.compile(r"[\[\]:*?/\\]")


def render_report_xlsx(content: ReportContent) -> bytes:
    book = _Book()
    book.report_sheet("Report", content, "ANALYTICS REPORT")
    book.result_sheets(content, prefix="", result=None)
    book.shared_sheets([(None, content)])
    book.about_sheet([(None, content)])
    return book.save()


def render_final_xlsx(content: FinalReportContent) -> bytes:
    book = _Book()
    book.final_sheet(content)
    for section in content.sections:
        book.report_sheet(f"R{section.seq} Report", section.content, f"RESULT {section.seq}: {section.label}")
        book.result_sheets(section.content, prefix=f"R{section.seq} ", result=section.seq)
    book.shared_sheets([(section.seq, section.content) for section in content.sections])
    book.about_sheet([(section.seq, section.content) for section in content.sections])
    return book.save()


class _Book:
    def __init__(self):
        self.wb = Workbook()
        self.wb.remove(self.wb.active)
        self.names: set[str] = set()

    def save(self) -> bytes:
        buffer = io.BytesIO()
        self.wb.save(buffer)
        return buffer.getvalue()

    def sheet(self, title: str):
        name = _sheet_name(title, self.names)
        self.names.add(name.lower())
        return self.wb.create_sheet(name)

    # -- sheets ----------------------------------------------------------------------------

    def final_sheet(self, content: FinalReportContent) -> None:
        ws = self._text_sheet("Final report")
        labels = {section.seq: section.label for section in content.sections}
        info = [content.dataset_name, f"{len(content.sections)} results", f"{content.created_at:%d %b %Y}",
                f"Version {content.version}"]
        lines: list[tuple[str, Font | None]] = [
            ("FINAL REPORT", EYEBROW), (content.headline, TITLE), (content.brief, None),
            (" · ".join(info), NOTE), ("", None), ("Summary", HEAD),
        ]
        lines += [(p, None) for p in paragraphs(content.summary)]
        if content.unmatched:
            lines.append((f"Not found in the results, check before using: {', '.join(content.unmatched)}", NOTE))
        lines += [("", None), ("Key takeaways", HEAD)]
        for statement, seqs in content.takeaways:
            lines.append((f"• {statement}", None))
            sources = "; ".join(f"Result {n}: {labels[n]}" for n in seqs if n in labels)
            if sources:
                lines.append((f"   From: {sources}", NOTE))
        lines += _list_lines("Recommendations", content.recommendations)
        lines += _list_lines("Questions to ask next", content.next_questions)
        lines += [("", None), ("Results", HEAD)]
        lines += [(f"Result {s.seq}: {s.label} (sheet \"R{s.seq} Report\")", None) for s in content.sections]
        _write_lines(ws, lines)

    def report_sheet(self, title: str, content: ReportContent, eyebrow: str) -> None:
        ws = self._text_sheet(title)
        report = content.insight
        lines: list[tuple[str, Font | None]] = [
            (eyebrow, EYEBROW), (report.headline, TITLE), (content.question, None),
            (" · ".join(meta(content)), NOTE), ("", None),
        ]
        if content.status.value == "needs_review":
            lines += [("Check this result before you use it.", BOLD), ("", None)]
        metrics = content.key_metrics
        if metrics:
            lines.append(("Key numbers", HEAD))
            lines += [(f"{m.description or humanize(m.name)}: {format_metric(m, with_unit=True)}", None)
                      for m in metrics]
            lines.append(("", None))
        lines.append(("Summary", HEAD))
        lines += [(p, None) for p in paragraphs(report.answer)]
        figures = [f"Figure {n}: {c.title}" for n, c in enumerate(content.charts, start=1)]
        if figures:
            lines += [("", None), ("Figures (charts on the data sheets)", HEAD)] + [(f, None) for f in figures]
        lines += [("", None), ("Key findings", HEAD)]
        for finding in report.verified_findings:
            lines.append((f"• {finding.statement}", None))
            lines.append((f"   Calculated from: {evidence_text(finding.evidence, content)}", NOTE))
        if not report.verified_findings:
            lines.append(("No finding could be verified with the data.", NOTE))
        lines += _list_lines("Recommendations", list(report.recommendations))
        lines += _list_lines("Not possible yet", [f"{g.request}. {g.reason}" for g in content.gaps])
        if report.hypotheses:
            lines += [("", None), ("Possible causes to check", HEAD),
                      ("Explanations that fit the results but that the data does not prove.", NOTE)]
            for h in report.hypotheses:
                lines.append((f"• {h.statement} ({h.confidence.value} confidence)", None))
                lines.append((f"   How to check: {h.how_to_verify}", NOTE))
        lines += _list_lines("Questions to ask next", list(report.follow_up_questions))
        _write_lines(ws, lines)

    def result_sheets(self, content: ReportContent, prefix: str, result: int | None) -> None:
        """One sheet per query: its rows as an Excel table and the report's figures for it as charts."""
        if content.analysis is None:
            return
        figures = list(enumerate(content.charts, start=1))
        for number, query in enumerate(content.analysis.queries, start=1):
            ws = self.sheet(f"{prefix}Q{number} {query.purpose}")
            rows = query.rows_for_charts
            ws["A1"] = query.purpose
            ws["A1"].font = HEAD
            total = max(query.row_count, len(rows))
            note = (f"{len(rows):,} rows (all of them)." if len(rows) >= total else
                    f"The first {len(rows):,} of {total:,} rows: the run keeps these for the report. "
                    "Run the SQL on the SQL sheet for all rows.")
            ws["A2"] = note
            ws["A2"].font = NOTE
            if not rows or not query.columns:
                continue
            header = 4
            for col, name in enumerate(query.columns, start=1):
                ws.cell(header, col, _safe(name)).font = BOLD
            for r, row in enumerate(rows, start=header + 1):
                for col, name in enumerate(query.columns, start=1):
                    put_value(ws.cell(r, col), row.get(name))
            last = header + len(rows)
            ref = f"A{header}:{get_column_letter(len(query.columns))}{last}"
            table = Table(displayName=_table_name(prefix, number), ref=ref)
            table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
            ws.add_table(table)
            ws.freeze_panes = ws.cell(header + 1, 1)
            for col, name in enumerate(query.columns, start=1):
                width = max([len(str(name))] + [len(_text(row.get(name))) for row in rows[:200]])
                ws.column_dimensions[get_column_letter(col)].width = min(max(10, width + 2), 50)
            anchor_col = len(query.columns) + 2
            top = header
            for figure, spec in figures:
                if spec.query != query.purpose:
                    continue
                drawn = plot(spec, query)
                chart = (_line_per_category(ws, drawn, spec.x, top, anchor_col + CHART_COLUMNS) if drawn.by
                         else _chart(ws, spec, query, drawn, header, last))
                if chart is None:
                    continue
                chart.title = f"Figure {figure}: {spec.title}"
                ws.add_chart(chart, f"{get_column_letter(anchor_col)}{top}")
                top += max(20, len(drawn.labels) + 3) if drawn.by else 20

    def shared_sheets(self, results: list[tuple[int | None, ReportContent]]) -> None:
        """Metrics, SQL and data quality of every result (with a Result column in a final report)."""
        final = results[0][0] is not None if results else False
        lead = ["Result"] if final else []

        ws = self.sheet("Metrics")
        _header(ws, lead + ["Metric", "Description", "Value", "Unit"])
        for seq, content in results:
            for m in content.analysis.metrics if content.analysis else []:
                ws.append([_safe(v) for v in ([seq] if final else []) + [m.name, m.description or humanize(m.name)]]
                          + [m.value if not isinstance(m.value, str) else _safe(m.value), _safe(m.unit or "")])
        _widths(ws, lead + ["Metric", "Description", "Value", "Unit"], [32, 60, 16, 10])

        ws = self.sheet("SQL")
        _header(ws, lead + ["Query", "Purpose", "Rows", "SQL"])
        for seq, content in results:
            for number, q in enumerate(content.analysis.queries if content.analysis else [], start=1):
                ws.append(([seq] if final else []) + [number, _safe(q.purpose), q.row_count, _safe(q.sql)])
                ws.cell(ws.max_row, ws.max_column).font = CODE
                ws.cell(ws.max_row, ws.max_column).alignment = WRAP
        _widths(ws, lead + ["Query", "Purpose", "Rows", "SQL"], [8, 40, 10, 100])

        ws = self.sheet("Data quality")
        _header(ws, lead + ["Status", "Check", "Detail", "Recommendation"])
        for seq, content in results:
            for check in content.quality.checks if content.quality else []:
                ws.append([_safe(v) for v in ([seq] if final else []) +
                           [check.status, humanize(check.name), check.detail, check.recommendation or ""]])
            for note in content.insight.limitations:
                ws.append([_safe(v) for v in ([seq] if final else []) + ["limitation", "", note, ""]])
            if not content.quality and not content.insight.limitations:
                ws.append(([seq] if final else []) + ["", "", " ".join(quality_notes(content)) or "Not checked.", ""])
        _widths(ws, lead + ["Status", "Check", "Detail", "Recommendation"], [12, 28, 70, 50])

    def about_sheet(self, results: list[tuple[int | None, ReportContent]]) -> None:
        ws = self.sheet("About")
        _header(ws, ["Field", "Value"])
        for seq, c in results:
            if seq is not None:
                ws.append([f"Result {seq}", ""])
                ws.cell(ws.max_row, 1).font = BOLD
            rows = [("Data", c.dataset_name), ("Question", c.question), ("Run", str(c.run_id)),
                    ("Started", f"{c.created_at:%Y-%m-%d %H:%M} UTC"), ("Status", c.status.value.replace("_", " ")),
                    ("AI model", c.model), ("Tokens", c.total_tokens)]
            if c.edit_version:
                rows.append(("Edits", f"Charts edited by a person (version {c.edit_version}); the numbers are unchanged."))
            for key, value in rows:
                ws.append([key, _safe(value) if isinstance(value, str) else value])
        ws.append([])
        ws.append(["Made with", "AI Analytics Workflow. Every number was computed by code from read-only queries."])
        _widths(ws, ["Field", "Value"], [14, 100])

    def _text_sheet(self, title: str):
        ws = self.sheet(title)
        ws.column_dimensions["A"].width = TEXT_WIDTH
        ws.sheet_view.showGridLines = False
        return ws


# -- helpers --------------------------------------------------------------------------------------


def _chart(ws, spec, query: QueryOutput, drawn: Plot, header: int, last: int):
    """A native Excel chart of the figure's columns, read from the data on the sheet."""
    columns = query.columns
    if spec.x not in columns or any(c not in columns for c in spec.y):
        return None
    if spec.type == "line":
        chart = LineChart()
    else:
        chart = BarChart()
        chart.type = "bar" if spec.type == "hbar" else "col"
        chart.gapWidth = 60
        if spec.type == "hbar":
            chart.y_axis.scaling.orientation = "minMax"
            chart.x_axis.scaling.orientation = "maxMin"  # the first row on top
    last = last if spec.type == "line" else min(last, header + 15)  # as the report: at most 15 bars
    bar_hex = bar_colors(spec, query)
    for i, column in enumerate(spec.y):
        index = columns.index(column) + 1
        data = Reference(ws, min_col=index, min_row=header, max_row=last)
        chart.add_data(data, titles_from_data=True)
        series = chart.series[-1]
        color = drawn.series[i].color.lstrip("#").upper()
        if spec.type == "line":
            _style_line(series, color, drawn.series[i].dashed)
        else:
            series.graphicalProperties.solidFill = color
            series.graphicalProperties.line.solidFill = color
            for index, hex_color in enumerate(bar_hex or []):  # one colour per bar
                point = DataPoint(idx=index)
                point.graphicalProperties.solidFill = hex_color.lstrip("#").upper()
                point.graphicalProperties.line.solidFill = hex_color.lstrip("#").upper()
                series.dPt.append(point)
    categories = Reference(ws, min_col=columns.index(spec.x) + 1, min_row=header + 1, max_row=last)
    chart.set_categories(categories)
    chart.legend = chart.legend if len(spec.y) > 1 else None
    return _finish(chart)


def _line_per_category(ws, drawn: Plot, x: str, top: int, col: int):
    """A line per category (sales by month and branch): the rows of the sheet have one category under
    the other, so the chart reads its own small table, one column per line, to the right of it."""
    ws.cell(top, col, _safe(humanize(x))).font = BOLD
    for r, label in enumerate(drawn.labels, start=top + 1):
        ws.cell(r, col, _safe(label))
    chart = LineChart()
    last = top + len(drawn.labels)
    for c, line in enumerate(drawn.series, start=col + 1):
        ws.cell(top, c, _safe(line.name)).font = BOLD
        for r, value in enumerate(line.values, start=top + 1):
            ws.cell(r, c, value)
        chart.add_data(Reference(ws, min_col=c, min_row=top, max_row=last), titles_from_data=True)
        _style_line(chart.series[-1], line.color.lstrip("#").upper(), line.dashed)
    chart.set_categories(Reference(ws, min_col=col, min_row=top + 1, max_row=last))
    return _finish(chart)


def _style_line(series, color: str, dashed: bool) -> None:
    series.graphicalProperties.line.solidFill = color
    series.graphicalProperties.line.width = 28575  # 2.25 pt
    series.smooth = False
    if dashed:
        series.graphicalProperties.line.dashStyle = "dash"


def _finish(chart):
    chart.y_axis.delete = False
    chart.x_axis.delete = False
    chart.height, chart.width = 9, 18
    return chart


def put_value(cell, value: JsonScalar) -> None:
    """Write a value from the data: text stays text, never a formula."""
    if isinstance(value, str):
        cell.value = _safe(value)
        if value.startswith(_FORMULA_START):
            cell.data_type = "s"  # data, never a formula
    else:
        cell.value = value


def _safe(value):
    """Text Excel can store: control characters removed."""
    return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value


def _text(value: JsonScalar) -> str:
    return "" if value is None else str(value)


def _write_lines(ws, lines: list[tuple[str, Font | None]]) -> None:
    for row, (text, font) in enumerate(lines, start=1):
        cell = ws.cell(row, 1)
        put_value(cell, text)
        cell.alignment = WRAP
        if font is not None:
            cell.font = font


def _list_lines(title: str, items: list[str]) -> list[tuple[str, Font | None]]:
    if not items:
        return []
    return [("", None), (title, HEAD)] + [(f"• {item}", None) for item in items]


def _header(ws, names: list[str]) -> None:
    ws.append(names)
    for cell in ws[1]:
        cell.font = BOLD
        cell.fill = SURFACE
    ws.freeze_panes = "A2"


def _widths(ws, names: list[str], widths: list[int]) -> None:
    widths = [10] * (len(names) - len(widths)) + widths  # the Result column comes first
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.alignment.wrap_text is not True:
                cell.alignment = WRAP


def _sheet_name(title: str, taken: set[str]) -> str:
    """Excel sheet names: at most 31 characters, none of []:*?/\\, unique (case-insensitive)."""
    base = _SHEET_CHARS.sub(" ", title).strip()[:31].strip() or "Sheet"
    name, n = base, 2
    while name.lower() in taken:
        suffix = f" ({n})"
        name = base[: 31 - len(suffix)] + suffix
        n += 1
    return name


def _table_name(prefix: str, number: int) -> str:
    return f"{re.sub(r'[^A-Za-z0-9]', '', prefix) or 'R'}Query{number}"
