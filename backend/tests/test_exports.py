"""Report exports: PowerPoint and Excel files for one result and for a final report (no database)."""

import io
import uuid
from dataclasses import replace

import pytest
from openpyxl import load_workbook
from pptx import Presentation
from pptx.enum.chart import XL_CHART_TYPE

from app.models.agent_outputs import ChartSpec, QueryOutput, SqlAnalysisResult
from app.reports import FinalReportContent, FinalSection, build_report_content, export_final, export_report
from app.reports.workbook import _sheet_name
from test_reports import NOW, QUERY, REPORT, _run, _steps

BAR = ChartSpec(query="Monthly late delivery rate", type="bar", x="month", y=["late_pct"],
                title="March had the most late deliveries", caption="Each bar is one month.")


def _content(**changes):
    return replace(build_report_content(_run(), _steps(), "Olist"), **changes)


def _texts(slide) -> str:
    return "\n".join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)


def _final():
    first = _content(charts=[BAR])
    query = QueryOutput(
        purpose="Late orders by state", sql="SELECT state, late FROM analytics.order_delivery", columns=["state", "late"],
        row_count=3, hit_row_limit=False, duration_ms=5,
        sample_rows=[{"state": "SP", "late": 120}, {"state": "RJ", "late": 80}, {"state": "=cmd|' /C calc'!A0", "late": 3}],
    )
    analysis = SqlAnalysisResult(queries=[query], metrics=[{"name": "q1_late_max", "value": 120, "unit": "orders"}])
    hbar = ChartSpec(query="Late orders by state", type="hbar", x="state", y=["late"], title="SP leads")
    second = _content(run_id=uuid.uuid4(), question="Which states?", analysis=analysis, charts=[hbar])
    return FinalReportContent(
        analysis_id=uuid.uuid4(), brief="Why did late deliveries rise?", dataset_name="Olist", version=2,
        created_at=NOW, model="test-model", headline="Late deliveries peaked at 21.4% in March.",
        summary="The peak was in March.\n\nSP had the most late orders.",
        takeaways=[("March was the worst month.", [1, 2]), ("SP leads.", [2, 9])],
        recommendations=["Add carrier capacity before March."], next_questions=["Which carriers were late?"],
        unmatched=["99"], sections=[FinalSection(1, "Main analysis", first), FinalSection(2, "Late by state", second)],
    )


def test_powerpoint_of_a_report_has_native_charts():
    data, filename, media = export_report(_content(charts=[BAR]), "pptx")
    assert filename.endswith(".pptx") and media.endswith("presentationml.presentation")
    deck = Presentation(io.BytesIO(data))
    texts = [_texts(slide) for slide in deck.slides]
    assert REPORT.headline in texts[0] and "Niyə gecikmələr artdı?" in texts[0]
    assert "21.4%" in texts[1]  # the key number tile
    figure = next(i for i, t in enumerate(texts) if "FIGURE 1" in t)
    assert BAR.title in texts[figure] and "Source: Monthly late delivery rate (first 3 of 24 rows)" in texts[figure]
    [chart] = [shape.chart for shape in deck.slides[figure].shapes if shape.has_chart]
    assert chart.chart_type == XL_CHART_TYPE.COLUMN_CLUSTERED and not chart.has_title
    assert list(chart.plots[0].categories) == ["2018-03", "2018-04", "2018-05"]
    assert list(chart.plots[0].series[0].values) == [21.4, None, 12.0]
    assert any("Mart ayında pik oldu." in t for t in texts)  # findings
    assert "How this report was made" in texts[-1]


def test_excel_of_a_report_has_the_data_as_a_table_and_a_chart():
    data, filename, media = export_report(_content(charts=[BAR]), "xlsx")
    assert filename.endswith(".xlsx") and media.endswith("spreadsheetml.sheet")
    book = load_workbook(io.BytesIO(data))
    assert book.sheetnames == ["Report", "Q1 Monthly late delivery rate", "Metrics", "SQL", "Data quality", "About"]
    report = [c.value for c in book["Report"]["A"] if c.value]
    assert report[1] == REPORT.headline and "Summary" in report and "Figure 1: March had the most late deliveries" in report
    sheet = book["Q1 Monthly late delivery rate"]
    assert "first 3 of 24 rows" in sheet["A2"].value
    assert [c.value for c in sheet[4]] == ["month", "late_pct"] and sheet["B5"].value == 21.4
    assert "RQuery1" in sheet.tables and len(sheet._charts) == 1
    metrics = book["Metrics"]
    assert [c.value for c in metrics[2]] == ["q1_late_pct_max", "Highest monthly late rate", 21.4, "%"]
    assert book["SQL"]["D2"].value == QUERY.sql


