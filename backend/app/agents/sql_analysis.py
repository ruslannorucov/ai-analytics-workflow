"""SQL & Data Analysis Agent: plan -> SQL -> human approval -> results -> metrics.

The agent is a small LangGraph graph of its own (a subgraph), because it has
three stages and must be able to pause between them:

    write_sql ──> review_sql ──> run_sql ──> END
      ^  |            |             |
      |  └ guard error └ rejected    └ database error
      └───────────── with feedback ──┘   (new SQL, at most SQL_MAX_ATTEMPTS times)

- write_sql:  the LLM writes 1-4 queries; each one passes the SQL guard
              (validate_query) before anybody sees it. Guard errors go straight
              back to the LLM as feedback.
- review_sql: interrupt() pauses the whole run and saves its state. The UI (or the
              terminal script) shows the guarded SQL; the run continues when a
              human answers with an ApprovalDecision.
- run_sql:    runs exactly the SQL the human approved through the Data Source
              Layer, then summarises each result with Pandas (analysis.py).

Why separate nodes? When a run resumes after interrupt(), LangGraph runs the
interrupted node again from its first line. Keeping the LLM call in its own node
means resuming never calls the LLM a second time or shows different SQL.
"""

import logging
from typing import Literal

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from app.datasource import DataSourceConnectionError, DataSourceError, QueryRejectedError
from app.models.agent_outputs import (
    AgentStatus,
    NextAction,
    QueryOutput,
    SqlAnalysisOutput,
    SqlAnalysisResult,
    to_json_scalar,
)
from app.models.enums import NodeId
from app.public_errors import internal_error

from . import analysis
from .base import Agent
from .context import AgentContext
from .language import FOLLOW_PLAN_LANGUAGE
from .state import ApprovalDecision, CheckedQuery, SqlProposal, WorkflowState

logger = logging.getLogger(__name__)

NODE = NodeId.SQL_ANALYSIS
SAMPLE_ROWS = 50  # rows of each result passed on to the Insight Agent

SYSTEM_PROMPT = """\
You are the SQL & Data Analysis Agent of an AI analytics platform. You write
read-only SQL that answers the analysis plan. Your queries are checked by a SQL
guard and approved by a human before they run.

Rules:
- The SQL of the database named below. PostgreSQL and DuckDB (uploaded files) accept
  the functions shown here; for another one, its notes below come first. Only SELECT (WITH ... SELECT is fine).
  One statement per query.
- Read only the approved views listed below, always schema-qualified as listed
  (schema.view). Use only the columns listed.
- Follow the business rules below. When it defines a metric you compute, use its
  expression and filter exactly. The verified example queries show correct SQL for
  this data: reuse their patterns.
- Write 1 to 4 queries. Aggregate in SQL (GROUP BY) so each query returns at most
  a few dozen rows; never select raw order rows.
- Next to every rate or average also return the number of rows behind it
  (e.g. orders), so small samples are visible.
- For trends group by a period (e.g. date_trunc('month', <date column>)) and
  ORDER BY it ascending. Name result columns in snake_case.
- Rates in percent: round(100.0 * count(*) FILTER (WHERE ...) / count(*), 2).
- Use exactly the periods given in the assumptions; compare them with the periods
  before them so a change is visible.
- A benchmark next to each period of a trend (the same month of the year before, the
  month before) is a second column of the same row, never more rows. Compute the
  measure per period in a CTE over all days, join the CTE to itself by date and limit
  only the periods shown, so the query stays right when its dates move on:
    WITH monthly AS (SELECT date_trunc('month', d)::date AS month, <measure> AS late_rate
                     FROM ... GROUP BY 1)
    SELECT m.month, m.late_rate, b.late_rate AS late_rate_year_before
    FROM monthly m LEFT JOIN monthly b ON b.month = (m.month - INTERVAL '1 year')::date
    WHERE m.month >= DATE '2026-01-01' AND m.month < DATE '2026-10-01' ORDER BY 1
  Do not use lag(x, 12) for it: it counts rows, and a missing month shifts them all.
- No LIMIT is needed: the guard adds one.
- Relationship checks: only when the plan lists them. Return both measures as
  numeric columns of one query, one row per item compared (e.g. per product
  category, at least 10 rows), and name the two columns in that query's correlate.
  Otherwise leave correlate empty: nothing is correlated unless asked.
""" + FOLLOW_PLAN_LANGUAGE


