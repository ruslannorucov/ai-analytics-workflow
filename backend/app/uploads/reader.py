"""Read an uploaded Excel or CSV file into clean tables (Pandas DataFrames).

    tables = read_tables("Sales 2026.xlsx", content)   # [Table(name="sales", frame=..., headers=...)]

- Excel (.xlsx, .xlsm): every sheet with data becomes a table, named after the sheet.
- CSV (.csv, .txt): one table, named after the file. The separator (comma,
  semicolon, tab) and the encoding (UTF-8, or Windows-1252 as written by old Excel)
  are detected.
- Headers become SQL-friendly names: "Müştəri adı" -> musteri_adi, "Net Sales (AZN)"
  -> net_sales_azn. The original header is kept, so agents and people can map them back.
- Empty rows and columns are dropped; text columns that hold dates or numbers are
  converted, so SQL can compare and sum them.
"""

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import PurePath

import pandas as pd

MAX_TABLES = 10
MAX_ROWS = 200_000
MAX_COLUMNS = 200
EXCEL_EXTENSIONS = {".xlsx", ".xlsm"}
CSV_EXTENSIONS = {".csv", ".txt"}
SUPPORTED = ", ".join(sorted(EXCEL_EXTENSIONS | CSV_EXTENSIONS))

# Letters that have no plain-ASCII decomposition (Azerbaijani, Turkish, German, ...).
_TRANSLITERATE = str.maketrans({"ə": "e", "Ə": "e", "ı": "i", "ß": "ss", "æ": "ae", "ø": "o", "đ": "d", "ł": "l"})
_SQL_WORDS = {"select", "from", "where", "group", "order", "by", "limit", "table", "join", "on", "and", "or", "not",
              "null", "as", "case", "when", "then", "else", "end", "user", "date", "time", "year", "month", "day"}


class FileReadError(Exception):
    """The file cannot be read as tables. The message is written for users."""


@dataclass
class Table:
    name: str  # SQL name, e.g. sales
    sheet: str  # the sheet name, or the file name for a CSV
    frame: pd.DataFrame  # columns already renamed to SQL names
    headers: dict[str, str] = field(default_factory=dict)  # SQL column name -> original header


def read_tables(filename: str, content: bytes) -> list[Table]:
    suffix = PurePath(filename).suffix.lower()
    if suffix in EXCEL_EXTENSIONS:
        sheets = _read_excel(content)
    elif suffix in CSV_EXTENSIONS:
        sheets = [(PurePath(filename).stem, _read_csv(content))]
    else:
        raise FileReadError(f"{suffix or 'This file type'} is not supported. Upload one of: {SUPPORTED}.")

    tables: list[Table] = []
    used_names: set[str] = set()
    for sheet, frame in sheets:
        frame = frame.dropna(how="all").dropna(axis=1, how="all")
        if frame.empty:
            continue
        if len(frame) > MAX_ROWS:
            raise FileReadError(f"Sheet {sheet!r} has {len(frame):,} rows; the limit is {MAX_ROWS:,} per sheet.")
        if len(frame.columns) > MAX_COLUMNS:
            raise FileReadError(f"Sheet {sheet!r} has {len(frame.columns)} columns; the limit is {MAX_COLUMNS}.")
        headers = _clean_headers([str(c) for c in frame.columns])
        frame = frame.set_axis(list(headers), axis=1).reset_index(drop=True)
        frame = _convert_types(frame)
        name = unique_name(sql_name(sheet, fallback="sheet"), used_names)
        tables.append(Table(name=name, sheet=sheet, frame=frame, headers=headers))
    if not tables:
        raise FileReadError("The file has no data: every sheet is empty.")
    if len(tables) > MAX_TABLES:
        raise FileReadError(f"The file has {len(tables)} sheets with data; the limit is {MAX_TABLES}.")
    return tables


