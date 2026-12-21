"""Excel Agent: opens an uploaded file for the analysis and tells the others what is in it.

Runs first, and only when the analysis is about an uploaded Excel/CSV file (a
database analysis skips it). Code only, no LLM:

    the stored file -> DuckDB (read-only, already opened by the dataset catalog)
    -> per sheet: rows, columns, the period of its date column (guarded queries)
    -> FileProfile for the Orchestrator, with the columns whose personal data was masked

The file was read and masked when it was uploaded (app/uploads); here every
number comes from a real query on the stored tables, so the workflow shows what
the agents will really read.
"""

import re

from langchain_core.runnables import RunnableConfig

from app.datasource import DataSourceError
from app.models.agent_outputs import AgentStatus, ExcelOutput, FileProfile, FileTable, MaskedField, NextAction
from app.models.enums import NodeId

from .base import Agent
from .context import AgentContext
from .state import WorkflowState

NODE = NodeId.EXCEL
_MASKED = re.compile(r"Masked personal data \((\w+)\)")


def run(state: WorkflowState, ctx: AgentContext, config: RunnableConfig) -> dict:
    dataset = ctx.dataset
    if dataset is None or dataset.kind != "file":
        raise ValueError("The Excel Agent runs only for uploaded files.")
    schema = ctx.data_source.get_schema()
    ctx.log(NODE, f"Opened {dataset.name} with DuckDB (read-only): {len(schema.tables)} table(s)")

    tables: list[FileTable] = []
    masked: list[MaskedField] = []
    for table in schema.tables:
        result = ctx.data_source.execute_query(f"SELECT count(*) AS row_count FROM {schema.schema}.{table.name}")
        rows = int(result.rows[0][0]) if result.rows else 0
        period = _period(ctx, dataset, table.name)
        tables.append(FileTable(name=table.name, sheet=(table.description or "").removeprefix("Sheet ") or None,
                                rows=rows, columns=len(table.columns), period=period))
        for column in table.columns:
            found = _MASKED.search(column.description or "")
            if found:
                masked.append(MaskedField(table=table.name, column=column.name, kind=found.group(1)))
        ctx.log(NODE, f"{table.name}: {rows:,} rows, {len(table.columns)} columns" + (f", {period}" if period else ""))

    if masked:
        ctx.log(NODE, "Masked personal data: " + ", ".join(f"{m.table}.{m.column} ({m.kind})" for m in masked))
    total = sum(t.rows for t in tables)
    return {NODE: ExcelOutput(
        status=AgentStatus.COMPLETED,
        summary=f"{len(tables)} table(s), {total:,} rows" + (f", {len(masked)} masked column(s)" if masked else ""),
        next_action=NextAction.CONTINUE,
        payload=FileProfile(file_name=dataset.name, tables=tables, masked=masked),
    )}


def _period(ctx: AgentContext, dataset, table: str) -> str | None:
    if dataset.coverage is None or dataset.coverage.view != table:
        return None
    try:
        result = ctx.data_source.execute_query(dataset.coverage_sql())
    except DataSourceError:
        return None
    if not result.rows or result.rows[0][0] is None:
        return None
    first, last = result.rows[0]
    return f"{_day(first)} to {_day(last)}"


def _day(value) -> str:
    return value.date().isoformat() if hasattr(value, "date") and callable(value.date) else str(value)


EXCEL_AGENT = Agent(
    node_id=NODE,
    run=run,
    output_model=ExcelOutput,
    step_input=lambda state: {"dataset": state.get("dataset")},
)
