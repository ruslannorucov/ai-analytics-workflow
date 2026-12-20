"""Data Quality Agent: result checks (no database), dataset checks and freshness (local database)."""

import datetime as dt
import uuid

import pytest

from app.agents.context import AgentContext
from app.agents.data_quality import dataset_checks, freshness_check, result_checks
from app.models.agent_outputs import QualityCheck, QualityReport, QueryOutput


def _output(columns, rows, *, hit_row_limit=False):
    return QueryOutput(purpose="test", sql="SELECT 1", columns=columns, row_count=len(rows),
                       hit_row_limit=hit_row_limit, duration_ms=1, sample_rows=rows[:3])


def _checks(columns, rows, **kwargs) -> dict[str, QualityCheck]:
    return {c.name: c for c in result_checks("q1", _output(columns, rows, **kwargs), rows)}


def _months(n, start=dt.date(2026, 1, 1)):
    return [dt.date(start.year + (start.month - 1 + i) // 12, (start.month - 1 + i) % 12 + 1, 1).isoformat()
            for i in range(n)]


def test_clean_result_passes_every_check():
    rows = [{"branch": b, "sales": 100.0 + i} for i, b in enumerate(["Khatai", "Nizami", "Yasamal"])]
    checks = _checks(["branch", "sales"], rows)
    assert {c.status for c in checks.values()} == {"pass"}
    assert set(checks) == {"row_limit", "empty_values", "negative_values", "duplicate_rows"}


def test_no_rows_fails():
    checks = _checks(["branch", "sales"], [])
    assert checks["rows_returned"].status == "fail" and checks["rows_returned"].dimension == "completeness"


def test_row_limit_fails():
    rows = [{"order_id": i, "sales": 1.0} for i in range(5)]
    assert _checks(["order_id", "sales"], rows, hit_row_limit=True)["row_limit"].status == "fail"


def test_empty_negative_and_duplicate_values_are_warnings():
    rows = [
        {"branch": "Khatai", "sales": None, "sales_change": -5.0},
        {"branch": "Nizami", "sales": -20.0, "sales_change": -1.0},
        {"branch": "Nizami", "sales": 30.0, "sales_change": 2.0},
    ]
    checks = _checks(["branch", "sales", "sales_change"], rows)
    assert checks["empty_values"].status == "warning" and checks["empty_values"].failing_rows == 1
    # sales may not be negative; a change may.
    assert checks["negative_values"].status == "warning" and "sales_change" not in checks["negative_values"].detail
    assert checks["negative_values"].failing_rows == 1
    assert checks["duplicate_rows"].status == "warning" and "branch" in checks["duplicate_rows"].detail


def test_exact_duplicate_rows():
    rows = [{"branch": "Khatai", "sales": 10.0}] * 2
    check = _checks(["branch", "sales"], rows)["duplicate_rows"]
    assert check.status == "warning" and "exact duplicates" in check.detail


def test_missing_days_per_branch():
    days = [dt.date(2026, 10, d).isoformat() for d in range(1, 11)]
    rows = [{"day": d, "branch": "Khatai", "sales": 100.0} for d in days if d != "2026-10-05"]
    rows += [{"day": d, "branch": "Nizami", "sales": 100.0} for d in days]
    check = _checks(["day", "branch", "sales"], rows)["missing_periods"]
    assert check.status == "warning" and check.failing_rows == 1
    assert "2026-10-05 (Khatai)" in check.detail and "days" in check.detail


def test_complete_monthly_series_and_an_unusual_month():
    sales = [100.0, 102.0, 98.0, 101.0, 99.0, 103.0, 100.0, 400.0, 97.0, 101.0]
    rows = [{"month": m, "sales": s} for m, s in zip(_months(10), sales)]
    checks = _checks(["month", "sales"], rows)
    assert checks["missing_periods"].status == "pass" and "months" in checks["missing_periods"].detail
    unusual = checks["unusual_values"]
    assert unusual.status == "info" and unusual.failing_rows == 1 and "2026-08-01" in unusual.detail


def test_short_series_has_no_outlier_check():
    rows = [{"month": m, "sales": s} for m, s in zip(_months(4), [1.0, 1.0, 1.0, 50.0])]
    assert "unusual_values" not in _checks(["month", "sales"], rows)


def test_report_lists_problems_worst_first():
    def check(name, status):
        return QualityCheck(name=name, dimension="validity", status=status, scope="q1", detail=name)

    report = QualityReport(checks=[check("a", "info"), check("b", "pass"), check("c", "fail"), check("d", "warning")])
    assert [c.name for c in report.problems] == ["c", "d", "a"]
    assert report.count("pass") == 1


# -- dataset checks and freshness, on the local database -----------------------------------


@pytest.fixture
def restaurant_ctx(datasets):
    return AgentContext(run_id=uuid.uuid4(), llm=None, data_source=datasets.data_source("restaurant"),
                        dataset=datasets.get("restaurant"))


def test_dataset_checks_run_for_the_views_read(restaurant_ctx):
    checks = {c.name: c for c in dataset_checks(restaurant_ctx, ["payments"])}
    assert set(checks) == {"duplicate_payments", "underpaid_checks"}
    duplicates = checks["duplicate_payments"]
    assert duplicates.scope == "dataset" and duplicates.failing_rows > 0  # planted in the demo data
    assert duplicates.status == "warning" and duplicates.recommendation


def test_dataset_checks_skip_views_not_read(restaurant_ctx):
    assert dataset_checks(restaurant_ctx, ["branches"]) == []


def test_a_check_that_cannot_run_is_a_note(restaurant_ctx):
    spec = restaurant_ctx.dataset.quality_checks[0].model_copy(update={"sql": "SELECT count(*) FROM secret_table"})
    dataset = restaurant_ctx.dataset.model_copy(update={"quality_checks": [spec]})
    ctx = AgentContext(run_id=uuid.uuid4(), llm=None, data_source=restaurant_ctx.data_source, dataset=dataset)
    [check] = dataset_checks(ctx, spec.views)
    assert check.status == "info" and "could not run" in check.detail


def test_freshness(restaurant_ctx):
    last = restaurant_ctx.data_source.execute_query(restaurant_ctx.dataset.coverage_sql()).rows[0][1]
    [fresh] = freshness_check(restaurant_ctx, today=last + dt.timedelta(days=1))
    assert fresh.status == "pass"
    [stale] = freshness_check(restaurant_ctx, today=last + dt.timedelta(days=10))
    assert stale.status == "warning" and "10 days ago" in stale.detail


def test_no_freshness_check_without_a_target(datasets):
    ctx = AgentContext(run_id=uuid.uuid4(), llm=None, data_source=datasets.data_source("ecommerce"),
                       dataset=datasets.get("ecommerce"))
    assert ctx.dataset.freshness_days is None and freshness_check(ctx) == []
