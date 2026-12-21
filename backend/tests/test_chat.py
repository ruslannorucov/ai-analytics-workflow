"""Analyst Chat Agent: the chat of an analysis, with a fake LLM and the real run history."""

import uuid

import pytest

from app.chat import AnalysisBusyError, AnalystChat, ChatDecision
from app.chat.context import context_text, load_calculations
from app.history import RunNotFoundError
from app.llm import LlmError
from app.models.agent_outputs import InsightOutput, InsightReport, OrchestratorOutput, SqlAnalysisOutput
from app.models.enums import RunStatus, StepStatus
from fakes import FakeLlm
from test_reports import ANALYSIS, PLAN, REPORT

BRIEF = "[test] Why did late deliveries rise in 2018?"


def finished_analysis(repository, brief=BRIEF):
    """An analysis whose first run finished with a plan, SQL results and a report."""
    analysis, run = repository.create_analysis(brief, "test-model")
    outputs = [
        OrchestratorOutput(status="completed", summary="Plan.", next_action="continue", payload=PLAN),
        SqlAnalysisOutput(status="completed", summary="Ran.", next_action="continue", payload=ANALYSIS),
        InsightOutput(status="completed", summary="Done.", next_action="stop", payload=REPORT),
    ]
    for output in outputs:
        step = repository.start_step(run.id, output.agent.value)
        repository.finish_step(step.id, StepStatus.COMPLETED, output=output.model_dump(mode="json"))
    repository.finish_run(run.id, RunStatus.COMPLETED)
    return analysis, run


class Chat:
    """AnalystChat with a fake LLM; remembers the runs it started."""

    def __init__(self, settings, repository, datasets, *decisions):
        self.llm = FakeLlm({"ChatDecision": list(decisions)})
        self.started = []
        self.models = []
        self.service = AnalystChat(settings, repository, datasets, start_run=self.started.append,
                                   llm_factory=self._llm)

    def _llm(self, model, budget):
        self.models.append(model)
        return self.llm

    def reply(self, analysis_id, text):
        return self.service.reply(analysis_id, text)


@pytest.fixture
def chat(db_settings, repository, datasets):
    return lambda *decisions: Chat(db_settings, repository, datasets, *decisions)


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
    analysis, run = repository.create_analysis(BRIEF, "test-model")  # its first run is still pending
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
    analysis, run = repository.create_analysis(BRIEF, "test-model")
    repository.finish_run(run.id, RunStatus.FAILED, error="SQL was rejected.")
    calculations = load_calculations(repository, repository.list_analysis_runs(analysis.id))
    text = context_text(analysis, calculations, "Olist")
    assert "Dataset: Olist" in text and "Ended with: SQL was rejected." in text and "Metrics" not in text


def test_old_reports_have_no_chat_invitation():
    old = REPORT.model_dump(exclude={"chat_invitation"})
    assert InsightReport.model_validate(old).chat_invitation == ""