# -- stage 1: write the SQL --------------------------------------------------------------


def write_sql(
    state: WorkflowState, runtime: Runtime[AgentContext]
) -> Command[Literal["write_sql", "review_sql", "__end__"]]:
    ctx = runtime.context
    attempt = state.get("sql_attempt", 0) + 1
    if attempt > ctx.sql_max_attempts:
        return _fail(f"No valid SQL after {ctx.sql_max_attempts} attempts. Last problem: {state.get('sql_feedback')}")

    plan = state["orchestrator"].payload
    schema = ctx.data_source.get_schema()
    tasks = "\n".join(f"- {step.task}" for step in plan.steps if step.agent == NodeId.SQL_ANALYSIS)
    prompt = [f"Approved data:\n{schema.to_prompt()}"]
    if ctx.data_source.sql_notes:
        prompt.append(ctx.data_source.sql_notes)
    if ctx.dataset:
        prompt.append(f"Business context:\n{ctx.dataset.to_prompt()}")
    prompt += [
        f"Question: {state['question']}",
        f"Objective: {plan.objective}",
        f"Your tasks:\n{tasks}",
    ]
    if plan.assumptions:
        prompt.append("Assumptions:\n" + "\n".join(f"- {a}" for a in plan.assumptions))
    if plan.relationship_checks:
        checks = "\n".join(f"- {c.first_measure} vs {c.second_measure}, across {c.across}"
                           for c in plan.relationship_checks)
        prompt.append(f"Relationship checks (name the column pair in correlate):\n{checks}")
    if state.get("sql_feedback"):
        previous = "\n\n".join(f"-- {q.purpose}\n{q.original_sql}" for q in state.get("sql_queries", []))
        prompt.append(f"Your previous SQL:\n{previous or '(none passed the guard)'}")
        prompt.append(f"Fix this problem in the new version: {state['sql_feedback']}")

    ctx.log(NODE, f"Writing SQL (attempt {attempt} of {ctx.sql_max_attempts})")
    proposal = ctx.llm.structured(NODE, SqlProposal, system=SYSTEM_PROMPT, user="\n\n".join(prompt))

    checked, problems = [], []
    for number, query in enumerate(proposal.queries, start=1):
        try:
            guarded = ctx.data_source.validate_query(query.sql)
        except QueryRejectedError as exc:
            problems.append(f"query {number} ({query.purpose}) was refused by the SQL guard: {exc.message}")
            continue
        checked.append(CheckedQuery(
            purpose=query.purpose, original_sql=query.sql, sql=guarded.sql,
            tables=list(guarded.tables), row_limit=guarded.row_limit, correlate=query.correlate,
        ))

    update = {"sql_attempt": attempt, "sql_approach": proposal.approach, "sql_queries": checked}
    if problems:
        feedback = "; ".join(problems)
        ctx.log(NODE, f"SQL guard refused {len(problems)} of {len(proposal.queries)} queries; writing them again",
                level="warning", problems=problems)
        return Command(goto="write_sql", update={**update, "sql_feedback": feedback})
    ctx.log(NODE, f"{len(checked)} queries passed the SQL guard", queries=[q.purpose for q in checked])
    return Command(goto="review_sql", update={**update, "sql_feedback": None})


# -- stage 2: human approval ----------------------------------------------------------------


def review_sql(
    state: WorkflowState, runtime: Runtime[AgentContext]
) -> Command[Literal["write_sql", "run_sql", "__end__"]]:
    ctx = runtime.context
    if ctx.sql_approval_mode != "always":  # later: "auto_for_trusted"
        return Command(goto="run_sql")

    # Pauses the run here. The dict is what the reviewer sees; the value given to
    # Command(resume=...) comes back as the return value of interrupt().
    answer = interrupt({
        "kind": "sql_approval",
        "node_id": NODE.value,
        "attempt": state["sql_attempt"],
        "max_attempts": ctx.sql_max_attempts,
        "approach": state["sql_approach"],
        "queries": [query.model_dump(mode="json") for query in state["sql_queries"]],
        "validation": "All queries passed the SQL guard (read-only SELECT, approved views, row limit).",
    })
    decision = ApprovalDecision.model_validate(answer)

    if decision.approved:
        ctx.log(NODE, "SQL approved by the reviewer")
        return Command(goto="run_sql")
    if decision.feedback and decision.feedback.strip():
        ctx.log(NODE, f"SQL rejected with feedback: {decision.feedback}", level="warning")
        return Command(goto="write_sql", update={"sql_feedback": f"The reviewer rejected the SQL: {decision.feedback}"})
    ctx.log(NODE, "SQL rejected by the reviewer; the run stops", level="warning")
    return _fail("The reviewer rejected the SQL.", rejected=True)


