"""The chat of a dashboard: a fake LLM, hand-made numbers and the real run history."""

import datetime as dt
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_dashboard_chat, get_run_executor
from app.chat import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from app.config import load_settings
from app.dashboards import DashboardChat, DashboardView, DayNotAvailableError, UnknownDashboardError
from app.dashboards.agent import DashboardDecision
from app.dashboards.chat import context_text, numbers_of
from app.dashboards.compute import compute
from app.history import RunNotFoundError
from app.llm import LlmError
from app.main import create_app
from fakes import FakeLlm
from test_api import RecordingExecutor
from test_dashboards import MONDAY, SPEC, TEMPLATE, daily, parts

# Khatai 330 against a usual 300 (+10%), Yasamal 180 against 200 (-10%): together 510 against 500.
ROWS = daily({"Khatai": [(330, 11)] + [(300, 10)] * 4, "Yasamal": [(180, 9)] + [(200, 10)] * 4})
ITEMS = parts([("Khatai", "lunch", Decimal(330), Decimal(1200)), ("Yasamal", "lunch", Decimal(180), Decimal(800))])


def view_of(day=MONDAY, rows=ROWS, **changes):
    values = dict(id=SPEC.id, title=SPEC.title, dataset="restaurant", dataset_name="Restaurant demo",
                  scope_label="Branch", first_day=dt.date(2025, 12, 1), latest_day=MONDAY, expected_day=MONDAY,
                  notice=None, updated_at=dt.datetime.now(dt.UTC), numbers=compute(SPEC, day, rows, ITEMS, []))
    return DashboardView(**values | changes)


class FakeDashboards:
    def __init__(self, dashboard_id):
        self.id = dashboard_id

    def find(self, dashboard_id):
        if dashboard_id != self.id:
            raise UnknownDashboardError(f"Dashboard {dashboard_id!r} not found.")
        return TEMPLATE, SPEC

    def view(self, dashboard_id, day=None):
        self.find(dashboard_id)
        if day > MONDAY:
            raise DayNotAvailableError(f"There is no data for {day}.")
        return view_of(id=self.id)


class Chat:
    """DashboardChat with a fake LLM; remembers the runs it started."""

    def __init__(self, settings, repository, dashboards, *decisions):
        self.id = dashboards.id
        self.llm, self.started = FakeLlm({"DashboardDecision": list(decisions)}), []
        self.service = DashboardChat(settings, repository, dashboards, self.started.append,
                                     llm_factory=lambda model, budget: self.llm)

    def ask(self, question, **options):
        return self.service.ask(self.id, MONDAY, question, **options)

    def messages(self):
        return self.service.messages(self.id, MONDAY)


@pytest.fixture
def chat(db_settings, repository):
    """Every test asks about a dashboard of its own, so its chat starts empty."""
    dashboards = FakeDashboards(f"test_{uuid.uuid4().hex[:12]}")
    return lambda *decisions: Chat(db_settings, repository, dashboards, *decisions)


def answer(reply):
    return DashboardDecision(action="answer", reply=reply)


OFFER = DashboardDecision(
    action="offer_analysis", reply="Yasamal is 10% below a usual Monday. Why needs a new analysis. Start it?",
    title="Yasamal drop on 21 December",
    brief="[test] Why were Yasamal net sales on 2026-12-21 below the four Mondays before?")
YES = DashboardDecision(action="start_analysis", reply="Started. Approve its plan on its page.")


# -- what the agent reads -----------------------------------------------------------------------


def test_the_agent_reads_the_numbers_of_every_branch():
    context = context_text(view_of(notice="Late."), "Three branches.", "Yasamal", None)
    assert "Day shown: Monday, 2026-12-21" in context and "2026-12-14, 2026-12-07" in context
    assert "Branch chosen on screen: Yasamal." in context and "Notice on the page: Late." in context
    assert "- Net sales: 510 AZN (usual 500, difference +10.00, change +2.0%)" in context
    assert "- Net sales: 180 AZN (usual 200, difference -20.00, change -10.0%)" in context
    assert "lunch: 330 (usual 300, change +10.0%)" in context
    assert "Mon 2026-12-14 500" in context and "Sun 2026-12-20 no data" in context
    assert "None: start_analysis is not possible" in context


