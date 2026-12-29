"""Ask the AI model of the settings one question, as the agents do, and say what works.

Usage (from the backend/ folder; ./analytics.sh check-model in an installation):
    python scripts/check_model.py

For a server with the OpenAI format it tries every LLM_ANSWER_FORMAT and names the best one that
works. The question is made up: no data of a database is sent. Exit code 0 when the model can be
used with the settings as they are.
"""

import logging
import sys
import time
from pathlib import Path
from typing import get_args

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ConfigError, Settings, load_settings
from app.llm import LlmClient, LlmError, TokenBudget, create_chat_model
from app.models.agent_outputs import AnalysisPlan

SYSTEM = ("You plan the analysis of a business question. The agent sql_analysis reads the data, the agent insight "
          "explains it.\nApproved views:\nloans(as_of date, branch text, principal numeric, days_past_due integer): "
          "every loan at every month end.")
USER = "How did the share of loans more than 30 days past due change in the last six months, by branch?"


def ask(settings: Settings, model: str) -> tuple[bool, str]:
    """Whether the model gave a plan that the platform can use, and a line about it."""
    budget = TokenBudget(max_tokens_per_run=100_000, daily_token_limit=100_000)
    started = time.perf_counter()
    try:
        client = LlmClient(create_chat_model(settings, model, max_retries=1), budget, model_name=model)
        plan = client.structured("check", AnalysisPlan, system=SYSTEM, user=USER)
    except LlmError as exc:
        return False, f"{exc}{_reason(exc)}"
    usage = budget.run_usage
    return True, (f"a plan with {len(plan.steps)} steps in {time.perf_counter() - started:.0f} s "
                  f"({usage.input_tokens:,} tokens read, {usage.output_tokens:,} written)")


def _reason(exc: LlmError) -> str:
    """What the server said. The application only writes it to its log; here the reader runs the server."""
    return f"\n       {str(exc.__cause__)[:600]}" if exc.__cause__ else ""


def main() -> int:
    logging.disable(logging.CRITICAL)  # what went wrong is printed below
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"[FAIL] {exc}")
        return 1
    if not settings.has_model:
        print("[FAIL] no model is set up: GEMINI_API_KEY, or LLM_PROVIDER=openai_format with LLM_BASE_URL and LLM_MODEL")
        return 1
    where = settings.llm_base_url if settings.llm_provider == "openai_format" else "Google Gemini"
    usable = True
    for model in settings.available_models:
        print(f"\n-- {model} at {where}")
        ok, text = ask(settings, model)
        print(f"[{' OK ' if ok else 'FAIL'}] {text}")
        usable = usable and ok
        if settings.llm_provider != "openai_format":
            continue
        works = [settings.llm_answer_format] if ok else []
        for other in get_args(Settings.model_fields["llm_answer_format"].annotation):
            if other != settings.llm_answer_format:
                ok, text = ask(settings.model_copy(update={"llm_answer_format": other}), model)
                print(f"       LLM_ANSWER_FORMAT={other}: {'works, ' if ok else 'does not work: '}{text}")
                works += [other] if ok else []
        best = next((name for name in get_args(Settings.model_fields["llm_answer_format"].annotation) if name in works), None)
        if best not in (None, settings.llm_answer_format):
            print(f"[NOTE] set LLM_ANSWER_FORMAT={best}")
    print("\nThe model can be used." if usable else "\nThe model cannot be used with these settings.")
    return 0 if usable else 1


if __name__ == "__main__":
    sys.exit(main())
