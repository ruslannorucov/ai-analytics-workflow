"""Phase 4 demo: ask the agents a question from the terminal.

Usage (from the backend/ folder):
    python scripts/run_question.py "Why did Khatai branch sales drop in October 2026?"
    python scripts/run_question.py --dataset ecommerce "Analyze why customer delivery delays increased during the last three months."
    python scripts/run_question.py --auto-approve "..."   # approve the SQL without asking

What happens:
1. The Orchestrator Agent writes a plan.
2. The SQL & Data Analysis Agent writes SQL. The run pauses and shows it to you:
   y = approve, n = reject and stop, any other text = reject with that feedback
   (the agent writes new SQL using it).
3. The approved SQL runs, Pandas computes metrics, the Insight Agent answers.

Every step is stored in the run history (app.runs, app.run_steps, app.run_events).
Each run calls the LLM 3 times or more and uses real tokens.
"""

import argparse
import logging
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agents import ApprovalDecision  # noqa: E402
from app.config import ConfigError, get_settings  # noqa: E402
from app.datasets import DatasetCatalog  # noqa: E402
from app.history import RunRepository  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.models.enums import RunStatus  # noqa: E402
from app.workflow.runner import WorkflowRunner  # noqa: E402


def ask(request: dict, auto_approve: bool) -> ApprovalDecision:
    is_plan = request.get("kind") == "plan_approval"
    what = "Plan" if is_plan else "SQL"
    print(f"\n=== {what} approval (attempt {request['attempt']} of {request['max_attempts']}) ===")
    if is_plan:
        plan = request["plan"]
        print(f"Objective: {plan['objective']}")
        for step in plan["steps"]:
            print(f"  {step['step_id']}. [{step['agent']}] {step['task']}")
        for gap in request.get("cannot_do", []):
            print(f"Cannot do: {gap['request']}")
    else:
        print(f"Approach: {request['approach']}")
        print(f"Validation: {request['validation']}")
        for number, query in enumerate(request["queries"], start=1):
            print(f"\n-- Query {number}: {query['purpose']}  (views: {', '.join(query['tables'])})")
            print(textwrap.indent(query["sql"], "   "))
    if auto_approve:
        print("\n[auto-approve] approved")
        return ApprovalDecision(approved=True)
    answer = input(f"\nApprove? y = yes, n = reject, or type feedback for a new {what}: ").strip()
    if answer.lower() in ("y", "yes"):
        return ApprovalDecision(approved=True)
    if answer.lower() in ("", "n", "no"):
        return ApprovalDecision(approved=False)
    return ApprovalDecision(approved=False, feedback=answer)


def show(outcome) -> None:
    print(f"\n=== Run {outcome.run_id}: {outcome.status.value} ===")
    if outcome.error:
        print(f"Note: {outcome.error}")
    if outcome.result is None or outcome.result.payload is None:
        return
    report = outcome.result.payload
    print(f"\n{report.headline}\n\n{report.answer}")
    sections = [
        ("Verified findings", [f"{f.statement}  [evidence: {', '.join(f.evidence)}]"
                               for f in report.verified_findings]),
        ("Hypotheses", [f"{h.statement} ({h.confidence.value}) - verify: {h.how_to_verify}"
                        for h in report.hypotheses]),
        ("Recommendations", report.recommendations),
        ("Limitations", report.limitations),
    ]
    for title, items in sections:
        if items:
            print(f"\n{title}:")
            for item in items:
                print(textwrap.fill(item, width=100, initial_indent="  - ", subsequent_indent="    "))


def main() -> int:
    parser = argparse.ArgumentParser(description="Ask the analytics agents a question.")
    parser.add_argument("question")
    parser.add_argument("--model", help="LLM model (default: LLM_MODEL)")
    parser.add_argument("--dataset", help="dataset to analyse, e.g. restaurant or ecommerce (default: DEFAULT_DATASET)")
    parser.add_argument("--auto-approve", action="store_true", help="approve generated SQL without asking")
    args = parser.parse_args()

    try:
        settings = get_settings()
    except ConfigError as exc:
        print(f"[FAIL] {exc}")
        return 1
    configure_logging(settings.log_level)
    logging.getLogger("app.datasource").setLevel(logging.WARNING)

    datasets = DatasetCatalog.from_settings(settings)
    repository = RunRepository(settings.app_database_url.get_secret_value())
    try:
        runner = WorkflowRunner(settings, datasets, repository)
        outcome = runner.submit(args.question, model=args.model, dataset=args.dataset)
        while outcome.status is RunStatus.AWAITING_APPROVAL:
            outcome = runner.resume(outcome.run_id, ask(outcome.approval_request, args.auto_approve))
        show(outcome)
        run = repository.get_run(outcome.run_id)
        print(f"\nTokens: {run.total_tokens:,} ({run.prompt_tokens:,} in, {run.completion_tokens:,} out), "
              f"duration {run.duration_ms / 1000:.1f} s")
        return 0 if outcome.status in (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW) else 2
    finally:
        repository.close()
        datasets.close()


if __name__ == "__main__":
    sys.exit(main())