def test_no_difference_where_the_change_leaves_a_new_branch_out():
    rows = daily({"Old": [(110, 2)] + [(100, 2)] * 4, "New": [(50, 1), (40, 1)]})
    view = view_of(rows=rows)
    context = context_text(view, "", None, None)
    assert "- Net sales: 160 AZN (usual 100, change +10.0%)" in context  # not "difference +60"
    assert "Too new to compare: New." in context
    assert not any(m.name == "All branches: Net sales, difference" for m in numbers_of(view))


# -- answers ----------------------------------------------------------------------------------------


def test_an_answer_from_the_dashboard_with_a_number_check(chat):
    c = chat(answer("Khatai sold 330 AZN, 30 more than usual (+10%). The 470 of Friday is not on the page."))
    question, reply = c.ask("Which branch did best?", scope="Khatai")
    assert (question.role, question.kind, reply.kind) == ("user", "question", "answer")
    check = reply.details["number_check"]
    assert check["found_elsewhere"] == ["330", "30", "+10"] and check["unmatched"] == ["470"]
    assert "chosen on screen: Khatai" in c.llm.calls[0]["user"]
    assert reply.total_tokens == 120 and c.started == []
    assert [m.id for m in c.messages()] == [question.id, reply.id]


def test_the_chat_is_not_an_analysis(chat, repository):
    c = chat(answer("Fine."))
    question, _ = c.ask("How was the day?")
    chat_id = question.analysis_id
    assert repository.get_analysis(chat_id) is None
    assert chat_id not in [a.id for a in repository.list_analyses(limit=100)]
    for change in (lambda: repository.rename_analysis(chat_id, "x"), lambda: repository.hide_analysis(chat_id)):
        with pytest.raises(RunNotFoundError):
            change()


def test_later_questions_see_the_chat_so_far(chat):
    c = chat(answer("Khatai."), answer("330 AZN."))
    c.ask("Which branch did best?")
    c.ask("How much?")
    assert "user: Which branch did best?\nassistant: Khatai." in c.llm.calls[1]["user"]


def test_an_error_can_be_tried_again_and_a_question_edited(chat):
    c = chat(LlmError("Too many requests."), answer("330 AZN."), answer("180 AZN."))
    question, error = c.ask("Khatai?")
    assert error.kind == "error" and "Too many requests" in error.content
    reply = c.service.retry(c.id, MONDAY, error.id)
    assert reply.content == "330 AZN."
    with pytest.raises(RetryNotPossibleError):
        c.service.retry(c.id, MONDAY, error.id)
    edited, _ = c.ask("Yasamal?", edit_of=question.id)
    assert edited.details == {"edit_of": question.id} and "Khatai?" not in c.llm.calls[2]["user"]
    with pytest.raises(EditNotPossibleError):
        c.ask("Again?", edit_of=question.id)


# -- a new analysis, only after a yes ----------------------------------------------------------------


def test_an_offer_starts_nothing_until_the_button(chat, repository):
    c = chat(OFFER)
    _, offer = c.ask("Why is Yasamal down?")
    assert offer.kind == "offer" and offer.details == {"title": OFFER.title, "brief": OFFER.brief}
    assert c.started == []

    question, started = c.service.accept_offer(c.id, MONDAY, offer.id)
    assert question.details == {"button": True} and started.kind == "new_analysis"
    assert len(c.llm.calls) == 1  # the button calls no LLM
    analysis = next(a for a in repository.list_analyses(limit=100) if str(a.id) == started.details["analysis_id"])
    assert (analysis.title, analysis.brief, analysis.dataset, analysis.kind) == (
        OFFER.title, OFFER.brief, "restaurant", "analysis")
    assert (analysis.dashboard, analysis.dashboard_day) == (c.id, MONDAY)
    [run] = repository.list_analysis_runs(analysis.id)
    assert c.started == [run.id] and (run.question, run.trigger) == (OFFER.brief, "initial")
    with pytest.raises(OfferNotOpenError):
        c.service.accept_offer(c.id, MONDAY, offer.id)


