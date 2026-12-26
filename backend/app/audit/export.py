"""The activity log as an Excel file: one row per action, ready to filter and to keep."""

import datetime as dt
import io
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from app.reports.workbook import put_value

from .models import ActivityRecord

MAX_ROWS = 20_000
MAX_CELL = 32_000  # Excel takes 32,767 characters
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
COLUMNS = {"Time": 20, "Person": 22, "E-mail": 28, "Role": 10, "Action": 32, "Outcome": 10, "Object": 40, "Type": 12,
           "Details": 70, "SQL": 80, "Address": 18, "No.": 10}


def activity_workbook(records: list[ActivityRecord], zone: ZoneInfo, about: dict[str, str]) -> bytes:
    """about: what the file holds (period, filters, who made it), for a sheet of its own."""
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Activity log")
    sheet.freeze_panes = "A2"
    for number, width in enumerate(COLUMNS.values(), start=1):
        sheet.column_dimensions[get_column_letter(number)].width = width
    sheet.append([_cell(sheet, name, bold=True) for name in COLUMNS])
    for record in records:
        sheet.append([_cell(sheet, value) for value in _row(record, zone)])
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{len(records) + 1}"

    info = book.create_sheet("About this file")
    info.column_dimensions["A"].width, info.column_dimensions["B"].width = 22, 80
    for name, value in {**about, "Time zone": zone.key, "Entries": str(len(records))}.items():
        info.append([_cell(info, name, bold=True), _cell(info, value)])
    file = io.BytesIO()
    book.save(file)
    return file.getvalue()


def _row(record: ActivityRecord, zone: ZoneInfo) -> list[Any]:
    return [
        record.at.astimezone(zone).replace(tzinfo=None, microsecond=0), record.user_name, record.user_email,
        record.user_role, record.label, record.outcome.value, record.target_name, record.target_type,
        "\n".join(f"{key.replace('_', ' ').capitalize()}: {_words(value)}"
                  for key, value in record.details.items() if key != "sql"),
        "\n\n".join(f"-- {query.get('purpose') or 'query'}\n{query.get('sql')}" for query in record.details.get("sql", [])),
        record.address, record.id,
    ]


def _words(value: Any) -> str:
    return ", ".join(map(str, value)) if isinstance(value, list) else str(value)


def _cell(sheet, value: Any, *, bold: bool = False) -> WriteOnlyCell:
    cell = WriteOnlyCell(sheet)
    if isinstance(value, str) and len(value) > MAX_CELL:
        value = value[:MAX_CELL] + "\n[cut: the page shows all of it]"
    put_value(cell, value)
    cell.alignment = Alignment(wrap_text=True, vertical="top")
    if isinstance(value, dt.datetime):
        cell.number_format = "yyyy-mm-dd hh:mm:ss"
    if bold:
        cell.font = Font(bold=True)
    return cell
