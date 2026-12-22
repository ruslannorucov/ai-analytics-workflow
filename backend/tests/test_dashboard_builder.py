"""A whole dashboard from a brief: a fake LLM, recorded results and the real run history."""

import re
import uuid

import pytest
from fastapi.testclient import TestClient

from app.agents import ApprovalDecision
from app.config import load_settings
from app.dashboards import DashboardBuilder, DashboardService, PlanNotPossibleError
from app.dashboards.layout import Wish, arrange
from app.dashboards.models import CardContent
from app.dashboards.planner import MAX_NEW, PickedResults, PlanDraft
from app.history import DashboardNotFoundError
from app.llm import LlmError
from app.main import create_app
from app.models.agent_outputs import Metric
from app.models.enums import RunStatus
from app.workflow.executor import RunExecutor
from app.workflow.runner import WorkflowRunner
from fakes import FakeLlm
from test_chat import _finish, add_result, finished_analysis
from test_dashboards import BARS, LINE, NUMBER, result_of
from test_reports import REPORT
from test_workflow import PLAN as RUN_PLAN
from test_workflow import QUESTION
from test_workflow import REPORT as RUN_REPORT
from test_workflow import SQL as RUN_SQL

BRIEF = "[test] Late deliveries, their peak, and sales by branch"


class Builder:
    """The builder of one dashboard with a fake LLM; remembers the runs it started and stopped."""

    def __init__(self, settings, repository, dashboards, datasets):
        self.repository, self.dashboards = repository, dashboards
        self.id = dashboards.create("[test] From a brief").id
        self.llm, self.started, self.stopped = FakeLlm(), [], []
        self.service = DashboardBuilder(settings, repository, dashboards, datasets, self.started.append,
                                        self.stopped.append, llm_factory=lambda model, budget: self.llm)

    def plan(self, *items, missing=(), **options):
        """Each item is a dict, or (what a line of the prompt contains, other fields) for an existing result."""
        def draft(prompt):
            return PlanDraft(title="Deliveries", missing=list(missing), items=[
                item if isinstance(item, dict) else existing(prompt, *item) for item in items])
        self.llm.answers["PlanDraft"].append(draft)
        return self.service.plan(self.id, BRIEF, **options)

    def build(self, *ids):
        return self.service.build(self.id, ids or [i.id for i in self.read().items])

    def read(self):
        return self.service.read(self.id)

    def cards(self):
        return self.dashboards.view(self.id).cards

    def end(self, status=RunStatus.COMPLETED, error=None):
        """The run that was started last ends."""
        run = self.repository.get_run(self.started[-1])
        if status is RunStatus.COMPLETED:
            _finish(self.repository, run)
        else:
            self.repository.finish_run(run.id, status, error=error)
        self.service.run_finished(run.id)
        return run


def existing(prompt, *words, **fields):
    line = next(line for line in prompt.splitlines() if line.startswith("- ") and all(w in line for w in words))
    return {"source": "existing", "title": "Late rate by month", "result": re.match(r"- (\w+):", line).group(1), **fields}


def new(title, dataset="ecommerce", **fields):
    return {"source": "new", "title": title, "brief": f"[test] {title}, the last 3 months.", "dataset": dataset, **fields}


def picks(*refs):
    return PickedResults(results=[{"result": ref} for ref in refs])


@pytest.fixture
def dashboards(repository, datasets):
    return DashboardService(repository, datasets)


@pytest.fixture
def name():
    return f"[test] {uuid.uuid4().hex[:12]}"  # of an analysis, to find its results in the prompt


@pytest.fixture
def run(repository, name):
    return finished_analysis(repository, name)[1]


@pytest.fixture
def builder(db_settings, repository, dashboards, datasets):
    made = Builder(db_settings, repository, dashboards, datasets)
    yield made
    dashboards.hide(made.id)  # a plan that is not finished must not go on in the next app of the tests


# -- the plan ----------------------------------------------------------------------------------------


