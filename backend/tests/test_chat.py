"""Analyst Chat Agent: the chat of an analysis, with a fake LLM and the real run history."""

import uuid

import pytest

from app.chat import (
    AnalysisBusyError,
    AnalystChat,
    ChatDecision,
    EditNotPossibleError,
    NotEnoughResultsError,
    OfferNotOpenError,
    RetryNotPossibleError,
)
from app.chat.final_report import FinalReportText
from app.chat.base import current_messages
from app.chat.context import context_text, load_calculations
from app.history import RunNotFoundError
from app.llm import LlmError
from app.models.agent_outputs import (
    ChartColors,
    ChartSpec,
    InsightOutput,
    InsightReport,
    OrchestratorOutput,
    SqlAnalysisOutput,
)
from app.models.enums import RunStatus, StepStatus
from fakes import FakeLlm
from test_reports import ANALYSIS, PLAN, REPORT

BRIEF = "[test] Why did late deliveries rise in 2018?"


def finished_analysis(repository, brief=BRIEF):
    """An analysis whose first run finished with a plan, SQL results and a report."""
    analysis, run = repository.create_analysis(brief, "test-model", "ecommerce")
    _finish(repository, run)
    return analysis, run


def add_result(repository, analysis, task="Late delivery rate by state in 2018."):
    """Another finished calculation of the analysis (as if asked for in the chat)."""
    run = repository.create_run(task, "test-model", analysis_id=analysis.id, trigger="chat")
    _finish(repository, run)
    return run


def _finish(repository, run):
    outputs = [
        OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
        InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT),
    ]
    for output in outputs:
        step = repository.start_step(run.id, output.agent.value)
        repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
    repository.finish_run(run.id, RunStatus.COMPLETED)


class Chat:
    """AnalystChat with a fake LLM; remembers the runs it started."""

    def __init__(self, settings, repository, datasets, *decisions, reports=()):
        self.llm = FakeLlm({"ChatDecision": list(decisions), "FinalReportText": list(reports)})
        self.started = []
        self.models = []
        self.service = AnalystChat(settings, repository, datasets, start_run=self.started.append,
                                   llm_factory=self._llm)

    def _llm(self, model, budget):
        self.models.append(model)
        return self.llm

    def reply(self, analysis_id, text, shown=None):
        return self.service.reply(analysis_id, text, shown)


@pytest.fixture
def chat(db_settings, repository, datasets):
    return lambda *decisions, reports=(): Chat(db_settings, repository, datasets, *decisions, reports=reports)


def test_answer_from_the_stored_results_with_a_number_check(chat, repository):
    analysis, _ = finished_analysis(repository)
    decision = ChatDecision(action="answer", reply="The peak was 21.4% in March; 37% is a guess.",
                            cited=["q1_late_pct_max", "not a metric"])
    c = chat(decision)
    question, answer = c.reply(analysis.id, "What was the peak?")

    assert (question.role, question.kind, question.content) == ("user", "question", "What was the peak?")
    assert (answer.role, answer.kind, answer.content) == ("assistant", "answer", decision.reply)
    assert answer.seq == question.seq + 1 and answer.run_id is None
    assert answer.details["cited"] == ["q1_late_pct_max"]  # names that are not in the analysis are dropped
    check = answer.details["number_check"]
    assert check["checked"] == ["21.4"] and check["unmatched"] == ["37"]
    assert answer.total_tokens == 120 and answer.model == "test-model"  # the model of the analysis
    assert c.started == []

    # The agent read the whole analysis: brief, SQL, metrics and the report.
    prompt = c.llm.calls_for("ChatDecision")[0]["user"]
    for text in (BRIEF, "q1_late_pct_max = 21.4 %", "FROM analytics.order_delivery", REPORT.headline,
                 "# The user's message\nWhat was the peak?"):
        assert text in prompt
    assert [m.id for m in repository.list_messages(analysis.id)] == [question.id, answer.id]