# -- stage 3: run and analyse ------------------------------------------------------------------


def run_sql(state: WorkflowState, runtime: Runtime[AgentContext]) -> Command[Literal["write_sql", "__end__"]]:
    ctx = runtime.context
    outputs, metrics, notes, rows = [], [], [], []
    for number, query in enumerate(state["sql_queries"], start=1):
        try:
            result = ctx.query(query.sql)
        except DataSourceConnectionError as exc:  # the driver's message names hosts: log it, do not show it
            return _fail(internal_error(logger, "The analytics database is not reachable", exc))
        except DataSourceError as exc:  # rejected, timed out or failed in the database
            ctx.log(NODE, f"Query {number} failed: {exc}", level="warning")
            feedback = f"query {number} ({query.purpose}) failed in the database: {exc}"
            return Command(goto="write_sql", update={"sql_feedback": feedback})

        ctx.log(NODE, f"Query {number} returned {result.row_count} rows in {result.duration_ms} ms",
                purpose=query.purpose)
        outputs.append(QueryOutput.from_query_result(query.purpose, result, sample_size=SAMPLE_ROWS))
        rows.append([{c: to_json_scalar(v) for c, v in zip(result.columns, row)} for row in result.rows])
        pairs = [(pair.first, pair.second) for pair in query.correlate]
        query_metrics, query_notes = analysis.profile(f"q{number}", analysis.to_dataframe(result), pairs)
        metrics += query_metrics
        notes += query_notes
        if result.hit_row_limit:
            notes.append(f"q{number}: cut at the row limit of {result.row_limit}; totals may be incomplete.")

    ctx.log(NODE, f"Pandas computed {len(metrics)} metrics from {len(outputs)} results")
    review = any(o.hit_row_limit for o in outputs) or all(o.row_count == 0 for o in outputs)
    output = SqlAnalysisOutput(
        status=AgentStatus.NEEDS_REVIEW if review else AgentStatus.COMPLETED,
        summary=f"{len(outputs)} queries, {sum(o.row_count for o in outputs)} rows, {len(metrics)} metrics.",
        next_action=NextAction.CONTINUE,
        payload=SqlAnalysisResult(queries=outputs, metrics=metrics, notes=notes),
    )
    return Command(goto=END, update={NODE: output, "query_rows": rows})


def _fail(error: str, rejected: bool = False) -> Command:
    output = SqlAnalysisOutput(
        status=AgentStatus.FAILED,
        summary="The SQL was rejected by the reviewer." if rejected else "The data analysis failed.",
        error=error,
        next_action=NextAction.STOP,
    )
    return Command(goto=END, update={NODE: output, "sql_rejected": rejected})


# -- the agent ----------------------------------------------------------------------------------


def build_graph():
    builder = StateGraph(WorkflowState, context_schema=AgentContext)
    builder.add_node(write_sql)
    builder.add_node(review_sql)
    builder.add_node(run_sql)
    builder.add_edge(START, "write_sql")
    # No more edges: each node chooses the next one with Command(goto=...).
    return builder.compile()  # the checkpointer of the parent workflow is used


SQL_GRAPH = build_graph()


def run(state: WorkflowState, ctx: AgentContext, config: RunnableConfig) -> dict:
    # Passing the parent's config makes the subgraph save its checkpoints inside
    # the run, so a resume continues at review_sql instead of starting over.
    final = SQL_GRAPH.invoke(state, config, context=ctx)
    return {key: final[key] for key in (NODE, "sql_attempt", "sql_approach", "sql_queries", "sql_feedback",
                                        "sql_rejected", "query_rows") if key in final}


SQL_ANALYSIS_AGENT = Agent(
    node_id=NODE,
    run=run,
    output_model=SqlAnalysisOutput,
    step_input=lambda state: {
        "objective": state["orchestrator"].payload.objective,
        "tasks": [s.task for s in state["orchestrator"].payload.steps if s.agent == NodeId.SQL_ANALYSIS],
        "required_views": state["orchestrator"].payload.required_views,
    },
)
