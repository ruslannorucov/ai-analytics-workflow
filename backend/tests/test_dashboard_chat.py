"""The chat of a dashboard: a fake LLM, recorded results and the real run history."""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.chat import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from app.config import load_settings
from app.dashboards import DashboardChat, DashboardEmptyError, DashboardService, context
from app.dashboards.agent import DashboardDecision
from app.dashboards.context import read_dashboard
from app.history import DashboardNotFoundError, RunNotFoundError
from app.llm import LlmError
from app.main import create_app
from app.models.enums import RunStatus
from fakes import FakeLlm
from logins import cookie
from test_chat import add_result, finished_analysis
from test_dashboards import BARS, LINE, NUMBER, result_of
from test_reports import QUERY


class Chat:
    """The chat of one dashboard with a fake LLM; remembers the runs it started."""

    def __init__(self, settings, repository, dashboards, datasets, dashboard_id, *decisions):
        self.id = dashboard_id
        self.llm, self.started = FakeLlm({"DashboardDecision": list(decisions)}), []
        self.service = DashboardChat(settings, repository, dashboards, datasets, self.started.append,
                                     llm_factory=lambda model, budget: self.llm)

    def ask(self, question, **options):
        return self.service.ask(self.id, question, **options)

    def prompt(self, call=-1):
        return self.llm.calls[call]["user"]


@pytest.fixture
def dashboards(repository, datasets):
    return DashboardService(repository, datasets)


@pytest.fixture
def run(repository):
    return finished_analysis(repository)[1]


@pytest.fixture
def dashboard(dashboards, run):
    """A chart and a key number of the same analysis (e-commerce)."""
    created = dashboards.create("Deliveries", run.id, chart=LINE)
    dashboards.add_card(created.id, run.id, metric=NUMBER)
    return created


@pytest.fixture
def chat(db_settings, repository, dashboards, datasets, dashboard):
    def of(*decisions, on=dashboard):
        return Chat(db_settings, repository, dashboards, datasets, on.id, *decisions)

    return of


def answer(reply, *sources):
    return DashboardDecision(action="answer", reply=reply, sources=list(sources))


OFFER = DashboardDecision(
    action="offer_analysis", reply="Late deliveries peaked at 21.4%. Why needs a new analysis. Start it?",
    title="March 2018 peak", brief="[test] Why did late deliveries peak in March 2018?", dataset="ecommerce",
    sources=["card 2"])
YES = DashboardDecision(action="start_analysis", reply="Started. Approve its plan on its page.")


# -- answers ---------------------------------------------------------------------------------------


def test_an_answer_names_its_sources_and_its_numbers_are_checked(chat, dashboards, repository, run, dashboard):
    c = chat(answer("The peak was 21.4% in March 2018. The 47.5% of April is invented.", "Card 2", "result 1", "card 9"),
             answer("12%."))
    question, reply = c.ask("When was the peak?")
    assert (question.role, question.kind, reply.kind) == ("user", "question", "answer")
    line, tile = dashboards.view(dashboard.id).cards[1], dashboards.view(dashboard.id).cards[0]
    assert [(s["type"], s.get("card_id"), s["title"]) for s in reply.details["sources"]] == [
        ("card", str(line.id), LINE.title), ("analysis", None, repository.get_analysis(run.analysis_id).title)]
    assert {s["analysis_id"] for s in reply.details["sources"]} == {str(run.analysis_id)}
    assert reply.details["sources"][0]["dataset_name"] == "Olist e-commerce" and reply.details["sources"][0]["data_at"]
    assert reply.details["number_check"]["unmatched"] == ["47.5"]
    assert reply.total_tokens == 120 and c.started == []

    prompt = c.prompt()
    assert f'card 1: key number "{tile.metric.description}" = 21.4 %' in prompt
    assert f'card 2: line chart "{LINE.title}"' in prompt and "2018-05 | 12.0" in prompt and QUERY.sql in prompt
    assert "(result 1)" in prompt and "hypothesis: Daşıyıcı tutumu az idi." in prompt
    assert "- ecommerce: Olist e-commerce." in prompt and "- restaurant" not in prompt
    assert "None: start_analysis is not possible" in prompt

    c.ask("And in May?")
    assert "user: When was the peak?\nassistant: The peak was" in c.prompt()
    assert len(c.service.messages(dashboard.id)) == 4


