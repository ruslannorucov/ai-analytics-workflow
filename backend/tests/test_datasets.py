"""Dataset templates: they load, they are valid, and every SQL they hold runs.

The first tests need no database. The ones that take `datasets` run each
template's metric, coverage and verified SQL through the SQL guard on the real
database, so a template cannot teach the agents a query that fails.
"""

import datetime as dt
from pathlib import Path

import pytest
from fakes import FakeLlm

from app.agents import ApprovalDecision
from app.agents.orchestrator import OrchestratorDecision
from app.agents.state import SqlProposal
from app.datasets import (
    DatasetCatalog,
    DatasetError,
    UnknownDatasetError,
    describe_coverage,
    load_template,
    load_templates,
    template_files,
)
from app.datasource import QueryRejectedError
from app.models.agent_outputs import InsightReport
from app.models.enums import RunStatus
from app.workflow.runner import WorkflowRunner

TEMPLATES = load_templates()
IDS = [t.id for t in TEMPLATES]


# -- templates (no database) ------------------------------------------------------------


def test_bundled_templates():
    assert IDS == ["bank", "ecommerce", "restaurant"]  # sorted by file name when DATASETS is empty
    restaurant = load_template(template_files()["restaurant"])
    assert restaurant.schema_name == "restaurant_analytics" and restaurant.currency == "AZN"
    assert {"net_sales", "avg_check", "food_cost_pct"} <= {m.name for m in restaurant.metrics}


def test_enabled_datasets_keep_their_order_and_unknown_ones_fail():
    assert [t.id for t in load_templates(enabled=["restaurant", "ecommerce"])] == ["restaurant", "ecommerce"]
    with pytest.raises(UnknownDatasetError, match="Unknown dataset.*weather"):
        load_templates(enabled=["weather"])


@pytest.mark.parametrize("template", TEMPLATES, ids=IDS)
def test_prompt_holds_the_business_knowledge(template):
    full = template.to_prompt()
    assert template.name in full
    for metric in template.metrics:
        assert f"- {metric.name}" in full and metric.expression in full
    for rule in template.instructions:
        assert rule in full
    assert "Verified example queries" in full
    assert "Verified example queries" not in template.to_prompt(with_examples=False)  # Orchestrator: no SQL


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


BASE = '''
id = "demo"
name = "Demo"
description = "A demo."
domain = "demo"
schema = "demo_views"
'''


def test_invalid_templates_are_refused_with_the_reason(tmp_path):
    assert load_template(_write(tmp_path, "demo.toml", BASE)).id == "demo"
    with pytest.raises(DatasetError, match="the file must be demo.toml"):
        load_template(_write(tmp_path, "other.toml", BASE))
    with pytest.raises(DatasetError, match="Invalid dataset template.*schema"):
        load_template(_write(tmp_path, "demo.toml", BASE.replace('"demo_views"', '"demo; DROP TABLE x"')))
    with pytest.raises(DatasetError, match="duplicate metric names: sales"):
        metric = '\n[[metrics]]\nname = "sales"\ndescription = "x"\nview = "v"\nexpression = "sum(x)"\n'
        load_template(_write(tmp_path, "demo.toml", BASE + metric + metric))
    with pytest.raises(DatasetError, match="Extra inputs are not permitted"):
        load_template(_write(tmp_path, "demo.toml", BASE + 'password = "secret"\n'))
    with pytest.raises(DatasetError, match="Cannot read"):
        load_template(_write(tmp_path, "demo.toml", "id = "))


def test_catalog_checks_the_default():
    with pytest.raises(UnknownDatasetError, match="DEFAULT_DATASET 'weather'"):
        DatasetCatalog(TEMPLATES, lambda t: None, default="weather")
    catalog = DatasetCatalog(TEMPLATES, lambda t: None)
    assert catalog.default_id == "bank"  # the first one
    with pytest.raises(UnknownDatasetError):
        catalog.get("weather")


def test_coverage_names_the_incomplete_months():
    text = describe_coverage(dt.date(2025, 12, 1), dt.date(2026, 12, 19))
    assert text.startswith("The data covers 2025-12-01 to 2026-12-19")
    assert "December 2026 is incomplete: it has data only up to day 19." in text
    assert "December 2025" not in text  # starts on the 1st: complete
    edges = describe_coverage(dt.datetime(2016, 9, 4, 21, 15), dt.datetime(2018, 10, 31, 8, 0))
    assert "September 2016 is incomplete" in edges and "October 2018" not in edges
    assert describe_coverage(None, None) is None


# -- templates against the database ----------------------------------------------------


@pytest.mark.parametrize("dataset_id", IDS)
def test_template_matches_the_database(datasets, dataset_id):
    template = datasets.get(dataset_id)
    source = datasets.data_source(dataset_id)
    schema = source.get_schema()
    columns = {(table.name, column.name) for table in schema.tables for column in table.columns}
    assert template.views_used() <= set(schema.table_names)
    for dimension in template.dimensions:
        assert (dimension.view, dimension.column) in columns, dimension.name
    for relation in template.relationships:
        assert (relation.from_view, relation.from_column) in columns
        assert (relation.to_view, relation.to_column) in columns
    assert template.dates
    for date in template.dates:
        for column in (date.column, *date.also):
            assert (date.view, column) in columns


