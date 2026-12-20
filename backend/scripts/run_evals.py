"""M0: run the quality evaluation (evals/cases.json) with the real LLM.

Usage (from the backend/ folder, with GEMINI_API_KEY and the database URLs set):
    python scripts/run_evals.py                      # every case
    python scripts/run_evals.py --limit 5            # the first 5 cases
    python scripts/run_evals.py --ids orders-total,refuse-weather
    python scripts/run_evals.py --skip-done evals/results/latest.json   # continue a run on another day
    python scripts/run_evals.py --model gemini-flash-latest

Every case is a real run: about 3-4 LLM calls, SQL approved automatically. The
free Gemini tier allows only a limited number of requests per day, so --limit,
--ids and --skip-done let a full evaluation be spread over several days.
Runs are stored with questions starting with "[eval]" and then hidden from the
history list (they still count toward the daily token limit).

Writes evals/results/<time>.json and .md, plus latest.json and latest.md, and
prints the table. See evals/harness.py for how answers are scored.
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
from app.datasource import create_data_source  # noqa: E402
from app.history import RunRepository  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.workflow.runner import WorkflowRunner  # noqa: E402
from evals.harness import CaseResult, load_cases, run_case, to_json, to_markdown  # noqa: E402

RESULTS_DIR = Path(__file__).resolve().parent.parent / "evals" / "results"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ids", help="comma-separated case ids to run")
    parser.add_argument("--limit", type=int, help="run at most this many cases")
    parser.add_argument("--model", help="LLM model (default: LLM_MODEL)")
    parser.add_argument("--skip-done", type=Path, help="a results .json: skip the cases it already has, keep them")
    parser.add_argument("--delay", type=float, default=0, help="seconds to wait between cases (rate limits)")
    parser.add_argument("--keep-in-history", action="store_true", help="do not hide eval runs from the history")
    parser.add_argument("--min-pass-rate", type=float, help="exit with code 1 below this rate (0-1)")
    parser.add_argument("--verbose", action="store_true", help="show the agents' log lines")
    args = parser.parse_args()

    try:
        settings = get_settings()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    configure_logging("INFO" if args.verbose else "WARNING")
    model = args.model or settings.llm_model

    cases = load_cases()
    if args.ids:
        wanted = {i.strip() for i in args.ids.split(",") if i.strip()}
        unknown = wanted - {c.id for c in cases}
        if unknown:
            print(f"Unknown case ids: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c.id in wanted]
    previous: list[CaseResult] = []
    if args.skip_done:
        stored = json.loads(args.skip_done.read_text(encoding="utf-8"))
        previous = [CaseResult(**r) for r in stored["results"]]
        done = {r.id for r in previous}
        cases = [c for c in cases if c.id not in done]
    if args.limit:
        cases = cases[: args.limit]

    data_source = create_data_source(settings.data_source)
    repository = RunRepository(settings.app_database_url.get_secret_value())
    runner = WorkflowRunner(settings, data_source, repository)
    results = list(previous)
    print(f"Running {len(cases)} case(s) with {model}" + (f" ({len(previous)} kept)" if previous else ""))
    try:
        for number, case in enumerate(cases, start=1):
            if number > 1 and args.delay:
                time.sleep(args.delay)
            started = time.monotonic()
            try:
                result = run_case(case, runner, repository, data_source, model=model,
                                  hide=not args.keep_in_history)
            except Exception as exc:  # one broken case must not stop the others
                logging.getLogger("evals").exception("Case %s crashed", case.id)
                result = CaseResult(id=case.id, question=case.question, expect=case.expect, passed=False,
                                    status="error", checks={}, problems=[f"crashed: {type(exc).__name__}: {exc}"])
            results.append(result)
            mark = "PASS" if result.passed else "FAIL"
            print(f"[{number}/{len(cases)}] {mark} {case.id} ({time.monotonic() - started:.0f} s)"
                  + (f": {'; '.join(result.problems)}" if result.problems else ""))
    finally:
        repository.close()
        data_source.close()

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%d-%H%M%S")
    order = {c.id: i for i, c in enumerate(load_cases())}
    results.sort(key=lambda r: order.get(r.id, len(order)))
    for name in (stamp, "latest"):
        (RESULTS_DIR / f"{name}.json").write_text(to_json(results, model), encoding="utf-8")
        (RESULTS_DIR / f"{name}.md").write_text(to_markdown(results, model), encoding="utf-8")
    print("\n" + to_markdown(results, model))
    print(f"Saved to {RESULTS_DIR / (stamp + '.json')}")

    passed = sum(r.passed for r in results)
    if args.min_pass_rate is not None and results and passed / len(results) < args.min_pass_rate:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
