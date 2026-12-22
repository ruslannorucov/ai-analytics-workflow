"""What the chat of a dashboard knows: its cards, and the results of the analyses behind them.

    cards      as the page shows them, each with its data source, its day, its SQL and its rows
    results    every other stored result (a finished run) of the analyses behind the cards, and
               of the analyses started for this dashboard; those that still work are named
    sources    the data sources a new analysis can use: those of the cards and results

Everything is read from the stored history: no query of company data. Each card and result
has a short name ("card 2", "result 1"), so that an answer can say what it rests on.

A dashboard can hold more than fits a prompt. Then long charts are listed with their first
and last rows and their extremes, and the results that do not fit are only named.
"""

import datetime as dt
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.agents.charts import is_numeric
from app.chat.context import Calculation, calculation_text, load_calculations
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import RunOfAnalysis, RunRepository
from app.models.agent_outputs import Metric, QueryOutput
from app.models.enums import FINAL_RUN_STATUSES, RunStatus

from .models import DashboardCardView, DashboardView

# About 3 characters are a token: together at most some 25,000 of the 50,000 tokens of a call.
MAX_ROWS_TEXT = 40_000  # characters for the rows of all charts, shared equally
MAX_RESULTS_TEXT = 35_000  # characters for the results behind the cards

_DAY_OF_DATE = re.compile(r"\b\d{4}-\d\d-(\d\d)\b")


@dataclass
class ChatBasis:
    """What an answer rests on: the dashboard as the agent reads it, and every number in it."""

    title: str
    text: str = ""
    metrics: list[Metric] = field(default_factory=list)  # for the number check, under names of their own
    queries: list[QueryOutput] = field(default_factory=list)
    written: str = ""  # numbers an answer may repeat unchecked: of titles, verified findings and dates
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)  # "card 1" -> what the chat shows for it
    datasets: dict[str, str] = field(default_factory=dict)  # id -> name: where a new analysis can run


def read_dashboard(view: DashboardView, repository: RunRepository, catalog: DatasetCatalog) -> ChatBasis:
    """The dashboard for the agent. view: the page as the user sees it."""
    basis = ChatBasis(title=view.title)
    runs = repository.list_dashboard_runs(view.id)
    results = _results_text(basis, runs, repository, catalog)
    result_of = {source["run_id"]: ref for ref, source in basis.sources.items()}
    cards = _cards_text(basis, view.cards, result_of)
    used = dict.fromkeys([card.dataset for card in view.cards] + [record.run.dataset for record in runs])
    basis.text = "\n\n".join([
        f"Dashboard: {view.title}\nToday: {dt.datetime.now(dt.UTC).date().isoformat()}",
        f"## Cards on the dashboard, in the order of the page ({len(view.cards)})", *cards,
        "## Results of the analyses behind the dashboard", *(results or ["None that can be read."]),
        _datasets_text(basis, used, catalog),
    ])
    # An answer writes 2026-11-30 as "30 November": the days of the dates here are not invented numbers.
    basis.written += "\n" + " ".join(sorted(set(_DAY_OF_DATE.findall(basis.text))))
    return basis


# -- the cards -----------------------------------------------------------------------------------


def _cards_text(basis: ChatBasis, cards: list[DashboardCardView], result_of: dict[str, str]) -> list[str]:
    charts = sum(1 for card in cards if card.chart)
    room = MAX_ROWS_TEXT // max(1, charts)
    texts = []
    for number, card in enumerate(cards, start=1):
        ref = f"card {number}"
        if card.chart:
            title = card.chart.title
            lines = [f"### {ref}: {card.chart.type} chart \"{title}\""]
            if card.chart.caption:
                lines.append(f"Explanation: {card.chart.caption}")
            lines.append(f"Draws: {', '.join(card.chart.y)} by {card.chart.x}")
        else:
            title = card.metric.description or card.metric.name
            unit = f" {card.metric.unit}" if card.metric.unit else ""
            lines = [f"### {ref}: key number \"{title}\" = {card.metric.value}{unit}"]
            basis.metrics.append(card.metric.model_copy(update={"name": ref}))
        covers = f"; covers {card.period.start or 'all data'} to {card.period.end}" if card.period.end else ""
        lines.append(f"Data source: {card.dataset_name}; calculated {card.data_at.date().isoformat()}{covers}")
        lines += _filters_text(card)
        if card.insight:
            lines.append(f"Note under it, about these numbers: {card.insight}")
        behind = result_of.get(str(card.run_id))
        if card.analysis_title is None:
            lines.append("Its analysis was deleted: only this card is left of it.")
        else:
            lines.append(f"From the analysis \"{card.analysis_title}\"" + (f" ({behind})" if behind else ""))
        if card.query:
            lines.append(f"SQL: {card.query.sql}")
        if card.chart and card.query:
            rows = card.query.rows_for_charts
            lines += rows_text(card.query, rows, card.chart.y, room)
            basis.queries.append(card.query.model_copy(update={"purpose": ref, "sample_rows": rows, "chart_rows": []}))
        basis.written += f"\n{title}\n{card.chart.caption or '' if card.chart else ''}"
        basis.sources[ref] = {
            "type": "card", "card_id": str(card.id), "title": title, "dataset_name": card.dataset_name,
            "data_at": card.data_at.isoformat(), "run_id": str(card.run_id),
            "analysis_id": str(card.analysis_id) if card.analysis_title is not None else None,
        }
        texts.append("\n".join(lines))
    return texts