@pytest.mark.parametrize("dataset_id", IDS)
def test_every_template_query_runs(datasets, dataset_id):
    template = datasets.get(dataset_id)
    source = datasets.data_source(dataset_id)
    for metric in template.metrics:
        result = source.execute_query(template.metric_sql(metric))  # through the SQL guard
        assert result.row_count == 1 and result.rows[0][0] is not None, metric.name
    for query in template.verified_queries:
        assert source.execute_query(query.sql).row_count > 0, query.question
    first, last = source.execute_query(template.coverage_sql()).rows[0]
    assert first is not None and first <= last
    for check in template.quality_checks:  # one number: how many rows have the problem
        result = source.execute_query(check.sql)
        assert result.columns and len(result.columns) == 1 and result.row_count == 1, check.name
        assert isinstance(result.rows[0][0], int) and result.rows[0][0] >= 0, check.name


@pytest.mark.parametrize("dataset_id", ["restaurant", "bank"])
def test_dimension_values_are_the_values_in_the_data(datasets, dataset_id):
    template = datasets.get(dataset_id)
    source = datasets.data_source(dataset_id)
    for dimension in template.dimensions:
        if dimension.values:
            sql = (f"SELECT DISTINCT {dimension.column} FROM {template.schema_name}.{dimension.view} "
                   f"WHERE {dimension.column} IS NOT NULL")
            found = {row[0] for row in source.execute_query(sql).rows}
            assert found == set(dimension.values), dimension.name


def test_a_run_reads_only_its_own_dataset(datasets):
    """The SQL guard of a restaurant run refuses the e-commerce views, and the other way round."""
    with pytest.raises(QueryRejectedError):
        datasets.data_source("restaurant").validate_query("SELECT count(*) FROM analytics.orders")
    with pytest.raises(QueryRejectedError):
        datasets.data_source("ecommerce").validate_query("SELECT count(*) FROM restaurant_analytics.orders")


# -- a run on the restaurant dataset ----------------------------------------------------

RESTAURANT_SQL = """
SELECT date_trunc('month', order_date)::date AS month, branch, sum(net_sales) AS net_sales
FROM restaurant_analytics.orders WHERE status = 'completed'
GROUP BY 1, 2 ORDER BY 1, 2
"""


def test_restaurant_run_gets_the_business_context(db_settings, datasets, repository):
    plan = OrchestratorDecision(answerable=True, reason="orders has net sales by branch.", plan={
        "objective": "Compare monthly net sales by branch.",
        "steps": [
            {"step_id": 1, "agent": "sql_analysis", "task": "Monthly net_sales by branch."},
            {"step_id": 2, "agent": "insight", "task": "Explain.", "depends_on": [1]},
        ],
        "required_views": ["orders"],
    })
    sql = SqlProposal(approach="One query.", queries=[{"purpose": "Monthly net sales by branch",
                                                       "sql": RESTAURANT_SQL}])
    report = InsightReport(headline="Sabail sells the most.", answer="Sabail leads every month.",
                           verified_findings=[], hypotheses=[])
    llm = FakeLlm({"OrchestratorDecision": [plan], "SqlProposal": [sql], "InsightReport": [report]})
    runner = WorkflowRunner(db_settings, datasets, repository, llm_factory=lambda *args: llm)

    outcome = runner.submit("[test] Which branch sells the most?", dataset="restaurant")
    outcome = runner.resume(outcome.run_id, ApprovalDecision(approved=True))
    assert outcome.status in (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW)
    assert repository.get_run(outcome.run_id).dataset == "restaurant"

    planning = llm.calls_for("OrchestratorDecision")[0]["user"]
    assert "Schema: restaurant_analytics." in planning and "analytics.order_delivery" not in planning
    assert "Dataset: Restaurant demo" in planning and "Metric definitions" in planning
    assert "Data period: The data covers 2025-12-01 to " in planning
    assert "Verified example queries" not in planning
    writing = llm.calls_for("SqlProposal")[0]["user"]
    assert "Verified example queries" in writing
    assert "Money amounts are in AZN." in llm.calls_for("InsightReport")[0]["user"]

    steps = {step.node_id: step for step in repository.list_steps(outcome.run_id)}
    assert steps["orchestrator"].input == {"question": "[test] Which branch sells the most?", "dataset": "restaurant"}
    repository.hide_run(outcome.run_id)


def test_unknown_dataset_is_refused_before_the_run_is_recorded(db_settings, datasets, repository):
    runner = WorkflowRunner(db_settings, datasets, repository, llm_factory=lambda *args: FakeLlm())
    with pytest.raises(UnknownDatasetError):
        runner.submit("[test] anything", dataset="weather")
