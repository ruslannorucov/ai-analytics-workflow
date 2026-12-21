"""AnalystChat: one chat message in, the recorded question and answer out.

    user message -> recorded (question)
                 -> context: the brief and every finished calculation of the analysis
                 -> agent.decide (one LLM call, counted in the daily token budget)
                 -> answer / clarify:   recorded with the number check of its numbers
                    calculate:          a new run of the analysis (trigger "chat") is
                                        recorded and started; its SQL waits for approval;
                                        when it ends its result is posted here (results.py)
                    suggest_new_analysis: recorded with the suggested brief

While a run of the analysis is still working the chat waits (AnalysisBusyError):
the agent answers from finished results only, and one calculation at a time keeps
the analysis easy to follow.
"""

import logging
from collections.abc import Callable
from uuid import UUID

from app.agents.number_check import check_text
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import AnalysisMessage, RunNotFoundError, RunRepository
from app.llm import LlmError, StructuredLlm, TokenBudget, TokenUsage, create_llm_client
from app.models.enums import FINAL_RUN_STATUSES
from app.public_errors import internal_error

from .agent import NODE, ChatDecision, decide
from .context import context_text, evidence, load_calculations

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 6  # earlier messages the agent sees; the results themselves are always in the context

LlmFactory = Callable[[str, TokenBudget], StructuredLlm]


class AnalysisBusyError(Exception):
    """A run of the analysis has not finished yet."""


class AnalystChat:
    def __init__(
        self, settings: Settings, repository: RunRepository, datasets: DatasetCatalog,
        start_run: Callable[[UUID], None], llm_factory: LlmFactory | None = None,
    ):
        self.settings = settings
        self.repository = repository
        self.datasets = datasets
        self.start_run = start_run
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    def reply(self, analysis_id: UUID, text: str) -> list[AnalysisMessage]:
        """Record the user's message and the agent's answer (in that order) and return both.

        Raises RunNotFoundError (no such analysis) and AnalysisBusyError.
        """
        analysis = self.repository.get_analysis(analysis_id)
        if analysis is None:
            raise RunNotFoundError(f"Analysis {analysis_id} not found.")
        runs = self.repository.list_analysis_runs(analysis_id)
        if any(run.status not in FINAL_RUN_STATUSES for run in runs):
            raise AnalysisBusyError("The analysis is still working. Ask again when it has finished.")

        history = self.repository.list_messages(analysis_id, limit=HISTORY_MESSAGES)
        question = self.repository.add_message(analysis_id, "user", "question", text)
        model = runs[-1].model if runs else self.settings.llm_model
        calculations = load_calculations(self.repository, runs)
        context = context_text(analysis, calculations, self._dataset_name(analysis.dataset),
                               self._data_notes(analysis.dataset))

        budget = TokenBudget(
            max_tokens_per_run=self.settings.llm_max_tokens_per_run,
            daily_token_limit=self.settings.llm_daily_token_limit,
            used_today=self.repository.tokens_used_today(),
        )
        llm = None
        try:
            llm = self._llm_factory(model, budget)
            decision = decide(llm, context, [(m.role, m.content) for m in history], text)
        except LlmError as exc:  # written for users, e.g. "Daily token limit ... is reached."
            logger.warning("Chat of analysis %s got no answer: %s", analysis_id, exc)
            return [question, self._record(analysis_id, "error", f"I could not answer: {exc}", llm, model)]
        except Exception as exc:
            message = internal_error(logger, "The analyst could not answer because of an internal error", exc,
                                     log_message=f"Chat of analysis {analysis_id} failed")
            return [question, self._record(analysis_id, "error", message, llm, model)]

        logger.info("Chat of analysis %s: %s", analysis_id, decision.action)
        if decision.action == "calculate":
            return [question, self._start_calculation(analysis_id, decision, llm, model)]
        if decision.action == "suggest_new_analysis":
            details = {"brief": decision.new_analysis_brief}
            return [question, self._record(analysis_id, "new_analysis", decision.reply, llm, model, details=details)]

        metrics, queries = evidence(calculations)
        known = {m.name for m in metrics} | {q.purpose for q in queries}
        cited = [name for name in decision.cited if name in known]
        check = check_text(decision.reply, metrics, queries, cited, ignore_text=f"{text}\n{analysis.brief}")
        details = {"cited": cited, "number_check": check.model_dump(exclude={"finding"})}
        kind = "answer" if decision.action == "answer" else "clarification"
        return [question, self._record(analysis_id, kind, decision.reply, llm, model, details=details)]

    def _start_calculation(self, analysis_id: UUID, decision: ChatDecision, llm, model: str) -> AnalysisMessage:
        """A new run of the same analysis; it plans without asking and waits for the SQL approval."""
        task = decision.task.strip()
        run = self.repository.create_run(task, model, analysis_id=analysis_id, trigger="chat")
        title = (decision.title or "").strip() or None
        message = self._record(analysis_id, "calculation", decision.reply, llm, model, run_id=run.id,
                               details={"task": task, "title": title})
        self.start_run(run.id)
        return message

    def _record(self, analysis_id: UUID, kind: str, content: str, llm, model: str, *,
                run_id: UUID | None = None, details: dict | None = None) -> AnalysisMessage:
        usage = llm.usage_for(NODE) if llm is not None else TokenUsage()
        return self.repository.add_message(
            analysis_id, "assistant", kind, content, run_id=run_id, details=details,
            model=getattr(llm, "model_name", model), tokens=(usage.input_tokens, usage.output_tokens),
        )

    def _data_notes(self, dataset_id: str) -> list[str]:
        """An uploaded file's notes (which columns hold masked personal data); none for databases."""
        try:
            dataset = self.datasets.get(dataset_id)
        except UnknownDatasetError:
            return []
        return list(dataset.instructions) if dataset.kind == "file" else []

    def _dataset_name(self, dataset_id: str) -> str:
        try:
            return self.datasets.get(dataset_id).name
        except UnknownDatasetError:
            return dataset_id