def test_exports_draw_a_line_per_category():
    rows = [{"month": month, "branch": branch, "sales": sales, "last_year": sales - 1}
            for branch, sales in (("Khatai", 3.0), ("Nizami", 5.0)) for month in ("2026-09-01", "2026-10-01")]
    query = QUERY.model_copy(update={"purpose": "By branch", "columns": list(rows[0]), "row_count": len(rows),
                                     "sample_rows": rows, "chart_rows": []})
    spec = ChartSpec(query="By branch", type="line", x="month", y=["sales", "last_year"], title="Sales", benchmark="last_year")
    content = _content()
    content = replace(content, charts=[spec], analysis=content.analysis.model_copy(update={"queries": [query]}))

    deck = Presentation(io.BytesIO(export_report(content, "pptx")[0]))
    [chart] = [shape.chart for slide in deck.slides for shape in slide.shapes if shape.has_chart]
    assert list(chart.plots[0].categories) == ["2026-09", "2026-10"]
    assert [(s.name, list(s.values)) for s in chart.plots[0].series] == [
        ("Khatai", [3, 3]), ("Khatai, last year", [2, 2]), ("Nizami", [5, 5]), ("Nizami, last year", [4, 4])]

    sheet = load_workbook(io.BytesIO(export_report(content, "xlsx")[0]))["Q1 By branch"]
    [chart] = sheet._charts
    assert len(chart.series) == 4
    table = [[c.value for c in row] for row in sheet.iter_rows(min_row=4, max_row=6, min_col=17, max_col=21)]
    assert table == [["Month", "Khatai", "Khatai, last year", "Nizami", "Nizami, last year"],
                     ["2026-09", 3, 2, 5, 4], ["2026-10", 3, 2, 5, 4]]


def test_final_report_exports():
    final = _final()
    data, filename, _ = export_final(final, "pdf")
    assert data.startswith(b"%PDF-") and filename.endswith("-v2.pdf")

    deck = Presentation(io.BytesIO(export_final(final, "pptx")[0]))
    texts = [_texts(slide) for slide in deck.slides]
    assert "FINAL REPORT" in texts[0] and final.headline in texts[0]
    assert any("Not found in the results, check before using: 99" in t for t in texts)
    takeaways = next(t for t in texts if "KEY TAKEAWAYS" in t)
    assert "From: Result 2: Late by state" in takeaways and "Result 9" not in takeaways
    assert sum("RESULT 1" in t for t in texts) == 1 and any("FIGURE 2" in t for t in texts)  # figures count on
    charts = [s.chart for slide in deck.slides for s in slide.shapes if s.has_chart]
    assert [c.chart_type for c in charts] == [XL_CHART_TYPE.COLUMN_CLUSTERED, XL_CHART_TYPE.BAR_CLUSTERED]

    book = load_workbook(io.BytesIO(export_final(final, "xlsx")[0]))
    assert book.sheetnames[:5] == ["Final report", "R1 Report", "R1 Q1 Monthly late delivery rat", "R2 Report",
                                   "R2 Q1 Late orders by state"]
    assert [c.value for c in book["Metrics"][1]] == ["Result", "Metric", "Description", "Value", "Unit"]
    assert {row[0].value for row in book["Metrics"].iter_rows(min_row=2)} == {1, 2}
    # Data that looks like a formula stays text (no formula injection from the data).
    cell = book["R2 Q1 Late orders by state"]["A7"]
    assert cell.value == "=cmd|' /C calc'!A0" and cell.data_type == "s"


@pytest.mark.parametrize(("title", "taken", "expected"), [
    ("Q1 Sales: by [region]/month?", set(), "Q1 Sales  by  region  month"),
    ("x" * 40, set(), "x" * 31),
    ("Report", {"report"}, "Report (2)"),
    ("", set(), "Sheet"),
])
def test_sheet_names_follow_excel_rules(title, taken, expected):
    assert _sheet_name(title, taken) == expected