def test_a_plan_names_what_exists_and_what_is_new(builder, run, name):
    plan = builder.plan((name, "key number"), (name, "line chart"), new("Sales by branch", "restaurant", width="half"),
                        missing=["Weather is not in the data."], name_it=True)
    assert (plan.status, plan.brief, plan.missing) == ("proposed", BRIEF, ["Weather is not in the data."])
    number, chart, analysis = plan.items
    assert [(i.id, i.place, i.kind, i.status) for i in plan.items] == [
        (1, 1, "existing", "proposed"), (2, 2, "existing", "proposed"), (3, 3, "new", "proposed")]
    assert (number.metric, number.title, number.run_id) == (NUMBER, "Highest monthly late rate", run.id)  # its own name
    assert (chart.chart.query, chart.title, chart.analysis_title) == (LINE.query, "Late rate by month", name)
    assert (analysis.brief, analysis.dataset, analysis.dataset_name, analysis.width) == (
        "[test] Sales by branch, the last 3 months.", "restaurant", "Restaurant demo", "half")
    view = builder.dashboards.view(builder.id)
    assert (view.title, view.cards, view.plan) == ("Deliveries", [], plan)  # nothing is added before the yes
    assert builder.started == []


def test_the_agent_reads_the_results_and_the_data_sources(builder, run, name):
    builder.plan(new("Sales"))
    [call] = builder.llm.calls
    line = next(line for line in call["user"].splitlines() if name in line and "chart" in line)
    assert "late_pct by month" in line and "source Olist e-commerce" in line and "[Monthly late delivery rate]" in line
    assert "covers all data" in line or "calculated" in line
    assert "## restaurant: Restaurant demo" in call["user"] and "net_sales" in call["user"]
    assert "Its data goes up to " in call["user"] and call["user"].endswith(BRIEF)
    assert builder.repository.tokens_used_today() >= 120  # the call counts toward the daily budget


def test_a_plan_drops_what_does_not_exist(builder, run, name):
    invented = {"source": "existing", "title": "Invented", "result": "c9999"}
    plan = builder.plan(invented, (name, "line chart"), (name, "line chart"), new("Nowhere", "oracle"),
                        *[new(f"New {n}") for n in range(MAX_NEW + 1)])
    assert [i.title for i in plan.items] == ["Late rate by month", *[f"New {n}" for n in range(MAX_NEW)]]
    assert [text.split(":")[0] for text in plan.missing] == ["Nowhere", f"New {MAX_NEW}"]
    assert [i.place for i in plan.items] == list(range(1, MAX_NEW + 2))


def test_titles_that_may_become_untrue_are_not_taken(builder, run, name):
    plan = builder.plan((name, "line chart", ), new("Sales"))
    assert plan.items[0].title == "Late rate by month"
    for title in ("Late rate in March", "Late rate rose by 12"):
        def draft(prompt, title=title):
            return PlanDraft(title="x", items=[existing(prompt, name, "line chart", title=title)])
        builder.llm.answers["PlanDraft"].append(draft)
        kept = builder.service.plan(builder.id, BRIEF).items[0]
        assert kept.title == kept.chart.title != title


def test_what_is_on_the_dashboard_is_not_proposed_again(builder, run, name):
    chart = builder.dashboards.report_of(run).charts[0]
    builder.dashboards.add_card(builder.id, run.id, chart=chart)
    builder.plan(new("Sales"))
    prompt = builder.llm.calls[0]["user"]
    assert f"# Already on the dashboard\n- {chart.title}" in prompt
    assert not any(name in line and "chart" in line for line in prompt.splitlines())


def test_a_busy_model_keeps_the_brief(builder):
    builder.llm.answers["PlanDraft"].append(LlmError("Every model is busy."))
    plan = builder.service.plan(builder.id, BRIEF, name_it=True)
    assert (plan.status, plan.error, plan.brief, plan.items) == ("failed", "Every model is busy.", BRIEF, [])
    builder.llm.answers["PlanDraft"].append(ValueError("secret detail"))
    plan = builder.service.plan(builder.id, BRIEF)
    assert "ref" in plan.error and "secret" not in plan.error
    assert builder.dashboards.view(builder.id).title == "[test] From a brief"
    assert builder.plan(new("Sales")).status == "proposed"  # and it can be tried again


# -- building ----------------------------------------------------------------------------------------


