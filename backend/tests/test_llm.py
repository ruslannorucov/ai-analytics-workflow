"""LLM layer: budget guard, structured calls, prices and the provider factory (no network)."""

from decimal import Decimal

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel, ValidationError

from app.config import load_settings
from app.llm import (
    BudgetExceededError,
    LlmCall,
    LlmCallError,
    LlmClient,
    LlmFallback,
    LlmOutputError,
    TokenBudget,
    TokenUsage,
    create_chat_model,
)
from app.llm.errors import LlmConfigError
from app.llm.pricing import DEFAULT_PRICES, ModelPrice, price_table


class Answer(BaseModel):
    value: int


class StubChatModel:
    """Plays the provider: returns queued answers in LangChain's include_raw format."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def with_structured_output(self, schema, method, include_raw):
        assert method == "json_schema" and include_raw
        return self

    def invoke(self, messages):
        self.prompts.append(messages)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        parsed, error = answer
        raw = AIMessage("{}", usage_metadata={"input_tokens": 40, "output_tokens": 10, "total_tokens": 50})
        return {"raw": raw, "parsed": parsed, "parsing_error": error}


def _budget(per_run=1000, daily=10_000, used_today=0):
    return TokenBudget(max_tokens_per_run=per_run, daily_token_limit=daily, used_today=used_today)


def test_usage_from_metadata_counts_thinking_tokens_as_output():
    usage = TokenUsage.from_metadata(
        {"input_tokens": 30, "output_tokens": 708, "output_token_details": {"reasoning": 601}}
    )
    assert usage.total_tokens == 738


def test_budget_stops_at_run_and_daily_limit():
    budget = _budget(per_run=100, daily=10_000)
    budget.record("orchestrator", TokenUsage(60, 20))
    budget.check()
    assert budget.remaining == 20
    budget.record("insight", TokenUsage(15, 5))
    with pytest.raises(BudgetExceededError, match="this run"):
        budget.check()

    daily = _budget(per_run=1000, daily=500, used_today=480)
    daily.record("orchestrator", TokenUsage(15, 5))
    with pytest.raises(BudgetExceededError, match="Daily"):
        daily.check()


def test_structured_call_records_usage_and_reports_it():
    calls = []
    client = LlmClient(StubChatModel([(Answer(value=7), None)]), _budget(), model_name="stub", observer=calls.append)
    assert client.structured("orchestrator", Answer, system="s", user="u") == Answer(value=7)
    assert client.usage_for("orchestrator") == TokenUsage(40, 10)
    assert calls[0].valid and calls[0].schema == "Answer" and calls[0].usage.total_tokens == 50


def test_invalid_answer_is_retried_once_with_the_error():
    error = ValidationError.from_exception_data("Answer", [])
    model = StubChatModel([(None, error), (Answer(value=1), None)])
    client = LlmClient(model, _budget(), model_name="stub")
    assert client.structured("insight", Answer, system="s", user="u").value == 1
    assert "did not match" in model.prompts[1][-1].content
    assert client.usage_for("insight").total_tokens == 100  # both calls are paid for

    client = LlmClient(StubChatModel([(None, error), (None, error)]), _budget(), model_name="stub")
    with pytest.raises(LlmOutputError):
        client.structured("insight", Answer, system="s", user="u")


def test_no_call_when_budget_is_used_up():
    model = StubChatModel([])
    budget = _budget(per_run=50)
    budget.record("orchestrator", TokenUsage(40, 10))
    with pytest.raises(BudgetExceededError):
        LlmClient(model, budget, model_name="stub").structured("insight", Answer, system="s", user="u")
    assert model.prompts == []


def test_provider_errors_become_llm_call_errors():
    client = LlmClient(StubChatModel([TimeoutError("deadline exceeded\nmore")]), _budget(), model_name="stub")
    with pytest.raises(LlmCallError, match=r"^The stub call failed \(ref [0-9a-f]{8}\)\.$") as raised:
        client.structured("insight", Answer, system="s", user="u")
    assert "deadline" not in str(raised.value)  # the provider's text stays in the server log


def test_quota_and_overload_errors_get_short_messages():
    quota = RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your quota ...'}}")
    client = LlmClient(StubChatModel([quota, RuntimeError("503 UNAVAILABLE. {...}")]), _budget(), model_name="stub")
    with pytest.raises(LlmCallError, match=r"^stub: the provider's quota or rate limit is reached \(429\)"):
        client.structured("insight", Answer, system="s", user="u")
    with pytest.raises(LlmCallError, match=r"overloaded \(503\)"):
        client.structured("insight", Answer, system="s", user="u")


def test_factory_checks_provider_and_key():
    base = {"analytics_database_url": "postgresql://a:b@h/db", "app_database_url": "postgresql://a:b@h/db"}
    with pytest.raises(LlmConfigError, match="not supported"):
        create_chat_model(load_settings(**base, llm_provider="nope"))
    with pytest.raises(LlmConfigError, match="GEMINI_API_KEY"):
        create_chat_model(load_settings(**base, gemini_api_key=None))
    model = create_chat_model(load_settings(**base, gemini_api_key="test-key", llm_thinking_budget=0), "gemini-x")
    assert model.model.endswith("gemini-x") and model.thinking_budget == 0


def test_cost_uses_separate_input_and_output_prices():
    price = ModelPrice.of("0.25", "1.50")
    # 10,000 input tokens at $0.25/M + 2,000 output (thinking included) at $1.50/M
    assert price.cost(TokenUsage(input_tokens=10_000, output_tokens=2_000)) == Decimal("0.005500")
    assert price.cost(TokenUsage()) == 0


def test_price_overrides_from_settings(monkeypatch):
    monkeypatch.setenv("LLM_PRICES", '{"gemini-flash-latest": [2, 12], "my-model": [0.1, 0.4]}')
    settings = load_settings(analytics_database_url="postgresql://a:b@h/d", app_database_url="postgresql://a:b@h/d")
    assert settings.model_price("gemini-flash-latest") == ModelPrice.of(2, 12)
    assert settings.model_price("my-model") == ModelPrice.of("0.1", "0.4")
    assert settings.model_price("gemini-flash-lite-latest") == DEFAULT_PRICES["gemini-flash-lite-latest"]
    assert settings.model_price("unknown-model") is None
    with pytest.raises(ValueError):
        price_table({"bad": (-1, 1)})


# -- model fallback -------------------------------------------------------------------

BUSY = RuntimeError("503 UNAVAILABLE. {'error': {'message': 'The model is overloaded. Please try again later.'}}")


def test_busy_model_falls_back_and_stays_on_the_fallback():
    primary, fallback = StubChatModel([BUSY]), StubChatModel([(Answer(value=1), None), (Answer(value=2), None)])
    seen = []
    client = LlmClient(primary, _budget(), model_name="lite", observer=seen.append, fallbacks=[("flash", fallback)])

    assert client.structured("sql_analysis", Answer, system="s", user="u").value == 1
    assert client.model_name == "flash"
    assert isinstance(seen[0], LlmFallback)
    assert (seen[0].node, seen[0].from_model, seen[0].to_model) == ("sql_analysis", "lite", "flash")
    assert seen[0].reason == "overloaded (503)"
    assert seen[1].model == "flash" and seen[1].valid  # the call is reported with the model that answered

    assert client.structured("insight", Answer, system="s", user="u").value == 2
    assert len(primary.prompts) == 1  # the busy model is not asked again in this run


def test_quota_error_falls_back_too():
    quota = RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429}}")
    client = LlmClient(StubChatModel([quota]), _budget(), model_name="lite",
                       fallbacks=[("flash", StubChatModel([(Answer(value=3), None)]))])
    assert client.structured("insight", Answer, system="s", user="u").value == 3


def test_other_errors_do_not_fall_back():
    fallback = StubChatModel([(Answer(value=1), None)])
    client = LlmClient(StubChatModel([TimeoutError("deadline exceeded")]), _budget(), model_name="lite",
                       fallbacks=[("flash", fallback)])
    with pytest.raises(LlmCallError, match="The lite call failed"):
        client.structured("insight", Answer, system="s", user="u")
    assert fallback.prompts == []


def test_when_every_model_is_busy_the_last_error_is_shown():
    client = LlmClient(StubChatModel([BUSY]), _budget(), model_name="lite",
                       fallbacks=[("flash", StubChatModel([BUSY]))])
    with pytest.raises(LlmCallError, match=r"^flash: the provider is overloaded \(503\)"):
        client.structured("insight", Answer, system="s", user="u")


def test_fallback_models_from_settings():
    base = {"analytics_database_url": "postgresql://a:b@h/db", "app_database_url": "postgresql://a:b@h/db",
            "llm_model": "lite", "llm_allowed_models": ["lite", "flash"]}
    settings = load_settings(**base)
    assert settings.fallback_models("lite") == ["flash"]  # default: the other allowed models
    assert settings.fallback_models("flash") == ["lite"]
    assert load_settings(**base, llm_fallback_models="pro,flash").fallback_models("flash") == ["pro"]
    assert load_settings(**base, llm_fallback_models="none").fallback_models("lite") == []
    assert load_settings(**{**base, "llm_allowed_models": []}).fallback_models("lite") == []


def test_runner_builds_the_fallback_chain_with_few_retries_before_a_switch():
    from app.workflow.runner import WorkflowRunner

    settings = load_settings(
        analytics_database_url="postgresql://a:b@h/db", app_database_url="postgresql://a:b@h/db",
        gemini_api_key="test-key", llm_model="gemini-flash-lite-latest",
        llm_allowed_models=["gemini-flash-lite-latest", "gemini-flash-latest"], llm_max_retries=4,
    )
    runner = WorkflowRunner.__new__(WorkflowRunner)  # only _default_llm is used: no database
    runner.settings = settings
    client = runner._default_llm("gemini-flash-lite-latest", _budget(), lambda call: None)
    assert [name for name, _ in client._models] == ["gemini-flash-lite-latest", "gemini-flash-latest"]
    assert [model.max_retries for _, model in client._models] == [1, 4]  # leave a busy model fast


def test_fallback_tokens_are_priced_at_the_fallback_model():
    from uuid import uuid4

    from app.workflow import WORKFLOW
    from app.workflow.recorder import RunRecorder

    class Events:
        def append_event(self, *args):
            pass

    prices = {"lite": ModelPrice.of("0.25", "1.50"), "flash": ModelPrice.of("1.50", "9.00")}
    recorder = RunRecorder(Events(), uuid4(), WORKFLOW, price=prices["lite"], model="lite", price_of=prices.get)
    recorder.llm_call(LlmCall("insight", "lite", "Answer", TokenUsage(1_000_000, 0), 10, True))
    recorder.llm_call(LlmFallback("insight", "lite", "flash", "overloaded (503)"))
    recorder.llm_call(LlmCall("insight", "flash", "Answer", TokenUsage(1_000_000, 1_000_000), 10, True))
    # flash costs 1.50 + 9.00 for its tokens; the run's price (lite) counts 0.25 + 1.50 of it already
    assert recorder._fallback_cost_difference() == Decimal("8.75")
