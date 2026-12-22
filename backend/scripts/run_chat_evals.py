"""M1: run the chat evaluation (evals/chat_cases.json) with the real LLM.

Usage (from the backend/ folder, with GEMINI_API_KEY set):
    python scripts/run_chat_evals.py                         # every case
    python scripts/run_chat_evals.py --ids combine-az,highlight-month-az
    python scripts/run_chat_evals.py --limit 10 --delay 5   # the first 10, 5 s apart
    python scripts/run_chat_evals.py --model gemini-flash-latest
    python scripts/run_chat_evals.py --skip-done evals/results/chat-latest.json   # continue, e.g. after a 503

Every case is one call to the Analyst Chat Agent about a fixed analysis
(evals/chat_fixture.py); nothing is written to the database. Writes
evals/results/chat-<time>.json and .md, plus chat-latest.json and .md, and prints
the table. See evals/chat_harness.py for how decisions are scored.
"""

import argparse
import datetime as dt
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import ConfigError, get_settings  # noqa: E402
from app.llm import LlmCall, TokenBudget, create_llm_client  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from evals.chat_harness import (  # noqa: E402
    ChatCaseResult,
    load_chat_cases,
    run_chat_case,
    to_json,
    to_markdown,
)

RESULTS_DIR = Path(__file__).resolve().parent.parent / "evals" / "results"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ids", help="comma-separated case ids to run")
    parser.add_argument("--limit", type=int, help="run at most this many cases")
    parser.add_argument("--model", help="LLM model (default: LLM_MODEL)")
    parser.add_argument("--skip-done", type=Path, help="a results .json: keep its passed cases, run the rest")
    parser.add_argument("--delay", type=float, default=0, help="seconds to wait between cases (rate limits)")
    parser.add_argument("--min-pass-rate", type=float, help="exit with code 1 below this rate (0-1)")
    parser.add_argument("--verbose", action="store_true", help="show the LLM log lines")
    args = parser.parse_args()

    try:
        settings = get_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    configure_logging("INFO" if args.verbose else "WARNING")
    model = args.model or settings.llm_model

    cases = load_chat_cases()
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",") if i.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"Unknown case ids: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c.id in wanted]
    previous: list[ChatCaseResult] = []
    if args.skip_done:
        stored = json.loads(args.skip_done.read_text(encoding="utf-8"))
        previous = [ChatCaseResult(**r) for r in stored["results"] if r["passed"] or r["action"]]
        done = {r.id for r in previous}  # a crashed case (no decision, e.g. 503) runs again
        cases = [c for c in cases if c.id not in done]
    if args.limit:
        cases = cases[: args.limit]

    print(f"Running {len(cases)} chat case(s) with {model}" + (f" ({len(previous)} kept)" if previous else ""))
    results: list[ChatCaseResult] = list(previous)
    for number, case in enumerate(cases, start=1):
        if number > 1 and args.delay:
            time.sleep(args.delay)
        budget = TokenBudget(max_tokens_per_run=settings.llm_max_tokens_per_run,
                             daily_token_limit=settings.llm_daily_token_limit)
        answered_by: list[str] = []  # the model that answered (a fallback when the first one is busy)

        def observe(event, answered_by=answered_by):
            if isinstance(event, LlmCall) and event.valid:
                answered_by.append(event.model)

        try:
            result = run_chat_case(case, create_llm_client(settings, model, budget, observer=observe))
        except Exception as exc:  # one broken case must not stop the others
            logging.getLogger("evals").exception("Chat case %s crashed", case.id)
            result = ChatCaseResult(id=case.id, message=case.message, expected_action=case.expect["action"],
                                    action=None, passed=False, checks={},
                                    problems=[f"crashed: {type(exc).__name__}: {exc}"], error=str(exc))
        result.total_tokens = budget.run_usage.total_tokens
        result.model = answered_by[-1] if answered_by else None
        results.append(result)
        mark = "PASS" if result.passed else "FAIL"
        print(f"[{number}/{len(cases)}] {mark} {case.id}" + (f": {'; '.join(result.problems)}" if result.problems else ""),
              flush=True)

    order = {c.id: i for i, c in enumerate(load_chat_cases())}
    results.sort(key=lambda r: order.get(r.id, len(order)))
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")
    for name in (f"chat-{stamp}", "chat-latest"):
        (RESULTS_DIR / f"{name}.json").write_text(to_json(results, model), encoding="utf-8")
        (RESULTS_DIR / f"{name}.md").write_text(to_markdown(results, model), encoding="utf-8")
    print("\n" + to_markdown(results, model))
    print(f"Saved to {RESULTS_DIR / f'chat-{stamp}.json'}")

    passed = sum(r.passed for r in results)
    if args.min_pass_rate is not None and results and passed / len(results) < args.min_pass_rate:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