def test_existing_results_are_added_at_once(builder, run, name):
    builder.plan((name, "line chart"), (name, "key number"), new("Sales"))
    plan = builder.build(1, 2)
    assert [i.status for i in plan.items] == ["added", "added", "left_out"] and plan.status == "done"
    number, chart = builder.cards()
    assert (number.metric.name, chart.chart.title, chart.size) == (NUMBER, "Late rate by month", "wide")
    assert builder.started == []
    with pytest.raises(PlanNotPossibleError, match="accepted already"):
        builder.build(3)


def test_new_analyses_run_one_after_another_and_land_in_their_place(builder, repository, run, name):
    builder.llm.answers["PickedResults"] += [picks("c1", "n1", "c7"), picks("C1")]
    builder.plan(new("First", width="half", focus="Compare the weekends"), (name, "line chart"), new("Second"))
    plan = builder.build()
    assert [i.status for i in plan.items] == ["running", "added", "waiting"] and len(builder.started) == 1
    first = repository.get_run(builder.started[0])
    analysis = repository.get_analysis(first.analysis_id)
    assert (analysis.title, analysis.brief, analysis.for_dashboard_id, analysis.plan_approved) == (
        "First", "[test] First, the last 3 months.", builder.id, True)
    assert plan.items[0].run_status is RunStatus.PENDING

    builder.end()
    plan = builder.read()
    assert [i.status for i in plan.items] == ["added", "added", "running"] and len(builder.started) == 2
    number, chart, older = builder.cards()
    assert [c.run_id for c in builder.cards()] == [first.id, first.id, run.id]  # in the order of the plan
    assert chart.brief == "Compare the weekends" and older.brief == ""
    assert not builder.dashboards.view(builder.id).insights_due  # one call for all cards, when all are there

    builder.end()
    plan = builder.read()
    assert plan.status == "done" and [i.status for i in plan.items] == ["added"] * 3 and len(builder.started) == 2
    assert len(builder.cards()) == 4 and builder.cards()[-1].chart.title == "Second"  # the title of the plan
    assert builder.dashboards.view(builder.id).insights_due


def test_a_finished_run_is_counted_once(builder):
    builder.plan(new("First"), new("Second"))
    builder.build()
    builder.llm.answers["PickedResults"].append(picks("c1"))
    run = builder.end()
    builder.service.run_finished(run.id)
    assert len(builder.cards()) == 1 and len(builder.started) == 2


def test_the_rule_chooses_when_the_model_does_not_answer(builder):
    builder.plan(new("First"))
    builder.build()
    builder.llm.answers["PickedResults"].append(LlmError("busy"))
    builder.end()
    [card] = builder.cards()
    assert card.kind == "chart" and builder.read().status == "done"


@pytest.mark.parametrize("status, error, note", [
    (RunStatus.FAILED, "Daily token limit is reached.", "Daily token limit is reached."),
    (RunStatus.REJECTED, "x", "You rejected its SQL."),
    (RunStatus.CANCELLED, "x", "You stopped it."),
])
def test_a_failed_analysis_does_not_stop_the_others(builder, repository, status, error, note):
    builder.plan(new("First"), new("Second"))
    builder.build()
    failed = builder.end(status, error)
    plan = builder.read()
    assert [(i.status, i.note) for i in plan.items] == [("failed", note), ("running", None)]

    plan = builder.service.retry(builder.id, 1)
    assert [i.status for i in plan.items] == ["waiting", "running"] and len(builder.started) == 2
    with pytest.raises(PlanNotPossibleError, match="failed"):
        builder.service.retry(builder.id, 2)
    builder.llm.answers["PickedResults"] += [picks("c1"), picks("c1")]
    builder.end()
    again = repository.get_run(builder.started[-1])
    assert (again.analysis_id, again.seq, again.trigger) == (failed.analysis_id, 2, "initial")
    builder.end()
    assert builder.read().status == "done" and len(builder.cards()) == 2


def test_running_it_again_on_its_own_page_counts_too(builder, repository):
    builder.plan(new("First"))
    builder.build()
    failed = builder.end(RunStatus.FAILED, "No.")
    assert builder.read().status == "done"
    again = repository.create_run(failed.question, "test-model", analysis_id=failed.analysis_id)
    with pytest.raises(PlanNotPossibleError, match="working again"):
        builder.service.retry(builder.id, 1)
    builder.started.append(again.id)
    builder.llm.answers["PickedResults"].append(picks("c1"))
    builder.end()
    assert builder.read().items[0].status == "added" and len(builder.cards()) == 1


