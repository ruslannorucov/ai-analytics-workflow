"""The chat of a dashboard: a fake LLM, hand-made numbers and the real run history."""

import datetime as dt
import uuid

import pytest

from app.chat import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from app.dashboards.agent import DashboardDecision
from app.dashboards.chat import ChatBasis, DashboardChat
from app.history import RunNotFoundError
from app.llm import LlmError
from app.models.agent_outputs import Metric
from fakes import FakeLlm

BASIS = ChatBasis(title="Branch sales", text="Net sales by branch: Khatai 330 AZN, Yasamal 180 AZN.",
                  numbers=[Metric(name="Khatai", value=330), Metric(name="Yasamal", value=180)])


class Chat:
    """DashboardChat with a fake LLM; remembers the runs it started."""

    def __init__(self, settings, repository, chat, *decisions):
        self.chat = chat
        self.llm, self.started = FakeLlm({"DashboardDecision": list(decisions)}), []
        self.service = DashboardChat(settings, repository, lambda _: BASIS, self.started.append,
                                     llm_factory=lambda model, budget: self.llm)

    def ask(self, question, **options):
        return self.service.reply(self.chat.id, question, **options)


@pytest.fixture
def chat(db_settings, repository):
    """Every test asks about a dashboard of its own, so its chat starts empty."""
    row = repository.open_dashboard_chat(f"test_{uuid.uuid4().hex[:12]}", dt.date(2026, 12, 21), BASIS.title, "restaurant")
    return lambda *decisions: Chat(db_settings, repository, row, *decisions)


def answer(reply):
    return DashboardDecision(action="answer", reply=reply)


OFFER = DashboardDecision(
    action="offer_analysis", reply="Yasamal sold less than Khatai. Why needs a new analysis. Start it?",
    title="Yasamal in December", brief="[test] Why were Yasamal net sales lower than Khatai's in December 2026?")
YES = DashboardDecision(action="start_analysis", reply="Started. Approve its plan on its page.")


def test_an_answer_from_the_dashboard_with_a_number_check(chat, repository):
    c = chat(answer("Khatai sold 330 AZN. The 470 of Friday is not on the page."), answer("180 AZN."))
    question, reply = c.ask("Which branch did best?")
    assert (question.role, question.kind, reply.kind) == ("user", "question", "answer")
    check = reply.details["number_check"]
    assert check["found_elsewhere"] == ["330"] and check["unmatched"] == ["470"]
    prompt = c.llm.calls[0]["user"]
    assert BASIS.text in prompt and "None: start_analysis is not possible" in prompt
    assert reply.total_tokens == 120 and c.started == []
    c.ask("And Yasamal?")
    assert "user: Which branch did best?\nassistant: Khatai sold" in c.llm.calls[1]["user"]
    assert len(repository.list_messages(c.chat.id)) == 4


def test_the_chat_is_not_an_analysis(chat, repository):
    chat_id = chat().chat.id
    assert repository.get_analysis(chat_id) is None
    assert chat_id not in [a.id for a in repository.list_analyses(limit=100)]
    for change in (lambda: repository.rename_analysis(chat_id, "x"), lambda: repository.hide_analysis(chat_id)):
        with pytest.raises(RunNotFoundError):
            change()


def test_an_error_can_be_tried_again_and_a_question_edited(chat):
    c = chat(LlmError("Too many requests."), answer("330 AZN."), answer("180 AZN."))
    question, error = c.ask("Khatai?")
    assert error.kind == "error" and "Too many requests" in error.content
    assert c.service.retry_message(c.chat.id, error.id).content == "330 AZN."
    with pytest.raises(RetryNotPossibleError):
        c.service.retry_message(c.chat.id, error.id)
    edited, _ = c.ask("Yasamal?", edit_of=question.id)
    assert edited.details == {"edit_of": question.id} and "Khatai?" not in c.llm.calls[2]["user"]
    with pytest.raises(EditNotPossibleError):
        c.ask("Again?", edit_of=question.id)


def test_an_offer_starts_nothing_until_the_button(chat, repository):
    c = chat(OFFER)
    _, offer = c.ask("Why is Yasamal lower?")
    assert offer.kind == "offer" and offer.details == {"title": OFFER.title, "brief": OFFER.brief}
    assert c.started == []

    question, started = c.service.accept_offer(c.chat.id, offer.id)
    assert question.details == {"button": True} and started.kind == "new_analysis"
    assert len(c.llm.calls) == 1  # the button calls no LLM
    analysis = next(a for a in repository.list_analyses(limit=100) if str(a.id) == started.details["analysis_id"])
    assert (analysis.title, analysis.brief, analysis.dataset, analysis.kind) == (
        OFFER.title, OFFER.brief, "restaurant", "analysis")
    assert (analysis.dashboard, analysis.dashboard_day) == (c.chat.dashboard, c.chat.dashboard_day)
    [run] = repository.list_analysis_runs(analysis.id)
    assert c.started == [run.id] and (run.question, run.trigger) == (OFFER.brief, "initial")
    with pytest.raises(OfferNotOpenError):
        c.service.accept_offer(c.chat.id, offer.id)


def test_a_yes_in_words_starts_what_was_offered(chat):
    c = chat(OFFER, YES.model_copy(update={"brief": "Something else"}))
    c.ask("Why is Yasamal lower?")
    _, started = c.ask("hə, başla")
    assert started.kind == "new_analysis" and started.details["brief"] == OFFER.brief
    assert "Open offer (start_analysis is possible)" in c.llm.calls[1]["user"]
    assert len(c.started) == 1


def test_no_analysis_starts_without_an_offer(chat):
    c = chat(YES, OFFER, answer("Fine."), YES)
    _, reply = c.ask("Start an analysis of Yasamal")
    assert reply.kind == "offer" and "Started" not in reply.content
    assert reply.details["brief"] == "Start an analysis of Yasamal (asked about the dashboard Branch sales)"
    c.ask("Why is Yasamal lower?")
    c.ask("How is Khatai?")  # the offer is not the last answer any more
    _, late = c.ask("yes")
    assert late.kind == "offer" and c.started == []


def test_an_unknown_chat(chat):
    with pytest.raises(RunNotFoundError):
        chat().service.reply(uuid.uuid4(), "Hello?")