def test_the_chat_so_far_goes_into_the_prompt(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(ChatDecision(action="answer", reply="Mostly in March."),
             ChatDecision(action="clarify", reply="Do you mean March 2018 or March 2017?"))
    c.reply(analysis.id, "When was it worst?")
    question, answer = c.reply(analysis.id, "And in March?")

    assert answer.kind == "clarification" and question.seq == 3
    prompt = c.llm.calls_for("ChatDecision")[1]["user"]
    assert "# The chat so far\nuser: When was it worst?\nassistant: Mostly in March." in prompt


def test_calculate_starts_a_chat_run_of_the_same_analysis(chat, repository):
    analysis, first = finished_analysis(repository)
    task = "Monthly late delivery rate in SP for 2018, compared with 2017."
    c = chat(ChatDecision(action="calculate", reply="I will calculate it; approve the SQL first.", task=task,
                          title=" SP late rate "))
    _, answer = c.reply(analysis.id, "and for SP?")

    runs = repository.list_analysis_runs(analysis.id)
    assert [r.id for r in runs][0] == first.id and len(runs) == 2
    run = runs[1]
    assert (run.seq, run.trigger, run.question, run.status) == (2, "chat", task, RunStatus.PENDING)
    assert (answer.kind, answer.run_id, answer.details) == ("calculation", run.id, {"task": task, "title": "SP late rate"})
    assert c.started == [run.id]

    # While that calculation works, the chat waits.
    with pytest.raises(AnalysisBusyError):
        c.reply(analysis.id, "Anything else?")
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")


def test_calculate_without_a_task_uses_the_users_words(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(ChatDecision(action="calculate", reply="Calculating."))
    _, answer = c.reply(analysis.id, "Late rate by state for 2018")
    assert answer.details == {"task": "Late rate by state for 2018", "title": None}
    repository.finish_run(answer.run_id, RunStatus.FAILED, error="stopped in test")


def test_suggest_new_analysis_for_an_unrelated_subject(chat, repository):
    analysis, _ = finished_analysis(repository)
    brief = "Which product categories bring the most revenue?"
    c = chat(ChatDecision(action="suggest_new_analysis", reply="That is a separate subject.", new_analysis_brief=brief))
    _, answer = c.reply(analysis.id, "What sells best?")
    assert (answer.kind, answer.details) == ("new_analysis", {"brief": brief})
    assert len(repository.list_analysis_runs(analysis.id)) == 1 and c.started == []


def test_llm_errors_become_an_answer_the_user_can_read(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(LlmError("Daily token limit of 10 tokens is reached."), RuntimeError("secret detail"))
    _, answer = c.reply(analysis.id, "What was the peak?")
    assert answer.kind == "error" and answer.content == "I could not answer: Daily token limit of 10 tokens is reached."

    _, answer = c.reply(analysis.id, "What was the peak?")
    assert answer.kind == "error" and "internal error" in answer.content and "secret" not in answer.content


def test_busy_and_missing_analyses(chat, repository):
    c = chat()
    with pytest.raises(RunNotFoundError):
        c.reply(uuid.uuid4(), "Hello?")
    analysis, run = repository.create_analysis(BRIEF, "test-model", "ecommerce")  # its first run is still pending
    with pytest.raises(AnalysisBusyError):
        c.reply(analysis.id, "Hello?")
    assert repository.list_messages(analysis.id) == []  # nothing was recorded
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")


def test_chat_tokens_count_toward_the_daily_budget(chat, repository):
    analysis, _ = finished_analysis(repository)
    before = repository.tokens_used_today()
    chat(ChatDecision(action="answer", reply="It peaked in March.")).reply(analysis.id, "When?")
    assert repository.tokens_used_today() == before + 120


def test_context_of_an_analysis_without_results(repository):
    analysis, run = repository.create_analysis(BRIEF, "test-model", "ecommerce")
    repository.finish_run(run.id, RunStatus.FAILED, error="SQL was rejected.")
    calculations = load_calculations(repository, repository.list_analysis_runs(analysis.id))
    text = context_text(analysis, calculations, "Olist")
    assert "Dataset: Olist" in text and "Ended with: SQL was rejected." in text and "Metrics" not in text


def test_old_reports_have_no_chat_invitation():
    old = REPORT.model_dump(exclude={"chat_invitation"})
    assert InsightReport.model_validate(old).chat_invitation == ""


LINE = ChartSpec(query="Monthly late delivery rate", type="line", x="month", y=["late_pct"], title="Late deliveries peaked in March")


def test_edit_charts_saves_a_new_version_of_the_open_report(chat, repository):
    analysis, run = finished_analysis(repository)
    bar = LINE.model_copy(update={"type": "bar", "title": "March had the most late deliveries"})
    c = chat(ChatDecision(action="edit_charts", reply="I made it a bar chart.", calculation=1, charts=[bar]))
    _, answer = c.reply(analysis.id, "make this a bar chart", shown=run.id)

    assert (answer.kind, answer.run_id, answer.content) == ("chart_edit", run.id, "I made it a bar chart.")
    assert answer.details == {"run_id": str(run.id), "seq": 1, "version": 1}
    edit = repository.latest_report_edit(run.id)
    assert (edit.version, edit.source) == (1, "chat") and edit.charts[0]["type"] == "bar"

    # The agent read the charts and the column types of each calculation, and which tab is open.
    prompt = c.llm.calls_for("ChatDecision")[0]["user"]
    for text in ("The user has calculation 1 open on screen.", "Columns: month (text), late_pct (number)",
                 "Charts of its report now:", "Figure 1: {"):
        assert text in prompt

    # The next message sees the edited version.
    c2 = chat(ChatDecision(action="answer", reply="It is a bar chart now."))
    c2.reply(analysis.id, "what does it show?")
    assert "Charts of its report now (edited, version 1):" in c2.llm.calls_for("ChatDecision")[0]["user"]
    assert c.started == [] and len(repository.list_analysis_runs(analysis.id)) == 1


def test_a_chart_edit_the_code_refuses_is_explained_and_saves_nothing(chat, repository):
    analysis, run = finished_analysis(repository)
    wrong = LINE.model_copy(update={"y": ["revenue"]})
    c = chat(ChatDecision(action="edit_charts", reply="Done.", calculation=1, charts=[wrong]),
             ChatDecision(action="edit_charts", reply="Done.", calculation=7, charts=[LINE]))
    _, answer = c.reply(analysis.id, "show revenue")
    assert answer.kind == "chart_edit" and answer.content.startswith("I could not change the charts: Chart 1:")
    assert "revenue" in answer.details["error"] and "version" not in answer.details
    assert repository.latest_report_edit(run.id) is None

    _, answer = c.reply(analysis.id, "change the chart of calculation 7")
    assert answer.details == {"error": "Calculation 7 has no report whose charts I could change."}


def test_offer_then_calculate_button(chat, repository):
    analysis, _ = finished_analysis(repository)
    task = "Monthly late delivery rate by state for 2018."
    c = chat(ChatDecision(action="offer_calculation", reply="This is not calculated yet. Shall I calculate it?",
                          task=task, title="Late rate by state"))
    _, offer = c.reply(analysis.id, "which state was worst?")
    assert (offer.kind, offer.details, offer.run_id) == ("offer", {"task": task, "title": "Late rate by state"}, None)
    assert c.started == [] and len(repository.list_analysis_runs(analysis.id)) == 1

    yes, answer = c.service.accept_offer(analysis.id, offer.id)
    run = repository.list_analysis_runs(analysis.id)[1]
    assert (yes.role, yes.kind) == ("user", "question")
    assert (answer.kind, answer.run_id) == ("calculation", run.id)
    assert answer.details == {"task": task, "title": "Late rate by state", "offer": offer.id}
    assert (run.question, run.trigger) == (task, "chat") and c.started == [run.id]
    assert answer.total_tokens is None or answer.total_tokens == 0  # no LLM call
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")

    with pytest.raises(OfferNotOpenError):  # taken already
        c.service.accept_offer(analysis.id, offer.id)
    with pytest.raises(OfferNotOpenError):  # not an offer
        c.service.accept_offer(analysis.id, yes.id)


def test_a_yes_in_the_chat_carries_out_the_offer(chat, repository):
    analysis, _ = finished_analysis(repository)
    task = "Monthly late delivery rate by state for 2018."
    c = chat(ChatDecision(action="offer_calculation", reply="Not calculated yet. Shall I?", task=task),
             ChatDecision(action="calculate", reply="Calculating.", task=task))
    _, offer = c.reply(analysis.id, "which state was worst?")
    _, answer = c.reply(analysis.id, "yes please")
    assert answer.details["offer"] == offer.id and answer.kind == "calculation"
    repository.finish_run(answer.run_id, RunStatus.FAILED, error="stopped in test")
    with pytest.raises(OfferNotOpenError):
        c.service.accept_offer(analysis.id, offer.id)


FINAL = FinalReportText(
    headline="Late deliveries peaked at 21.4% in March 2018, and 99% of it is unexplained.",
    summary="The late rate peaked in March.\n\nBy state, the picture is the same.",
    takeaways=[{"statement": "March was the worst month.", "calculations": [1, 2, 2, 9]}],
    recommendations=["Review carrier capacity before March."],
)


@pytest.mark.parametrize("words", ["combine everything into one report", "hamısını birləşdir", "yekun hesabat hazırla"])
def test_combine_in_the_chat_writes_the_final_report(chat, repository, words):
    analysis, first = finished_analysis(repository)
    second = add_result(repository, analysis)
    c = chat(ChatDecision(action="combine_results", reply="I am putting both results in a final report."),
             reports=[FINAL])
    _, answer = c.reply(analysis.id, words)

    assert (answer.kind, answer.content) == ("final_report", "I am putting both results in a final report.")
    assert answer.details == {"version": 1, "headline": FINAL.headline, "results": 2}
    assert answer.total_tokens == 240  # the chat's decision and the Report Agent's text
    final = repository.latest_final_report(analysis.id)
    assert (final.version, final.source, final.run_ids) == (1, "chat", [first.id, second.id])
    assert final.content["takeaways"][0]["calculations"] == [1, 2]  # unknown and repeated numbers dropped
    check = final.content["number_check"]
    assert check["headline"]["checked"] == ["21.4"] and check["headline"]["unmatched"] == ["99"]
    assert len(check["takeaways"]) == 1

    prompt = c.llm.calls_for("FinalReportText")[0]
    assert prompt["node"] == "report_agent" and "Calculation 2" in prompt["user"] and BRIEF in prompt["user"]


def test_combine_needs_two_results(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(ChatDecision(action="combine_results", reply="Combining."))
    _, answer = c.reply(analysis.id, "make the final report")
    assert answer.kind == "answer" and "one result so far" in answer.content
    assert repository.latest_final_report(analysis.id) is None and c.llm.calls_for("FinalReportText") == []
    with pytest.raises(NotEnoughResultsError):
        c.service.combine(analysis.id)
    assert len(repository.list_messages(analysis.id)) == 2  # the button recorded nothing


def test_the_combine_button_adds_a_version(chat, repository):
    analysis, _ = finished_analysis(repository)
    add_result(repository, analysis)
    c = chat(reports=[FINAL, LlmError("Daily token limit of 10 tokens is reached."), FINAL])
    question, answer = c.service.combine(analysis.id)
    assert (question.role, question.content) == ("user", "Combine the results into a final report.")
    assert answer.kind == "final_report" and answer.details["version"] == 1 and answer.total_tokens == 120
    assert c.llm.calls_for("ChatDecision") == []  # the button needs no chat decision

    _, failed = c.service.combine(analysis.id)
    assert failed.kind == "error" and "Daily token limit" in failed.content
    _, again = c.service.combine(analysis.id)
    assert again.details["version"] == 2 and repository.latest_final_report(analysis.id).source == "button"


def test_colours_asked_in_the_chat_are_checked_and_saved(chat, repository):
    analysis, run = finished_analysis(repository)
    gradient = LINE.model_copy(update={"type": "bar", "colors": ChartColors(mode="by_value", hues=["blue"])})
    on_a_line = LINE.model_copy(update={"colors": ChartColors(mode="by_value")})
    c = chat(ChatDecision(action="edit_charts", reply="Shaded from high to low.", calculation=1, charts=[gradient]),
             ChatDecision(action="edit_charts", reply="Done.", calculation=1, charts=[on_a_line]))
    _, answer = c.reply(analysis.id, "satışları çoxdan aza doğru rənglə")
    assert answer.details["version"] == 1
    assert repository.latest_report_edit(run.id).charts[0]["colors"]["mode"] == "by_value"
    _, refused = c.reply(analysis.id, "rəngi xəttdə dəyiş")
    assert "need a bar chart with one value column" in refused.content and "version" not in refused.details
    assert "colours" in c.llm.calls_for("ChatDecision")[0]["system"].lower()


# -- trying again -----------------------------------------------------------------------

def test_try_again_answers_the_same_question_without_recording_it_twice(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(ChatDecision(action="answer", reply="Hello."), LlmError("lite: too many requests in one minute (429)."),
             LlmError("still busy"), ChatDecision(action="answer", reply="It peaked in March."))
    c.reply(analysis.id, "Hi")
    question, error = c.reply(analysis.id, "What was the peak?")
    assert error.kind == "error"

    again = c.service.retry_message(analysis.id, error.id)  # fails again: this error can be tried again too
    assert again.kind == "error"
    with pytest.raises(RetryNotPossibleError):
        c.service.retry_message(analysis.id, error.id)
    answer = c.service.retry_message(analysis.id, again.id)
    assert (answer.kind, answer.content) == ("answer", "It peaked in March.")

    messages = repository.list_messages(analysis.id)
    assert [m.content for m in messages if m.role == "user"] == ["Hi", "What was the peak?"]
    assert [m.kind for m in messages[-4:]] == ["question", "error", "error", "answer"]  # the errors stay
    prompt = c.llm.calls_for("ChatDecision")[-1]["user"]
    assert prompt.endswith("# The user's message\nWhat was the peak?")
    assert "# The chat so far\nuser: Hi\nassistant: Hello.\n\n" in prompt  # as if it was asked now
    with pytest.raises(RetryNotPossibleError):  # an answer is not an error
        c.service.retry_message(analysis.id, answer.id)


def test_try_again_after_the_combine_button(chat, repository):
    analysis, _ = finished_analysis(repository)
    add_result(repository, analysis)
    c = chat(reports=[LlmError("busy"), FINAL])
    _, error = c.service.combine(analysis.id)
    answer = c.service.retry_message(analysis.id, error.id)
    assert answer.kind == "final_report" and c.llm.calls_for("ChatDecision") == []


@pytest.mark.parametrize("status", [RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.REJECTED])
def test_run_a_calculation_again(chat, repository, status):
    analysis, first = finished_analysis(repository)
    task = "Monthly late delivery rate in SP."
    c = chat(ChatDecision(action="calculate", reply="Calculating.", task=task, title="SP late rate"))
    _, calculation = c.reply(analysis.id, "and for SP?")
    with pytest.raises(AnalysisBusyError):
        c.service.retry_run(calculation.run_id)
    repository.finish_run(calculation.run_id, status, error="no result")

    run = c.service.retry_run(calculation.run_id)
    assert (run.seq, run.trigger, run.question, run.status) == (3, "chat", task, RunStatus.PENDING)
    assert c.started == [calculation.run_id, run.id]
    asked, message = repository.list_messages(analysis.id)[-2:]
    assert (asked.role, asked.content) == ("user", "Run calculation 2 again.")
    assert (message.kind, message.run_id) == ("calculation", run.id)
    assert message.details == {"task": task, "title": "SP late rate", "retry_of": str(calculation.run_id)}
    assert repository.get_run(calculation.run_id).status is status  # the old run stays as it was
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")
    assert c.service.retry_run(first.id).question == BRIEF  # a run with a result too; it keeps the result
    assert repository.get_run(first.id).status is RunStatus.COMPLETED


def test_run_the_main_analysis_again(chat, repository):
    analysis, run = repository.create_analysis(BRIEF, "test-model", "ecommerce")
    repository.finish_run(run.id, RunStatus.FAILED, error="lite: the daily free quota is used up (429).")
    c = chat()
    again = c.service.retry_run(run.id)
    assert (again.seq, again.trigger, again.question) == (2, "initial", BRIEF)  # so its plan waits for approval too
    assert repository.list_messages(analysis.id) == [] and c.started == [again.id]
    repository.finish_run(again.id, RunStatus.FAILED, error="stopped in test")
    with pytest.raises(RunNotFoundError):
        c.service.retry_run(uuid.uuid4())


# -- editing ----------------------------------------------------------------------------

def test_an_edited_question_replaces_the_newest_one(chat, repository):
    analysis, _ = finished_analysis(repository)
    c = chat(ChatDecision(action="answer", reply="Hello."),
             ChatDecision(action="offer_calculation", reply="Shall I?", task="Late rate by state in SP.", title="SP"),
             ChatDecision(action="answer", reply="In March."), ChatDecision(action="answer", reply="In May."))
    hi, _ = c.reply(analysis.id, "Hi")
    first, offer = c.reply(analysis.id, "When was the pick?")
    with pytest.raises(EditNotPossibleError):  # not the newest question
        c.service.reply(analysis.id, "Hello", edit_of=hi.id)

    second, answer = c.service.reply(analysis.id, "When was the peak?", edit_of=first.id)
    assert second.details == {"edit_of": first.id} and answer.content == "In March."
    prompt = c.llm.calls_for("ChatDecision")[-1]["user"]
    assert "pick" not in prompt and "Shall I?" not in prompt and "user: Hi\nassistant: Hello.\n\n" in prompt
    with pytest.raises(OfferNotOpenError):  # replaced with its question
        c.service.accept_offer(analysis.id, offer.id)

    third, _ = c.service.reply(analysis.id, "And the lowest?", edit_of=second.id)  # an edit can be edited
    with pytest.raises(EditNotPossibleError):
        c.service.reply(analysis.id, "Again", edit_of=first.id)
    messages = repository.list_messages(analysis.id)
    assert len(messages) == 8  # nothing is deleted
    assert [m.id for m in current_messages(messages)] == [m.id for m in messages[:2] + messages[6:]]
    assert messages[6].id == third.id


def test_a_question_written_by_a_button_cannot_be_edited(chat, repository):
    analysis, _ = finished_analysis(repository)
    add_result(repository, analysis)
    c = chat(reports=[FINAL])
    asked, _ = c.service.combine(analysis.id)
    with pytest.raises(EditNotPossibleError):
        c.service.reply(analysis.id, "Something else", edit_of=asked.id)


def test_a_changed_brief_starts_a_new_run(chat, repository):
    analysis, first = finished_analysis(repository)
    c = chat()
    run = c.service.change_brief(analysis.id, "[test] Why did late deliveries fall in 2017?")
    assert (run.seq, run.trigger, run.question) == (2, "initial", "[test] Why did late deliveries fall in 2017?")
    assert c.started == [run.id] and repository.get_run(first.id).question == BRIEF
    changed = repository.get_analysis(analysis.id)
    assert changed.brief == changed.title == run.question
    with pytest.raises(AnalysisBusyError):
        c.service.change_brief(analysis.id, BRIEF)
    repository.finish_run(run.id, RunStatus.FAILED, error="stopped in test")

    repository.rename_analysis(analysis.id, "[test] My name")
    c.service.change_brief(analysis.id, "[test] Something else")
    assert repository.get_analysis(analysis.id).title == "[test] My name"  # a name of the user's own stays
    with pytest.raises(RunNotFoundError):
        c.service.change_brief(uuid.uuid4(), BRIEF)