def test_a_dashboard_has_one_chat_that_is_not_an_analysis(chat, repository, dashboards, dashboard):
    c = chat(answer("Yes."), answer("No."))
    assert c.service.messages(dashboard.id) == []
    first, _ = c.ask("One?")
    second, _ = c.ask("Two?")
    chat_id = first.analysis_id
    assert second.analysis_id == chat_id and repository.get_analysis(chat_id) is None
    assert chat_id not in [a.id for a in repository.list_analyses(limit=100)]
    for change in (lambda: repository.rename_analysis(chat_id, "x"), lambda: repository.hide_analysis(chat_id)):
        with pytest.raises(RunNotFoundError):
            change()
    assert chat(on=dashboards.create("Another one")).service.messages(dashboard.id) != []
    dashboards.hide(dashboard.id)
    for call in (lambda: c.ask("Three?"), lambda: c.service.messages(dashboard.id)):
        with pytest.raises(DashboardNotFoundError):
            call()


def test_an_empty_dashboard_has_nothing_to_ask_about(chat, dashboards):
    empty = dashboards.create("Empty")
    c = chat(on=empty)
    with pytest.raises(DashboardEmptyError):
        c.ask("Hello?")
    assert c.llm.calls == [] and c.service.messages(empty.id) == []


def test_an_error_can_be_tried_again_and_a_question_edited(chat, dashboard):
    c = chat(LlmError("Too many requests."), answer("21.4%."), answer("12%."))
    with pytest.raises(RetryNotPossibleError):
        c.service.retry(dashboard.id, 1)
    question, error = c.ask("March?")
    assert error.kind == "error" and "Too many requests" in error.content
    assert c.service.retry(dashboard.id, error.id).content == "21.4%."
    with pytest.raises(RetryNotPossibleError):
        c.service.retry(dashboard.id, error.id)
    edited, _ = c.ask("May?", edit_of=question.id)
    assert edited.details == {"edit_of": question.id} and "March?" not in c.prompt()
    with pytest.raises(EditNotPossibleError):
        c.ask("Again?", edit_of=question.id)


# -- what it knows -----------------------------------------------------------------------------------


def test_it_reads_the_other_results_of_the_analyses_behind_the_cards(repository, dashboards, datasets, run, dashboard):
    analysis = repository.get_analysis(run.analysis_id)
    add_result(repository, analysis, "[test] Late rate by state.")
    failed = repository.create_run("[test] It failed.", "test-model", analysis_id=analysis.id, trigger="chat")
    repository.finish_run(failed.id, RunStatus.FAILED, error="stopped in test")
    _, finished = repository.create_analysis("[test] Started from the chat", "test-model", "ecommerce", for_dashboard_id=dashboard.id)
    basis = read_dashboard(dashboards.view(dashboard.id), repository, datasets)
    assert "[test] Late rate by state." in basis.text and "[test] It failed." not in basis.text
    assert "Still working, no result yet. Its task: [test] Started from the chat" in basis.text
    kinds = [s["type"] for s in basis.sources.values()]
    assert (kinds.count("analysis"), kinds.count("card")) == (3, 2)
    assert basis.sources["result 1"]["run_id"] == str(run.id)  # the results on the page come first
    repository.finish_run(finished.id, RunStatus.FAILED, error="stopped in test")

    repository.hide_analysis(analysis.id)
    basis = read_dashboard(dashboards.view(dashboard.id), repository, datasets)
    assert "Its analysis was deleted" in basis.text and "[test] Late rate by state." not in basis.text
    assert basis.sources["card 1"]["analysis_id"] is None and "result 1" not in basis.sources


