"""The analysis the chat evaluation talks about: fixed, so every case sees the same context.

Two finished calculations of an Olist delivery-delay analysis, written out by hand
from real query results (rounded): the monthly late delivery rate with its change
from the month before, and the late rate by customer state in 2018. Each has the
chart its report shows. No database is needed: the chat agent only reads this.
"""

import datetime as dt
import uuid

from app.chat.context import Calculation, context_text
from app.history.models import Analysis, Run
from app.models.agent_outputs import (
    AnalysisPlan,
    ChartSpec,
    InsightReport,
    QueryOutput,
    SqlAnalysisResult,
)
from app.models.enums import RunStatus

BRIEF = "Analyze why customer delivery delays increased during the last three months."
DATASET = "Olist e-commerce"
_ANALYSIS_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
_CREATED = dt.datetime(2026, 12, 1, 9, 0, tzinfo=dt.UTC)

_MONTHS = [  # purchase_month, orders, late_rate_pct, change_pp
    ("2017-10-01", 4631, 4.2, -1.1), ("2017-11-01", 7544, 12.4, 8.2), ("2017-12-01", 5673, 7.5, -4.9),
    ("2018-01-01", 7269, 5.7, -1.8), ("2018-02-01", 6728, 14.1, 8.4), ("2018-03-01", 7211, 19.0, 4.9),
    ("2018-04-01", 6939, 4.5, -14.5), ("2018-05-01", 6873, 6.6, 2.1), ("2018-06-01", 6167, 1.2, -5.4),
    ("2018-07-01", 6292, 3.4, 2.2), ("2018-08-01", 6512, 6.2, 2.8),
]
_STATES = [  # customer_state, orders, late_rate_pct
    ("AL", 241, 23.9), ("MA", 418, 19.7), ("SE", 190, 16.6), ("PI", 279, 16.0), ("CE", 760, 15.3),
    ("BA", 1906, 14.2), ("ES", 1135, 13.9), ("RJ", 6915, 13.5), ("SC", 2101, 10.6), ("SP", 23540, 5.9),
]


def _run(seq: int, question: str, trigger: str) -> Run:
    return Run(
        id=uuid.UUID(f"00000000-0000-4000-8000-00000000001{seq}"), analysis_id=_ANALYSIS_ID, seq=seq,
        trigger=trigger, question=question, model="eval", dataset="ecommerce", status=RunStatus.COMPLETED,
        created_at=_CREATED, started_at=_CREATED, finished_at=_CREATED, duration_ms=40_000,
        prompt_tokens=0, completion_tokens=0, total_tokens=0, cost_estimate_usd=None, final_result=None, error=None,
    )


def _query(purpose: str, sql: str, columns: list[str], rows: list[tuple]) -> QueryOutput:
    records = [dict(zip(columns, row)) for row in rows]
    return QueryOutput(purpose=purpose, sql=sql, columns=columns, row_count=len(records), hit_row_limit=False,
                       duration_ms=120, sample_rows=records[:10], chart_rows=records)


MONTHLY = _query(
    "Monthly late delivery rate",
    "WITH m AS (SELECT date_trunc('month', order_purchase_timestamp)::date AS purchase_month, count(*) AS orders, "
    "round(100.0 * avg((order_delivered_customer_date > order_estimated_delivery_date)::int), 1) AS late_rate_pct "
    "FROM olist.orders WHERE order_status = 'delivered' GROUP BY 1) SELECT purchase_month, orders, late_rate_pct, "
    "late_rate_pct - lag(late_rate_pct) OVER (ORDER BY purchase_month) AS change_pp FROM m "
    "WHERE purchase_month BETWEEN '2017-10-01' AND '2018-08-01' ORDER BY 1",
    ["purchase_month", "orders", "late_rate_pct", "change_pp"], _MONTHS,
)
BY_STATE = _query(
    "Late delivery rate by customer state in 2018",
    "SELECT c.customer_state, count(*) AS orders, round(100.0 * avg((o.order_delivered_customer_date > "
    "o.order_estimated_delivery_date)::int), 1) AS late_rate_pct FROM olist.orders o JOIN olist.customers c "
    "USING (customer_id) WHERE o.order_purchase_timestamp >= '2018-01-01' GROUP BY 1 ORDER BY 3 DESC LIMIT 10",
    ["customer_state", "orders", "late_rate_pct"], _STATES,
)