def test_a_calculation_of_the_chat_is_not_added(builder, repository):
    builder.plan(new("First"))
    builder.build()
    builder.end(RunStatus.FAILED, "No.")
    analysis = repository.get_analysis(builder.read().items[0].analysis_id)
    builder.service.run_finished(add_result(repository, analysis).id)
    assert builder.cards() == []


def test_a_removed_data_source_is_skipped(builder, monkeypatch, datasets):
    builder.plan(new("First", "restaurant"), new("Second"))
    get = datasets.get
    from app.datasets import UnknownDatasetError

    def without_restaurant(dataset_id):
        if dataset_id == "restaurant":
            raise UnknownDatasetError("gone")
        return get(dataset_id)

    monkeypatch.setattr(datasets, "get", without_restaurant)
    plan = builder.build()
    assert [(i.status, i.note) for i in plan.items] == [("failed", "Its data source was removed."), ("running", None)]


def test_stopping_keeps_the_cards(builder, run, name):
    builder.plan((name, "line chart"), new("First"), new("Second"))
    builder.build()
    with pytest.raises(PlanNotPossibleError, match="being built"):
        builder.service.plan(builder.id, BRIEF)
    builder.service.discard(builder.id)
    assert builder.stopped == builder.started and builder.read() is None and len(builder.cards()) == 1
    builder.end(RunStatus.CANCELLED)  # nobody waits for it
    assert len(builder.started) == 1
    with pytest.raises(PlanNotPossibleError, match="no plan"):
        builder.build(1)


def test_a_restart_goes_on_with_the_plan(builder, repository):
    builder.plan(new("First"), new("Second"))
    builder.build()
    builder.service.resume()  # the first one still waits for its approval
    assert len(builder.started) == 1
    repository.finish_run(builder.started[0], RunStatus.FAILED, error="The server stopped.")
    builder.service.resume()
    plan = builder.read()
    assert [(i.status, i.note) for i in plan.items] == [("failed", "The server stopped."), ("running", None)]
    assert len(builder.started) == 2


def test_a_deleted_dashboard_is_left_alone(builder, dashboards):
    builder.plan(new("First"), new("Second"))
    builder.build()
    dashboards.hide(builder.id)
    builder.end()
    assert len(builder.started) == 1
    with pytest.raises(DashboardNotFoundError):
        builder.read()
    builder.id = dashboards.create("[test] For the clean-up").id


# -- the places of the cards -----------------------------------------------------------------------------


def test_the_agent_orders_and_code_fills_the_rows():
    number, line, bars = CardContent(metric=Metric(name="total", value=1)), CardContent(chart=LINE), CardContent(chart=BARS)
    assert arrange([bars, line, number, bars], [Wish(3, "half"), Wish(4, "half"), Wish(9), Wish(1, "wide")]) == [
        (2, "number"), (3, "wide"), (0, "half"), (1, "half")]
    # A half chart with a wide one after it would leave a hole.
    assert arrange([bars, line, bars], [Wish(1, "half"), Wish(2, "wide"), Wish(3)]) == [
        (0, "wide"), (1, "wide"), (2, "wide")]
    # A card somebody adds later comes after those of the agent, by the rule.
    assert arrange([bars, bars, line], [Wish(2, "half"), Wish(1, "half"), Wish()]) == [
        (1, "half"), (0, "half"), (2, "wide")]


# -- with real runs, and the API ----------------------------------------------------------------------------


