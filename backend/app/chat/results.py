"""When a calculation started from the chat ends, its result is posted in the chat.

The Insight Agent already wrote the answer (in the language of the question, with
its numbers checked), so this costs no LLM call: the headline and the answer go
into the chat, linked to the run, and the full report stays one click away.
"""

import logging

from app.history import Run, RunRepository
from app.models.agent_outputs import InsightOutput
from app.models.enums import RunStatus

logger = logging.getLogger(__name__)


def result_message(run: Run, status: RunStatus, insight: InsightOutput | None, error: str | None,
                   unanswerable: bool = False) -> tuple[str, str]:
    """(kind, content) of the chat message for a finished calculation.

    unanswerable: the plan said the data cannot answer it (e.g. it needs masked names).
    That is an answer, in the Orchestrator's words and the user's language, not an error.
    """
    report = insight.payload if insight else None
    if report is not None:
        content = f"{report.headline}\n\n{report.answer}"
        if status is RunStatus.NEEDS_REVIEW:
            content += "\n\nCheck this result before using it: some of its numbers or data need a closer look."
        return "answer", content
    if unanswerable and error:
        return "answer", error
    if status is RunStatus.REJECTED:
        return "answer", f"Calculation {run.seq} stopped because its SQL was rejected, so there is no new result."
    if status is RunStatus.CANCELLED:
        return "answer", f"Calculation {run.seq} was stopped, so there is no new result."
    return "error", f"Calculation {run.seq} ended without a result: {error or 'unknown error'}"


def post_calculation_result(
    repository: RunRepository, run: Run, status: RunStatus, insight: InsightOutput | None, error: str | None,
    *, unanswerable: bool = False, continue_from: str | None = None,
) -> None:
    """Add the result of a chat calculation to the chat of its analysis. Never raises."""
    if run.trigger != "chat" or run.analysis_id is None:
        return
    try:
        kind, content = result_message(run, status, insight, error, unanswerable)
        details = {"result_of": run.seq, "status": status.value}
        if unanswerable:
            details["unanswerable"] = True
        if continue_from:
            details["continue_from"] = continue_from
        repository.add_message(run.analysis_id, "assistant", kind, content, run_id=run.id, details=details)
    except Exception:  # the run itself is recorded; the chat simply misses this message
        logger.warning("Could not post the result of run %s in its chat", run.id, exc_info=True)