def test_every_card_names_its_own_data_source(repository, dashboards, datasets, dashboard):
    dashboards.add_card(dashboard.id, result_of(repository, "restaurant").id, chart=BARS)
    dashboards.add_card(dashboard.id, result_of(repository, "file_0123456789ab").id, chart=BARS)
    basis = read_dashboard(dashboards.view(dashboard.id), repository, datasets)
    assert basis.datasets == {"ecommerce": "Olist e-commerce", "restaurant": "Restaurant demo"}  # not the removed file
    assert "Data source: Uploaded file (removed)" in basis.text


def test_a_large_dashboard_is_cut_and_says_so(repository, dashboards, datasets, run, dashboard, monkeypatch):
    monkeypatch.setattr(context, "MAX_ROWS_TEXT", 40)
    monkeypatch.setattr(context, "MAX_RESULTS_TEXT", 100)
    add_result(repository, repository.get_analysis(run.analysis_id), "[test] Late rate by state.")
    view = dashboards.view(dashboard.id)
    chart = view.cards[1]
    days = [{"month": f"2018-01-{n:02}", "late_pct": float(n % 7)} for n in range(1, 29)]
    view.cards[1] = chart.model_copy(update={"query": chart.query.model_copy(update={"chart_rows": days, "row_count": 90})})
    basis = read_dashboard(view, repository, datasets)
    assert "Rows (28 of 90 rows are stored; the first and the last 3 are listed):" in basis.text
    assert "2018-01-03 | 3.0\n...\n2018-01-26" in basis.text and "2018-01-10 |" not in basis.text
    assert "Highest late_pct, of all stored rows: month 2018-01-06, late_pct 6.0" in basis.text
    assert "Results that did not fit here" in basis.text and "- result 2:" in basis.text
    assert "[test] Late rate by state." not in basis.text


def test_numbers_an_answer_may_use(chat):
    c = chat(answer("In March 2018, calculated on 22 December 2026, it was 21.4%, not 25%."))
    _, reply = c.ask("Was it 25%?")
    unmatched = reply.details["number_check"]["unmatched"]
    assert "21.4" not in unmatched and "25" not in unmatched


# -- offers ----------------------------------------------------------------------------------------------


def test_an_offer_starts_nothing_until_the_button(chat, repository, dashboard):
    c = chat(OFFER)
    _, offer = c.ask("Why was March so bad?")
    assert offer.kind == "offer" and c.started == []
    details = offer.details
    assert (details["title"], details["brief"], details["dataset"], details["dataset_name"]) == (
        OFFER.title, OFFER.brief, "ecommerce", "Olist e-commerce")
    assert details["sources"][0]["type"] == "card" and details["number_check"]["unmatched"] == []

    question, started = c.service.accept_offer(dashboard.id, offer.id)
    assert question.details == {"button": True} and started.kind == "new_analysis"
    assert len(c.llm.calls) == 1  # the button calls no LLM
    analysis = repository.get_analysis(uuid.UUID(started.details["analysis_id"]))
    assert (analysis.title, analysis.brief, analysis.dataset, analysis.kind, analysis.for_dashboard_id) == (
        OFFER.title, OFFER.brief, "ecommerce", "analysis", dashboard.id)
    [run] = repository.list_analysis_runs(analysis.id)
    assert c.started == [run.id] and (run.question, run.trigger) == (OFFER.brief, "initial")  # its plan needs approval
    with pytest.raises(OfferNotOpenError):
        c.service.accept_offer(dashboard.id, offer.id)


def test_a_yes_in_words_starts_what_was_offered(chat):
    c = chat(OFFER, YES.model_copy(update={"brief": "Something else", "dataset": "restaurant"}))
    c.ask("Why was March so bad?")
    _, started = c.ask("hə, başla")
    assert started.kind == "new_analysis" and started.details["brief"] == OFFER.brief
    assert started.details["dataset_name"] == "Olist e-commerce"
    assert "Open offer (start_analysis is possible)" in c.prompt() and len(c.started) == 1