def _filters_text(card: DashboardCardView) -> list[str]:
    """What the filters of the page did to the card."""
    done = card.filtered
    lines = []
    if done.start or done.fields:
        kept = ([f"the days {done.start} to {done.end}"] if done.start else []) + [
            f"{f.label} = {' or '.join(f.values)}" for f in done.fields]
        lines.append(f"Filtered by the user, it shows only: {'; '.join(kept)}"
                     + (". There is no data for these filters." if card.empty else ""))
    lines += [f"Not filtered by {f.label.lower()}: {f.why}" for f in done.skipped]
    return lines


def rows_text(query: QueryOutput, rows: list[dict], values: list[str], room: int) -> list[str]:
    """The rows as a small table; of a long one its first and last rows, and the extremes of its values."""
    head = " | ".join(query.columns)
    lines = [" | ".join(str(row.get(column)) for column in query.columns) for row in rows]
    known = f"{len(rows)} of {query.row_count} rows are stored" if len(rows) < query.row_count else f"{len(rows)} rows"
    if sum(len(line) + 1 for line in lines) <= room:
        return [f"Rows ({known}):", head, *lines]
    half = max(3, room // 2 // max(1, max(map(len, lines)) + 1))
    text = [f"Rows ({known}; the first and the last {half} are listed):", head, *lines[:half], "...", *lines[-half:]]
    for column in values:
        numbers = [row for row in rows if isinstance(row.get(column), (int, float))]
        if numbers and is_numeric(query, column):
            text.append(f"Highest {column}, of all stored rows: {_row(max(numbers, key=lambda r: r[column]))}")
            text.append(f"Lowest {column}, of all stored rows: {_row(min(numbers, key=lambda r: r[column]))}")
    return text


def _row(row: dict) -> str:
    return ", ".join(f"{column} {value}" for column, value in row.items())


# -- the results behind them ------------------------------------------------------------------------


def _results_text(basis: ChatBasis, runs: list[RunOfAnalysis], repository: RunRepository,
                  catalog: DatasetCatalog) -> list[str]:
    texts, unread, room = [], [], MAX_RESULTS_TEXT
    for record in runs:
        run, name = record.run, catalog.name_of(record.run.dataset)
        about = f"analysis \"{record.analysis_title}\", data source {name}"
        if run.status not in FINAL_RUN_STATUSES:
            ref = _add_result(basis, record, name)
            waits = " (it waits for the user on its page)" if run.status is RunStatus.AWAITING_APPROVAL else ""
            texts.append(f"### {ref}: {about}\nStill working{waits}, no result yet. Its task: {run.question}")
            continue
        if run.status not in (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW):
            continue  # no result
        if room <= 0:
            unread.append(f"- {_add_result(basis, record, name)}: {about}, calculated {_day(run.finished_at)}")
            continue
        [calc] = load_calculations(repository, [run])
        if calc.report is None or calc.result is None:
            continue
        ref = _add_result(basis, record, name)
        text = f"### {ref}: {about}, calculated {_day(run.finished_at)}\n{calculation_text(calc)}"
        texts.append(text)
        room -= len(text)
        _add_numbers(basis, ref, calc)
    if unread:
        texts.append("### Results that did not fit here. Only their names are known; the user can open them:\n"
                     + "\n".join(unread))
    return texts


def _add_result(basis: ChatBasis, record: RunOfAnalysis, dataset_name: str) -> str:
    ref = f"result {len(basis.sources) + 1}"  # the results are read before the cards
    run = record.run
    basis.sources[ref] = {
        "type": "analysis", "title": record.analysis_title, "dataset_name": dataset_name,
        "data_at": run.finished_at.isoformat() if run.finished_at else None,
        "analysis_id": str(run.analysis_id), "run_id": str(run.id),
    }
    return ref


def _add_numbers(basis: ChatBasis, ref: str, calc: Calculation) -> None:
    basis.metrics += [m.model_copy(update={"name": f"{ref} {m.name}"}) for m in calc.result.metrics]
    basis.queries += [q.model_copy(update={"purpose": f"{ref} query {n}", "chart_rows": []})
                      for n, q in enumerate(calc.result.queries, start=1)]
    basis.written += f"\n{calc.run.question}"
    if calc.run.status is RunStatus.COMPLETED:  # of a run that needs review, a number may have failed its check
        report = calc.report
        basis.written += "\n".join(["", report.headline, *(f.statement for f in report.verified_findings)])


# -- where a new analysis can run ---------------------------------------------------------------------


def _datasets_text(basis: ChatBasis, used: Iterable[str], catalog: DatasetCatalog) -> str:
    lines = ["## Data sources a new analysis can use"]
    for dataset_id in used:
        try:
            dataset = catalog.get(dataset_id)
        except UnknownDatasetError:
            continue  # a removed file: its results stay, but nothing can be calculated from it
        basis.datasets[dataset.id] = dataset.name
        lines.append(f"- {dataset.id}: {dataset.name}. {dataset.description}")
        if dataset.kind == "file":  # e.g. which columns hold masked personal data
            lines += [f"  - {note}" for note in dataset.instructions]
    if not basis.datasets:
        lines.append("None: the data behind this dashboard was removed. offer_analysis is not possible.")
    return "\n".join(lines)


def _day(moment: dt.datetime | None) -> str:
    return moment.date().isoformat() if moment else "at an unknown time"