def test_a_real_run_asks_only_for_its_sql_and_reports_its_end(db_settings, repository, dashboards, datasets, builder):
    """The executor, the approval and the runner are real; only the LLM is fake."""
    settings = db_settings.model_copy(update={"plan_approval": True})
    answers = {"OrchestratorDecision": [RUN_PLAN], "SqlProposal": [RUN_SQL], "InsightReport": [RUN_REPORT]}
    runner = WorkflowRunner(settings, datasets, repository, llm_factory=lambda *args: FakeLlm(answers))
    executor = RunExecutor(runner, max_workers=1)
    futures = []
    service = DashboardBuilder(settings, repository, dashboards, datasets, lambda run: futures.append(executor.start(run)),
                               executor.cancel, llm_factory=lambda model, budget: builder.llm)
    executor.on_finished = service.run_finished
    try:
        builder.service = service
        builder.plan({**new("Late rate"), "brief": QUESTION}, new("Second"))
        builder.build()
        futures[0].result(timeout=30)
        first = builder.read().items[0]
        assert first.run_status is RunStatus.AWAITING_APPROVAL
        assert [s.node_id for s in repository.list_steps(first.run_id)][-1] == "sql_analysis"  # not the plan
        builder.llm.answers["PickedResults"].append(picks("c1"))
        executor.submit_decision(first.run_id, ApprovalDecision(approved=True)).result(timeout=30)
        assert builder.read().items[0].status == "added" and len(builder.cards()) == 1

        futures[1].result(timeout=30)  # the second one started by itself and waits for its SQL
        executor.cancel(builder.read().items[1].run_id)
        executor.shutdown()
        executor._pool.shutdown(wait=True)
    finally:
        executor.shutdown()


def test_a_changed_brief_asks_for_its_plan_again(repository, builder):
    analysis, _ = repository.create_analysis("[test] One", "test-model", plan_approved=True)
    assert repository.rename_analysis(analysis.id, "Another name").plan_approved
    repository.change_brief(analysis.id, "[test] Two", "test-model")
    assert not repository.get_analysis(analysis.id).plan_approved


def test_plan_api(run, name, monkeypatch):
    code = {"X-Access-Code": "open-sesame"}
    with TestClient(create_app(load_settings(demo_access_code="open-sesame"))) as client:
        service = client.app.state.dashboard_builder
        llm = FakeLlm({"PlanDraft": [lambda prompt: PlanDraft(
            title="Deliveries", items=[existing(prompt, name, "line chart"), new("Sales")])]})
        started = []
        monkeypatch.setattr(service, "_llm_factory", lambda model, budget: llm)
        monkeypatch.setattr(service, "_start_run", started.append)
        monkeypatch.setattr(service, "_cancel_run", started.remove)
        url = client.post("/dashboards", json={"title": "[test] Brief"}, headers=code).headers["Location"]
        assert client.get(f"{url}/plan").json() is None and client.get(url).json()["plan"] is None
        body = {"brief": BRIEF, "name_it": True}
        assert client.post(f"{url}/plan", json=body).status_code == 401
        assert client.post(f"{url}/plan", json={"brief": " x "}, headers=code).status_code == 422
        planned = client.post(f"{url}/plan", json=body, headers=code)
        assert planned.status_code == 201 and len(planned.json()["items"]) == 2
        assert client.get(url).json()["title"] == "Deliveries"

        assert client.post(f"{url}/plan/build", json={"items": [1]}).status_code == 401
        assert client.post(f"{url}/plan/build", json={"items": []}, headers=code).status_code == 422
        assert client.post(f"{url}/plan/build", json={"items": [77]}, headers=code).status_code == 409
        built = client.post(f"{url}/plan/build", json={"items": [1, 2]}, headers=code).json()
        assert [i["status"] for i in built["items"]] == ["added", "running"] and len(started) == 1
        assert client.get(f"{url}/plan").json()["items"][1]["run_status"] == "pending"  # reading needs no code
        assert client.post(f"{url}/plan", json=body, headers=code).status_code == 409
        assert client.post(f"{url}/plan/items/1/retry", headers=code).status_code == 409
        assert client.delete(f"{url}/plan").status_code == 401
        assert client.delete(f"{url}/plan", headers=code).status_code == 204
        assert started == [] and len(client.get(url).json()["cards"]) == 1
        assert client.post(f"/dashboards/{uuid.uuid4()}/plan", json=body, headers=code).status_code == 404


def test_a_data_source_is_found_by_its_name_when_only_one_fits(builder):
    olist, unclear, no_question = new("By name", dataset="Olist"), new("Unclear", dataset="demo or commerce"), new("Late rate by month")
    plan = builder.plan(olist, unclear, {**no_question, "brief": None})
    assert [(i.title, i.dataset, i.brief) for i in plan.items] == [
        ("By name", "ecommerce", olist["brief"]), ("Late rate by month", "ecommerce", "Late rate by month")]
    assert plan.missing == ["Unclear: no data source was found for it."]
