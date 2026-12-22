"""AnalystChat: one chat message in, the recorded question and answer out.

    user message -> recorded (question)
                 -> context: the brief and every finished calculation of the analysis
                 -> agent.decide (one LLM call, counted in the daily token budget)
                 -> answer / clarify:   recorded with the number check of its numbers
                    offer_calculation:  recorded as an offer; accept_offer() (the
                                        "Calculate" button) or a "yes" in the chat starts it
                    calculate:          a new run of the analysis (trigger "chat") is
                                        recorded and started; its SQL waits for approval;
                                        when it ends its result is posted here (results.py)
                    edit_charts:        the chart list is checked by code and saved as a
                                        new version of that report (source "chat")
                    combine_results:    the Report Agent writes the final report over all
                                        results (final_report.py); combine() is the button
                    suggest_new_analysis: recorded with the suggested brief

While a run of the analysis is still working the chat waits (AnalysisBusyError):
the agent answers from finished results only, and one calculation at a time keeps
the analysis easy to follow.

Trying again: retry_message() answers the question behind the newest error again
(it is not recorded twice), retry_run() repeats a run that ended
as a new run with the same task, from the start or from the step that did not finish.
The earlier error and run stay in the history.

Editing: reply(edit_of=...) asks the newest question again in other words. Nothing is
rewritten: the new question points at the old one (details.edit_of), and everything from
the old question up to the new one counts as replaced (current_messages): the agent does
not read it any more and the browser folds it. change_brief() does the same for the
brief: a new run plans from it, the earlier runs stay.
"""

import logging
from collections.abc import Callable
from typing import Protocol
from uuid import UUID

from app.agents.number_check import check_text
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import Analysis, AnalysisMessage, ReportEditConflictError, Run, RunNotFoundError, RunRepository
from app.llm import LlmError, StructuredLlm, TokenBudget, TokenUsage, create_llm_client
from app.models.enums import FINAL_RUN_STATUSES, RunStatus
from app.public_errors import internal_error
from app.reports.edits import ReportEditError, check_edit

from .agent import NODE, ChatDecision, decide
from .context import Calculation, context_text, evidence, load_calculations
from .final_report import MIN_RESULTS, results, write_final_report
from .final_report import NODE as REPORT_NODE

logger = logging.getLogger(__name__)

HISTORY_MESSAGES = 6  # earlier messages the agent sees; the results themselves are always in the context

LlmFactory = Callable[[str, TokenBudget], StructuredLlm]


class AnalysisBusyError(Exception):
    """A run of the analysis has not finished yet."""


class NotEnoughResultsError(Exception):
    """A final report needs at least two results with a report."""


class OfferNotOpenError(Exception):
    """The message is not an open calculation offer of this analysis (no offer, or already taken)."""


class RetryNotPossibleError(Exception):
    """There is nothing to try again: the message is not the newest error, or the run cannot continue."""


class EditNotPossibleError(Exception):
    """Only the newest question can be edited, and only one written by the user (not by a button)."""


BY_BUTTON = {"button": True}  # details of a question that a button wrote


def current_messages(messages: list[AnalysisMessage]) -> list[AnalysisMessage]:
    """The chat without what an edit replaced: the old question and all that followed it."""
    current: list[AnalysisMessage] = []
    for message in messages:
        edited = (message.details or {}).get("edit_of")
        if edited is not None:
            start = next((i for i, m in enumerate(current) if m.id == edited), len(current))
            current = current[:start]
        current.append(message)
    return current


class RunProgress(Protocol):
    """What the chat needs to continue a run at the step that did not finish (WorkflowRunner)."""

    def continue_node(self, run_id: UUID) -> str | None: ...

    def copy_progress(self, run_id: UUID, source_id: UUID) -> None: ...