def sql_name(text: str, fallback: str = "column") -> str:
    """A lowercase SQL identifier made from any header or sheet name."""
    text = unicodedata.normalize("NFKD", text.translate(_TRANSLITERATE))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")[:50].strip("_")
    if not text:
        return fallback
    if text[0].isdigit():
        text = f"{fallback}_{text}"
    if text in _SQL_WORDS:
        text = f"{text}_{fallback}" if fallback != text else f"{text}_value"
    return text


def unique_name(name: str, used: set[str]) -> str:
    candidate, number = name, 2
    while candidate in used:
        candidate, number = f"{name}_{number}", number + 1
    used.add(candidate)
    return candidate


def _clean_headers(headers: list[str]) -> dict[str, str]:
    used: set[str] = set()
    result: dict[str, str] = {}
    for position, header in enumerate(headers, start=1):
        original = "" if header.startswith("Unnamed:") else header.strip()
        name = unique_name(sql_name(original, fallback="column") if original else f"column_{position}", used)
        result[name] = original or f"(column {position} had no header)"
    return result


def _read_excel(content: bytes) -> list[tuple[str, pd.DataFrame]]:
    try:
        sheets = pd.read_excel(io.BytesIO(content), sheet_name=None, engine="openpyxl")
    except Exception as exc:  # openpyxl raises many types for damaged or protected files
        raise FileReadError(f"The Excel file could not be read ({type(exc).__name__}). "
                            "Save it again as .xlsx, without a password.") from None
    return list(sheets.items())


def _read_csv(content: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # cp1252 decodes almost anything; this is a safety net
        raise FileReadError("The CSV file is not UTF-8 text.")
    try:
        dialect = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|")
        separator = dialect.delimiter
    except csv.Error:
        separator = ","
    try:
        return pd.read_csv(io.StringIO(text), sep=separator, dtype=str)  # types: _convert_types (keeps 007)
    except (pd.errors.ParserError, pd.errors.EmptyDataError, ValueError) as exc:
        raise FileReadError(f"The CSV file could not be read: {' '.join(str(exc).split())[:200]}") from None


def _convert_types(frame: pd.DataFrame) -> pd.DataFrame:
    """Text columns that are really numbers or dates get that type (90% of the values must fit)."""
    for column in frame.columns:
        series = frame[column]
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
            continue
        values = series.dropna()
        if values.empty:
            continue
        text = values.astype(str).str.strip()
        numbers = pd.to_numeric(text.map(_number_text), errors="coerce")
        if numbers.notna().mean() >= 0.9 and not text.str.match(r"^0\d").any():  # keep codes like 007
            frame[column] = pd.to_numeric(series.astype(str).str.strip().map(_number_text).where(series.notna()),
                                          errors="coerce")
            continue
        if text.str.contains(r"\d{1,4}[-./]\d{1,2}[-./]\d{1,4}", regex=True).mean() >= 0.9:
            dates = pd.to_datetime(series.where(series.notna()), errors="coerce", dayfirst=_day_first(text))
            if dates.notna().sum() >= 0.9 * len(values):
                frame[column] = dates
    return frame


def _number_text(text: str) -> str:
    """1 234,50 and 1.234,50 (Europe) or 1,234.50 (US) -> 1234.50; a lone comma is a decimal comma."""
    text = re.sub(r"[\s\u00a0]", "", text)
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            return text.replace(".", "").replace(",", ".")
        return text.replace(",", "")
    return text.replace(",", ".")


def _day_first(text: pd.Series) -> bool:
    """31.12.2026 or 31/12/2026 (Azerbaijan, Europe) rather than 12/31/2026; ISO dates are never day first."""
    sample = text.head(200)
    if sample.str.match(r"^\d{4}-").mean() > 0.5:
        return False
    return bool(sample.str.match(r"^(1[3-9]|2\d|3[01])[./-]").any() or sample.str.contains(r"\.", regex=False).mean() > 0.5)