def test_a_yes_in_words_starts_what_was_offered(chat, repository):
    c = chat(OFFER, YES.model_copy(update={"brief": "Something else"}))
    c.ask("Why is Yasamal down?")
    _, started = c.ask("hə, başla")
    assert started.kind == "new_analysis" and started.details["brief"] == OFFER.brief
    assert "Open offer (start_analysis is possible)" in c.llm.calls[1]["user"]
    assert len(c.started) == 1


def test_no_analysis_starts_without_an_offer(chat):
    c = chat(YES, OFFER, answer("Fine."), YES)
    _, reply = c.ask("Start an analysis of Yasamal")
    assert reply.kind == "offer" and "Started" not in reply.content
    assert reply.details["brief"] == "Start an analysis of Yasamal (asked about Restaurant overview, 2026-12-21)"
    c.ask("Why is Yasamal down?")
    c.ask("How is Khatai?")  # the offer is not the last answer any more
    _, late = c.ask("yes")
    assert late.kind == "offer" and c.started == []


def test_wrong_days_create_no_chat(chat, repository):
    c = chat()
    tuesday = MONDAY + dt.timedelta(days=1)
    with pytest.raises(DayNotAvailableError):
        c.service.ask(c.id, tuesday, "How was it?")
    assert repository.get_dashboard_chat(c.id, tuesday) is None
    assert c.messages() == []
    with pytest.raises(UnknownDashboardError):
        c.service.messages("weather", MONDAY)
    with pytest.raises(RunNotFoundError):
        c.service.accept_offer(c.id, MONDAY, 1)


# -- the API -----------------------------------------------------------------------------------------


def test_dashboard_chat_api(chat, repository):
    c = chat(OFFER)
    app = create_app(load_settings(demo_access_code="open-sesame"))
    app.dependency_overrides[get_run_executor] = RecordingExecutor
    app.dependency_overrides[get_dashboard_chat] = lambda: c.service
    url, day = f"/dashboards/{c.id}/messages", {"day": MONDAY.isoformat()}
    code = {"X-Access-Code": "open-sesame"}
    with TestClient(app) as client:
        assert client.get(url, params=day).json() == {"items": []}
        assert client.get(url).status_code == 422
        assert client.get("/dashboards/weather/messages", params=day).status_code == 404
        assert client.post(url, params=day, json={"text": "Why?"}).status_code == 401
        assert client.post(url, params=day, json={"text": "  "}, headers=code).status_code == 422
        assert client.post(url, params={"day": "2027-01-01"}, json={"text": "Why?"}, headers=code).status_code == 404
        response = client.post(url, params=day, json={"text": "Why is Yasamal down?", "scope": "Yasamal"}, headers=code)
        assert response.status_code == 201
        offer = response.json()["items"][1]
        assert client.post(f"{url}/{offer['id']}/accept", params=day).status_code == 401
        accepted = client.post(f"{url}/{offer['id']}/accept", params=day, headers=code)
        assert accepted.status_code == 201
        details = accepted.json()["items"][1]["details"]
        assert client.post(f"{url}/{offer['id']}/accept", params=day, headers=code).status_code == 409
        assert client.post(f"{url}/{offer['id']}/retry", params=day, json={}, headers=code).status_code == 409
        analysis = client.get(f"/analyses/{details['analysis_id']}").json()
        assert (analysis["dashboard"], analysis["dashboard_day"]) == (c.id, MONDAY.isoformat())
        assert len(client.get(url, params=day).json()["items"]) == 4