class AnalystChat:
    def __init__(
        self, settings: Settings, repository: RunRepository, datasets: DatasetCatalog,
        start_run: Callable[[UUID], None], llm_factory: LlmFactory | None = None,
        progress: RunProgress | None = None,
    ):
        self.settings = settings
        self.repository = repository
        self.datasets = datasets
        self.start_run = start_run
        self.progress = progress
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    def reply(self, analysis_id: UUID, text: str, open_run: UUID | None = None,
              edit_of: int | None = None) -> list[AnalysisMessage]:
        """Record the user's message and the agent's answer (in that order) and return both.

        open_run: the run whose tab the user has open (what "this chart" means). edit_of: the
        newest question, which `text` replaces. Raises RunNotFoundError (no such analysis),
        AnalysisBusyError and EditNotPossibleError.
        """
        analysis, runs = self._ready(analysis_id)

        history = current_messages(self.repository.list_messages(analysis_id))
        if edit_of is not None:
            asked = _last_question(history)
            if asked is None or history[asked].id != edit_of or (history[asked].details or {}).get("button"):
                raise EditNotPossibleError("Only your newest question can be edited.")
            history = history[:asked]
        history = history[-HISTORY_MESSAGES:]
        question = self.repository.add_message(analysis_id, "user", "question", text,
                                               details={"edit_of": edit_of} if edit_of is not None else None)
        return [question, self._answer(analysis, runs, history, text, open_run)]

    def retry_message(self, analysis_id: UUID, message_id: int, open_run: UUID | None = None) -> AnalysisMessage:
        """Answer the question behind an error again, e.g. after a rate limit; returns the new answer.

        Only the newest message can be tried again. Raises RunNotFoundError,
        AnalysisBusyError and RetryNotPossibleError.
        """
        analysis, runs = self._ready(analysis_id)
        messages = current_messages(self.repository.list_messages(analysis_id))
        error = messages[-1] if messages else None
        if error is None or error.id != message_id or error.kind != "error" or error.run_id is not None:
            raise RetryNotPossibleError("Only the newest message can be tried again, when it is an error.")
        asked = _last_question(messages)
        if asked is None:
            raise RetryNotPossibleError("The question of this error was not found.")
        if (error.details or {}).get("retry") == "combine":  # the button, not a question in words
            return self._combine_by_button(analysis, runs)
        history = messages[max(0, asked - HISTORY_MESSAGES):asked]
        return self._answer(analysis, runs, history, messages[asked].content, open_run)

    def change_brief(self, analysis_id: UUID, brief: str) -> Run:
        """Plan again from a changed brief: a new run of the analysis. The earlier runs stay.

        Raises RunNotFoundError and AnalysisBusyError.
        """
        _, runs = self._ready(analysis_id)
        run = self.repository.change_brief(analysis_id, brief, runs[-1].model if runs else self.settings.llm_model)
        self.start_run(run.id)
        return run

    def retry_run(self, run_id: UUID, from_failed_step: bool = False) -> Run:
        """Run an ended run again: a new run with the same task. The old one keeps its result.

        from_failed_step: reuse the steps that finished and start at the one that did not.
        Otherwise it asks for the same approvals as the first one. A chat calculation is announced in
        the chat, where its result comes too. Raises RunNotFoundError, AnalysisBusyError
        and RetryNotPossibleError.
        """
        old = self.repository.get_run(run_id)
        if old is None:
            raise RunNotFoundError(f"Run {run_id} not found.")
        self._ready(old.analysis_id)
        if from_failed_step and (self.progress is None or self.progress.continue_node(run_id) is None):
            raise RetryNotPossibleError("This run cannot continue any more. Run it again from the start.")
        if old.trigger == "chat":
            asked = f"Continue calculation {old.seq}." if from_failed_step else f"Run calculation {old.seq} again."
            self.repository.add_message(old.analysis_id, "user", "question", asked, details=BY_BUTTON)
        run = self.repository.create_run(old.question, old.model, analysis_id=old.analysis_id, trigger=old.trigger)
        if old.trigger == "chat":
            title = next((m.details.get("title") for m in self.repository.list_messages(old.analysis_id)
                          if m.kind == "calculation" and m.run_id == old.id and m.details), None)
            reply = (f"Continuing {title or 'it'} where it ended. The finished steps are not run again."
                     if from_failed_step else
                     f"Calculating {title or 'it'} again. You approve the SQL before it runs; the result comes back here.")
            self._record(old.analysis_id, "calculation", reply, None, old.model, run_id=run.id,
                         details={"task": old.question, "title": title, "retry_of": str(old.id)})
        if from_failed_step:
            try:
                self.progress.copy_progress(run.id, old.id)
            except Exception as exc:  # the new run is recorded already: it must not stay "pending"
                message = internal_error(logger, "The run could not continue because of an internal error", exc,
                                         log_message=f"Run {run.id} could not continue run {old.id}")
                self.repository.finish_run(run.id, RunStatus.FAILED, error=message)
                raise RetryNotPossibleError(message) from exc
        self.start_run(run.id)
        return run

    def _answer(self, analysis: Analysis, runs: list[Run], history: list[AnalysisMessage], text: str,
                open_run: UUID | None) -> AnalysisMessage:
        """Decide what to do with the question `text`, do it, and record the answer."""
        analysis_id = analysis.id
        model = runs[-1].model if runs else self.settings.llm_model
        calculations = load_calculations(self.repository, runs)
        open_seq = next((run.seq for run in runs if run.id == open_run), None)
        context = context_text(analysis, calculations, self._dataset_name(analysis.dataset),
                               self._data_notes(analysis.dataset), open_seq)

        llm = None
        try:
            llm = self._llm_factory(model, self._budget())
            decision = decide(llm, context, [(m.role, m.content) for m in history], text)
        except LlmError as exc:  # written for users, e.g. "Daily token limit ... is reached."
            logger.warning("Chat of analysis %s got no answer: %s", analysis_id, exc)
            return self._record(analysis_id, "error", f"I could not answer: {exc}", llm, model)
        except Exception as exc:
            message = internal_error(logger, "The analyst could not answer because of an internal error", exc,
                                     log_message=f"Chat of analysis {analysis_id} failed")
            return self._record(analysis_id, "error", message, llm, model)

        logger.info("Chat of analysis %s: %s", analysis_id, decision.action)
        if decision.action == "calculate":
            offer = _open_offer(history)  # "yes" to the offer just made: carry it out
            return self._start_calculation(analysis_id, decision, llm, model, offer)
        if decision.action == "offer_calculation":
            details = {"task": decision.task.strip(), "title": (decision.title or "").strip() or None}
            return self._record(analysis_id, "offer", decision.reply, llm, model, details=details)
        if decision.action == "edit_charts":
            return self._edit_charts(analysis_id, decision, calculations, open_seq, llm, model)
        if decision.action == "combine_results":
            return self._combine(analysis, calculations, "chat", decision.reply, llm, model)
        if decision.action == "suggest_new_analysis":
            details = {"brief": decision.new_analysis_brief}
            return self._record(analysis_id, "new_analysis", decision.reply, llm, model, details=details)

        metrics, queries = evidence(calculations)
        known = {m.name for m in metrics} | {q.purpose for q in queries}
        cited = [name for name in decision.cited if name in known]
        check = check_text(decision.reply, metrics, queries, cited, ignore_text=f"{text}\n{analysis.brief}")
        details = {"cited": cited, "number_check": check.model_dump(exclude={"finding"})}
        kind = "answer" if decision.action == "answer" else "clarification"
        return self._record(analysis_id, kind, decision.reply, llm, model, details=details)

    def accept_offer(self, analysis_id: UUID, message_id: int) -> list[AnalysisMessage]:
        """The "Calculate" button of an offer: start the offered calculation, with no LLM call.

        Records the user's yes and the calculation answer. Raises RunNotFoundError,
        AnalysisBusyError and OfferNotOpenError.
        """
        _, runs = self._ready(analysis_id)
        messages = current_messages(self.repository.list_messages(analysis_id))
        offer = next((m for m in messages if m.id == message_id and m.kind == "offer"), None)
        if offer is None or any((m.details or {}).get("offer") == message_id for m in messages):
            raise OfferNotOpenError("This offer is not open any more.")
        task, title = offer.details["task"], offer.details.get("title")
        model = runs[-1].model if runs else self.settings.llm_model
        question = self.repository.add_message(analysis_id, "user", "question", "Yes, calculate it.", details=BY_BUTTON)
        run = self.repository.create_run(task, model, analysis_id=analysis_id, trigger="chat")
        reply = f"Calculating {title or 'it'} now. You approve the SQL before it runs; the result comes back here."
        answer = self._record(analysis_id, "calculation", reply, None, model, run_id=run.id,
                              details={"task": task, "title": title, "offer": message_id})
        self.start_run(run.id)
        return [question, answer]

    def combine(self, analysis_id: UUID) -> list[AnalysisMessage]:
        """The "Combine results" button: the Report Agent writes the final report (a new version).

        Records the request and the answer in the chat, like a chat message would.
        Raises RunNotFoundError, AnalysisBusyError and NotEnoughResultsError.
        """
        analysis, runs = self._ready(analysis_id)
        calculations = load_calculations(self.repository, runs)
        if len(results(calculations)) < MIN_RESULTS:
            raise NotEnoughResultsError("A final report combines at least two results. Ask for another calculation first.")
        question = self.repository.add_message(analysis_id, "user", "question", "Combine the results into a final report.",
                                               details=BY_BUTTON)
        return [question, self._combine_by_button(analysis, runs)]

    def _combine_by_button(self, analysis: Analysis, runs: list[Run]) -> AnalysisMessage:
        model = runs[-1].model if runs else self.settings.llm_model
        calculations = load_calculations(self.repository, runs)
        llm = None
        try:
            llm = self._llm_factory(model, self._budget())
        except LlmError as exc:
            return self._record(analysis.id, "error", f"I could not write the final report: {exc}", llm, model,
                                details={"retry": "combine"})
        return self._combine(analysis, calculations, "button", None, llm, model)

    def _combine(self, analysis, calculations: list[Calculation], source: str, reply: str | None, llm,
                 model: str) -> AnalysisMessage:
        """Write and save the final report; the answer announces it (or says why there is none)."""
        combined = results(calculations)
        if len(combined) < MIN_RESULTS:
            text = ("There is one result so far, and its report already is the final report. "
                    "Ask for another calculation first, then I can combine them.")
            return self._record(analysis.id, "answer", text, llm, model)
        retry = {"retry": "combine"} if source == "button" else None  # what "Try again" repeats
        try:
            content = write_final_report(llm, analysis, combined, self._dataset_name(analysis.dataset),
                                         self._data_notes(analysis.dataset))
        except LlmError as exc:
            logger.warning("Final report of analysis %s not written: %s", analysis.id, exc)
            return self._record(analysis.id, "error", f"I could not write the final report: {exc}", llm, model,
                                details=retry)
        except Exception as exc:
            message = internal_error(logger, "The final report could not be written because of an internal error",
                                     exc, log_message=f"Final report of analysis {analysis.id} failed")
            return self._record(analysis.id, "error", message, llm, model, details=retry)
        final = self.repository.add_final_report(
            analysis.id, [c.run.id for c in combined], content, source, getattr(llm, "model_name", model)
        )
        text = reply or f"I combined the {len(combined)} results into a final report."
        details = {"version": final.version, "headline": content["headline"], "results": len(combined)}
        return self._record(analysis.id, "final_report", text, llm, model, details=details)

    def _budget(self) -> TokenBudget:
        return TokenBudget(
            max_tokens_per_run=self.settings.llm_max_tokens_per_run,
            daily_token_limit=self.settings.llm_daily_token_limit,
            used_today=self.repository.tokens_used_today(),
        )

    def _ready(self, analysis_id: UUID):
        """The analysis and its runs, when no run is still working."""
        analysis = self.repository.get_analysis(analysis_id)
        if analysis is None:
            raise RunNotFoundError(f"Analysis {analysis_id} not found.")
        runs = self.repository.list_analysis_runs(analysis_id)
        if any(run.status not in FINAL_RUN_STATUSES for run in runs):
            raise AnalysisBusyError("The analysis is still working. Ask again when it has finished.")
        return analysis, runs

    def _start_calculation(self, analysis_id: UUID, decision: ChatDecision, llm, model: str,
                           offer: AnalysisMessage | None = None) -> AnalysisMessage:
        """A new run of the same analysis; it plans without asking and waits for the SQL approval."""
        task = decision.task.strip()
        run = self.repository.create_run(task, model, analysis_id=analysis_id, trigger="chat")
        title = (decision.title or "").strip() or None
        details = {"task": task, "title": title} | ({"offer": offer.id} if offer else {})
        message = self._record(analysis_id, "calculation", decision.reply, llm, model, run_id=run.id, details=details)
        self.start_run(run.id)
        return message

    def _edit_charts(self, analysis_id: UUID, decision: ChatDecision, calculations: list[Calculation],
                     open_seq: int | None, llm, model: str) -> AnalysisMessage:
        """Save the agent's chart list as a new version of that report, after the same check as the panel."""
        seq = decision.calculation or open_seq or max((c.run.seq for c in calculations if c.report), default=None)
        calc = next((c for c in calculations if c.run.seq == seq and c.report and c.result), None)
        if calc is None:
            text = f"Calculation {seq} has no report whose charts I could change." if seq else \
                "There is no report whose charts I could change yet."
            return self._record(analysis_id, "chart_edit", text, llm, model, details={"error": text})
        details = {"run_id": str(calc.run.id), "seq": calc.run.seq}
        try:
            charts = check_edit(decision.charts or [], calc.result.queries)
            edit = self.repository.add_report_edit(
                calc.run.id, [c.model_dump(mode="json") for c in charts], "chat", calc.edit_version
            )
        except (ReportEditError, ReportEditConflictError) as exc:
            logger.info("Chat of analysis %s: chart edit refused: %s", analysis_id, exc)
            text = f"I could not change the charts: {exc}"
            return self._record(analysis_id, "chart_edit", text, llm, model, run_id=calc.run.id,
                                details=details | {"error": str(exc)})
        return self._record(analysis_id, "chart_edit", decision.reply, llm, model, run_id=calc.run.id,
                            details=details | {"version": edit.version})

    def _record(self, analysis_id: UUID, kind: str, content: str, llm, model: str, *,
                run_id: UUID | None = None, details: dict | None = None) -> AnalysisMessage:
        usage = llm.usage_for(NODE) + llm.usage_for(REPORT_NODE) if llm is not None else TokenUsage()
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


def _last_question(messages: list[AnalysisMessage]) -> int | None:
    """The index of the newest message of the user."""
    return next((i for i in range(len(messages) - 1, -1, -1) if messages[i].role == "user"), None)


def _open_offer(history: list[AnalysisMessage]) -> AnalysisMessage | None:
    """The offer the user answers now: the last assistant message, when it is an offer not taken yet."""
    last = next((m for m in reversed(history) if m.role == "assistant"), None)
    if last is None or last.kind != "offer":
        return None
    taken = any((m.details or {}).get("offer") == last.id for m in history)
    return None if taken else last