def test_no_analysis_starts_without_an_offer(chat):
    c = chat(YES, OFFER, answer("Fine."), YES)
    _, reply = c.ask("Start an analysis of March")
    assert reply.kind == "offer" and "Started" not in reply.content
    assert reply.details["brief"] == "Start an analysis of March (asked about the dashboard Deliveries)"
    c.ask("Why was March so bad?")
    c.ask("How was May?")  # the offer is not the last answer any more
    _, late = c.ask("yes")
    assert late.kind == "offer" and c.started == []


def test_the_code_never_picks_among_several_data_sources(chat, repository, dashboards, dashboard):
    dashboards.add_card(dashboard.id, result_of(repository, "restaurant").id, chart=BARS)
    c = chat(OFFER.model_copy(update={"dataset": None}), OFFER.model_copy(update={"dataset": "file_0123456789ab"}),
             OFFER.model_copy(update={"dataset": "restaurant"}))
    for question in ("Why?", "Why was it?"):
        _, reply = c.ask(question)
        assert reply.kind == "clarification" and "Restaurant demo" in reply.content and "Olist e-commerce" in reply.content
    assert c.ask("The restaurants")[1].details["dataset"] == "restaurant"


def test_no_new_analysis_when_the_data_was_removed(chat, repository, dashboards, datasets, dashboard, monkeypatch):
    c = chat(OFFER, YES)
    _, offer = c.ask("Why was March so bad?")
    monkeypatch.setattr(datasets, "_templates", {})
    with pytest.raises(OfferNotOpenError, match="data source"):
        c.service.accept_offer(dashboard.id, offer.id)
    _, reply = c.ask("yes")
    assert reply.kind == "answer" and "removed" in reply.content and c.started == []
    monkeypatch.undo()

    removed = dashboards.create("A file", result_of(repository, "file_0123456789ab").id, chart=BARS)
    c = chat(OFFER, on=removed)
    _, reply = c.ask("Why?")
    assert reply.kind == "answer" and "removed" in reply.content


# -- the endpoints -----------------------------------------------------------------------------------------


def test_the_endpoints(chat, dashboard, dashboards, monkeypatch):
    fake = chat(OFFER, LlmError("Too many requests."), answer("21.4%."))
    url = f"/dashboards/{dashboard.id}/messages"
    with TestClient(create_app(load_settings(access_mode="public_view"))) as client:
        code = cookie(client)
        monkeypatch.setattr(client.app.state.run_executor, "start", fake.started.append)
        monkeypatch.setattr("app.chat.base.create_llm_client", lambda *args: fake.llm)
        assert client.get(url).json() == {"items": []}  # reading needs no login
        assert client.post(url, json={"text": "Why?"}).status_code == 401
        assert client.post(url, json={"text": "  "}, headers=code).status_code == 422
        asked = client.post(url, json={"text": "Why?"}, headers=code)
        assert asked.status_code == 201
        offer = asked.json()["items"][1]
        assert client.post(f"{url}/{offer['id']}/accept").status_code == 401
        started = client.post(f"{url}/{offer['id']}/accept", headers=code).json()["items"][1]
        assert client.post(f"{url}/{offer['id']}/accept", headers=code).status_code == 409
        analysis = client.get(f"/analyses/{started['details']['analysis_id']}").json()
        assert analysis["for_dashboard_id"] == str(dashboard.id) and len(fake.started) == 1

        error = client.post(url, json={"text": "And May?"}, headers=code).json()["items"][1]
        again = client.post(f"{url}/{error['id']}/retry", headers=code)
        assert [m["content"] for m in again.json()["items"]] == ["21.4%."]
        assert client.post(f"{url}/{error['id']}/retry", headers=code).status_code == 409
        assert len(client.get(url).json()["items"]) == 7

        empty = dashboards.create("Empty")
        assert client.post(f"/dashboards/{empty.id}/messages", json={"text": "Hi"}, headers=code).status_code == 409
        assert client.get(f"/dashboards/{uuid.uuid4()}/messages").status_code == 404
