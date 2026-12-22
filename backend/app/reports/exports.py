"""The export formats of a report: one place that maps a format to its renderer, file name and media type.

Every export is a snapshot of the report as it is now (with edited charts), built
from the run history only: no LLM call, no new query.
"""

from typing import Literal

from .content import FinalReportContent, ReportContent
from .pdf import final_filename, render_final_pdf, render_report_pdf, report_filename
from .slides import render_final_pptx, render_report_pptx
from .workbook import render_final_xlsx, render_report_xlsx

ExportFormat = Literal["pdf", "pptx", "xlsx"]

EXPORT_FORMATS: dict[str, str] = {  # format -> media type
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

_REPORT = {"pdf": render_report_pdf, "pptx": render_report_pptx, "xlsx": render_report_xlsx}
_FINAL = {"pdf": render_final_pdf, "pptx": render_final_pptx, "xlsx": render_final_xlsx}


def export_report(content: ReportContent, export_format: ExportFormat) -> tuple[bytes, str, str]:
    """(file bytes, file name, media type) of one result's report."""
    data = _REPORT[export_format](content)
    return data, report_filename(content, export_format), EXPORT_FORMATS[export_format]


def export_final(content: FinalReportContent, export_format: ExportFormat) -> tuple[bytes, str, str]:
    """(file bytes, file name, media type) of a final report."""
    data = _FINAL[export_format](content)
    return data, final_filename(content, export_format), EXPORT_FORMATS[export_format]
