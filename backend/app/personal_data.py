"""Looks for personal data that nobody marked in the data sources.

Two sources of truth, and neither is this module: the views of the customer's database, and
`personal_columns` of the dataset template (app/datasets/model.py), which hides a column. A person
decides; this module only points at columns that look personal and are not decided yet:

- by name: phone, email, full_name, fin, iban ... (the patterns for uploaded files, app/uploads/pii.py)
- by values: e-mail addresses, international phone numbers and card numbers in the text of some rows

The rows are read here and thrown away. Only the name of the column and the reason leave.
It finds the usual cases, not all: a column "x7" with first names stays unnoticed.
"""

import logging
import re
import threading
import time

from pydantic import BaseModel, Field

from app.datasets import DatasetCatalog, DatasetTemplate
from app.datasource import DataSource, DataSourceError, TableInfo
from app.teams.scope import every_team
from app.uploads.pii import CARD, EMAIL, PHONE, column_kind, luhn

logger = logging.getLogger(__name__)

ROWS_READ = 200  # of each view
KEEP_SECONDS = 60 * 60  # the page of every owner asks; the columns of a database rarely change
_TEXT = re.compile(r"char|text|string|clob", re.IGNORECASE)
_NEVER = re.compile(r"bool|date|time|interval", re.IGNORECASE)  # customer_reached, customer_since


class SuspiciousColumn(BaseModel):
    column: str = Field(description="view.column, as the template names it.")
    kind: str = Field(description="What it looks like: name, phone, email, card, iban, id_document or address.")
    found_in: str = Field(description="name: the column is called so; values: its text has it.")


class DatasetPersonalData(BaseModel):
    id: str
    name: str
    hidden: list[str] = Field(description="Marked as personal: no query can read them.")
    suspicious: list[SuspiciousColumn] = Field(description="Look personal, and nobody decided about them.")
    error: str | None = Field(default=None, description="Why it could not be checked.")


class PersonalDataCheck:
    def __init__(self, datasets: DatasetCatalog):
        self._datasets = datasets
        self._lock = threading.Lock()
        self._found: tuple[float, list[DatasetPersonalData]] | None = None

    def result(self) -> list[DatasetPersonalData]:
        """Every data source of this server. Uploaded files are not here: they are masked when they arrive."""
        with self._lock:
            if self._found is None or time.monotonic() - self._found[0] > KEEP_SECONDS:
                with every_team():  # an owner decides for all of them
                    checked = [self._check(template) for template in self._datasets.templates]
                if any(dataset.error for dataset in checked):
                    return checked  # ask again next time
                self._found = time.monotonic(), checked
            return self._found[1]

    def _check(self, template: DatasetTemplate) -> DatasetPersonalData:
        answer = DatasetPersonalData(id=template.id, name=template.name, hidden=sorted(template.personal_columns),
                                     suspicious=[])
        try:
            source = self._datasets.data_source(template.id)
            for table in source.get_schema().tables:
                answer.suspicious += suspicious_columns(source, table, frozenset(template.not_personal_columns))
        except DataSourceError as exc:
            logger.error("Dataset %s could not be checked for personal data: %s", template.id, exc)
            answer.error = "This data source could not be checked. The server log says why."
        if answer.suspicious:
            logger.warning("Dataset %s: these columns look like personal data and are not marked: %s", template.id,
                           ", ".join(found.column for found in answer.suspicious))
        return answer


def suspicious_columns(source: DataSource, table: TableInfo, decided: frozenset[str]) -> list[SuspiciousColumn]:
    found, texts = [], []
    for column in table.columns:
        name = f"{table.name}.{column.name}".lower()
        if name in decided or _NEVER.search(column.data_type):
            continue
        is_text = bool(_TEXT.search(column.data_type))
        kind = column_kind(column.name.lower())
        if kind and (is_text or kind not in ("name", "address")):  # name_length is a number
            found.append(SuspiciousColumn(column=name, kind=kind, found_in="name"))
        elif is_text:
            texts.append(column.name)
    if texts:
        result = source.execute_query(f"SELECT * FROM {source.schema}.{table.name} LIMIT {ROWS_READ}")
        for column in texts:
            position = result.columns.index(column)
            kinds = {kind for row in result.rows if isinstance(row[position], str) for kind in _kinds_in(row[position])}
            if kinds:
                found.append(SuspiciousColumn(column=f"{table.name}.{column}".lower(), kind=min(kinds), found_in="values"))
    return found


def _kinds_in(text: str) -> list[str]:
    return ([kind for kind, pattern in (("email", EMAIL), ("phone", PHONE)) if pattern.search(text)]
            + ["card" for number in CARD.findall(text) if luhn(number)])