def calculations() -> list[Calculation]:
    first = Calculation(
        run=_run(1, BRIEF, "initial"),
        plan=AnalysisPlan(objective="Find when and how much the late delivery rate rose.",
                          steps=[{"step_id": 1, "agent": "sql_analysis", "task": "Monthly late delivery rate."},
                                 {"step_id": 2, "agent": "insight", "task": "Explain the change."}]),
        result=SqlAnalysisResult(queries=[MONTHLY], metrics=[
            {"name": "late_rate_peak_pct", "value": 19.0, "unit": "%", "description": "Highest monthly late rate (March 2018)"},
            {"name": "late_rate_latest_pct", "value": 6.2, "unit": "%", "description": "Late rate in August 2018"},
        ]),
        report=InsightReport(
            headline="Late deliveries peaked at 19.0% in March 2018 and fell back to 6.2% by August.",
            answer="The share of late orders rose from 5.7% in January 2018 to 19.0% in March, then fell to 4.5% in April.",
            verified_findings=[{"statement": "The late rate peaked at 19.0% in March 2018.",
                                "evidence": ["late_rate_peak_pct"]}],
            hypotheses=[{"statement": "Carrier capacity was short after Carnival.", "rationale": "The peak follows February.",
                         "how_to_verify": "Late rate by carrier per month.", "confidence": "medium"}],
        ),
        charts=[ChartSpec(query=MONTHLY.purpose, type="line", x="purchase_month", y=["late_rate_pct"],
                          title="Late deliveries peaked in March 2018",
                          caption="The share of late orders by purchase month.")],
    )
    second = Calculation(
        run=_run(2, "Late delivery rate by customer state in 2018", "chat"),
        plan=AnalysisPlan(objective="Compare the late delivery rate of the states in 2018.",
                          steps=[{"step_id": 1, "agent": "sql_analysis", "task": "Late rate by customer state."},
                                 {"step_id": 2, "agent": "insight", "task": "Name the worst states."}]),
        result=SqlAnalysisResult(queries=[BY_STATE], metrics=[
            {"name": "worst_state_late_pct", "value": 23.9, "unit": "%", "description": "Late rate in AL, the worst state"},
            {"name": "sp_late_pct", "value": 5.9, "unit": "%", "description": "Late rate in SP"},
        ]),
        report=InsightReport(
            headline="Alagoas (AL) had the highest late rate in 2018 at 23.9%; São Paulo the lowest at 5.9%.",
            answer="Northeastern states were late most often. SP, with the most orders, was late on 5.9% of them.",
            verified_findings=[{"statement": "AL had the highest late rate in 2018 (23.9%).",
                                "evidence": ["worst_state_late_pct"]}],
        ),
        charts=[ChartSpec(query=BY_STATE.purpose, type="hbar", x="customer_state", y=["late_rate_pct"],
                          title="Alagoas was late most often in 2018",
                          caption="Late delivery rate of the ten states with the highest rate.")],
    )
    return [first, second]


def analysis() -> Analysis:
    return Analysis(id=_ANALYSIS_ID, title="Delivery delays", brief=BRIEF, dataset="ecommerce", kind="analysis",
                    created_at=_CREATED)


def context(open_seq: int | None) -> str:
    """The analysis as the chat agent reads it, with calculation `open_seq` open on screen."""
    return context_text(analysis(), calculations(), DATASET, open_seq=open_seq)
