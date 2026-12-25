"""DashboardBuilder: a whole dashboard from a written brief.

    plan(id, brief)     the Dashboard Agent (planner.py, one LLM call) lists what exists already and
                        what needs a new analysis. Nothing is added and nothing starts.
    build(id, items)    the user's yes to some of the items: the existing results are added at once,
                        the new analyses run one after another
    run_finished(run)   called whenever a run of the app has ended: its result goes to its place
                        on the dashboard, and the next analysis starts
    retry(id, item)     an item that failed, once more
    discard(id)         forget the plan and stop what still runs; the cards stay
    resume()            after a restart: go on where the plans stopped

The yes covers what the analysis is about, so its run does not ask for the approval of its plan;
the SQL is approved by a person as always. A failed analysis does not stop the others.

Every change of a plan locks the dashboard, so a click, a finished run and a restart cannot start the
same analysis twice. The LLM is called outside the lock.
"""

import logging
import re
from collections.abc import Callable, Collection
from typing import TypeVar
from uuid import UUID

from app.chat.base import LlmFactory
from app.config import Settings
from app.datasets import DatasetCatalog, UnknownDatasetError
from app.history import (
    DashboardCardExistsError,
    DashboardFullError,
    DashboardNotFoundError,
    Run,
    RunNotFoundError,
    RunRepository,
)
from app.llm import LlmError, StructuredLlm, TokenBudget, create_llm_client
from app.models.agent_outputs import ChartSpec, Metric, QueryOutput
from app.models.enums import FINAL_RUN_STATUSES, RunStatus
from app.public_errors import internal_error
from app.reports import ReportContent, ReportEditError, ReportNotAvailableError

from .calculate import CannotCalculateError, Sources
from .cards import read_rolling
from .layout import Wish
from .models import CardContent
from .period import names_a_period
from .plan import DashboardPlan, PlanItem, read_plan
from .planner import (
    MAX_ITEMS,
    MAX_NEW,
    MAX_RESULTS_TEXT,
    NODE,
    Candidate,
    Picked,
    PlanDraft,
    clean_ref,
    pick_results,
    plan_dashboard,
    without_llm,
)
from .service import CardNotPossibleError, DashboardService, query_of

logger = logging.getLogger(__name__)

T = TypeVar("T")
_WITH_RESULT = (RunStatus.COMPLETED, RunStatus.NEEDS_REVIEW)
_NOT_ADDED = (CardNotPossibleError, ReportEditError, ReportNotAvailableError, DashboardFullError, RunNotFoundError)
SOURCE_REMOVED = "Its data source was removed."


class PlanNotPossibleError(Exception):
    """The plan is not in a state that allows this; the message says why."""


class DashboardBuilder:
    def __init__(self, settings: Settings, repository: RunRepository, dashboards: DashboardService,
                 datasets: DatasetCatalog, start_run: Callable[[UUID], object],
                 cancel_run: Callable[[UUID], object] | None = None, llm_factory: LlmFactory | None = None):
        self._settings = settings
        self._repository = repository
        self._dashboards = dashboards
        self._datasets = datasets
        self._start_run = start_run
        self._cancel_run = cancel_run
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    # Unknown or deleted dashboards: DashboardNotFoundError.

    def read(self, dashboard_id: UUID) -> DashboardPlan | None:
        """The plan and how far it is. None: this dashboard has none."""
        return read_plan(self._repository.get_dashboard(dashboard_id).plan, self._repository)

    def plan(self, dashboard_id: UUID, brief: str, *, name_it: bool = False) -> DashboardPlan:
        """Propose what to show. name_it: the agent names the dashboard too. Raises PlanNotPossibleError.

        When the agent cannot answer, the plan is `failed` and keeps the brief.
        """
        self._refuse_while_building(self._repository.get_dashboard(dashboard_id).plan)
        try:
            view = self._dashboards.view(dashboard_id)
            candidates, origin, older = self._candidates(dashboard_id)
            shown = [card.chart.title if card.chart else card.metric.description or card.metric.name for card in view.cards]
            sources = self._sources_text()
            draft = self._ask(dashboard_id, lambda llm: plan_dashboard(llm, brief, candidates, sources, shown))
            plan = self._read_draft(brief, draft, {c.ref: c for c in candidates}, origin)
            plan.older_results = older
        except LlmError as exc:  # written for users, e.g. "Daily token limit ... is reached."
            logger.warning("Dashboard %s got no plan: %s", dashboard_id, exc)
            draft, plan = None, DashboardPlan(brief=brief, status="failed", error=str(exc))
        except DashboardNotFoundError:
            raise
        except Exception as exc:
            error = internal_error(logger, "The dashboard could not be planned because of an internal error", exc,
                                   log_message=f"Plan of dashboard {dashboard_id} failed")
            draft, plan = None, DashboardPlan(brief=brief, status="failed", error=error)
        with self._repository.together():
            self._refuse_while_building(self._repository.lock_dashboard_plan(dashboard_id))
            self._save(dashboard_id, plan)
            if name_it and draft is not None and (title := " ".join(draft.title.split())):
                self._repository.rename_dashboard(dashboard_id, title)
        logger.info("Dashboard %s: plan %s, %d existing, %d new", dashboard_id, plan.status,
                    sum(i.kind == "existing" for i in plan.items), sum(i.kind == "new" for i in plan.items))
        return plan

    def build(self, dashboard_id: UUID, item_ids: Collection[int]) -> DashboardPlan:
        """The yes to these items; the others are left out. Raises PlanNotPossibleError."""
        with self._repository.together():
            plan = self._locked(dashboard_id)
            if plan.status != "proposed":
                raise PlanNotPossibleError("This plan was accepted already.")
            chosen = [item for item in plan.items if item.id in set(item_ids)]
            if not chosen:
                raise PlanNotPossibleError("Choose at least one chart or number.")
            for item in plan.items:
                if item not in chosen:
                    item.status = "left_out"
                elif item.kind == "new":
                    item.status = "waiting"
                else:
                    self._add_existing(dashboard_id, item)
            plan.status = "building"
            run_id = self._next(dashboard_id, plan)
        self._start(run_id)
        return self.read(dashboard_id)

    def retry(self, dashboard_id: UUID, item_id: int) -> DashboardPlan:
        """Try an item that failed again. Raises PlanNotPossibleError."""
        with self._repository.together():
            plan = self._locked(dashboard_id)
            item = plan.item(item_id)
            if item is None or item.status != "failed":
                raise PlanNotPossibleError("Only an item that failed can be tried again.")
            item.note = None
            if item.kind == "existing":
                self._add_existing(dashboard_id, item)
            elif self._works(item):
                raise PlanNotPossibleError("Its analysis is working again already. The result comes here when it ends.")
            else:
                item.status = "waiting"
            plan.status = "building"
            run_id = self._next(dashboard_id, plan)
        self._start(run_id)
        return self.read(dashboard_id)

    def discard(self, dashboard_id: UUID) -> None:
        """Forget the plan. What is on the dashboard stays; an analysis of the plan that still works is stopped."""
        with self._repository.together():
            stored = self._repository.lock_dashboard_plan(dashboard_id)
            running = read_plan(stored, self._repository).running if stored else None
            self._repository.set_dashboard_plan(dashboard_id, None)
        if running and running.run_id and running.run_status not in FINAL_RUN_STATUSES and self._cancel_run:
            try:
                self._cancel_run(running.run_id)
            except Exception:  # it has just ended
                logger.info("Run %s of dashboard %s could not be stopped", running.run_id, dashboard_id, exc_info=True)

    def run_finished(self, run_id: UUID) -> None:
        """A run has ended. When an item of a plan waits for it: place its result, start the next. Never raises."""
        try:
            run = self._repository.get_run(run_id)
            if run is None or run.trigger != "initial" or run.status not in FINAL_RUN_STATUSES:
                return
            analysis = self._repository.get_analysis(run.analysis_id)
            if analysis is None or analysis.for_dashboard_id is None:
                return
            self._finish(analysis.for_dashboard_id, run)
        except DashboardNotFoundError:
            pass  # deleted while its analysis was working
        except Exception:
            logger.exception("The result of run %s did not reach its dashboard", run_id)

    def resume(self) -> None:
        """Go on with the plans a stopped server left. Call after the interrupted runs were marked as failed."""
        for dashboard_id in self._repository.dashboards_being_built():
            try:
                running = self.read(dashboard_id).running
                if running is not None:
                    if running.run_id and running.run_status in FINAL_RUN_STATUSES:
                        self.run_finished(running.run_id)
                    continue  # else it waits for the approval of its SQL
                with self._repository.together():
                    run_id = self._next(dashboard_id, self._locked(dashboard_id))
                self._start(run_id)
            except Exception:
                logger.exception("Dashboard %s could not go on with its plan", dashboard_id)

    # -- carrying out a plan ------------------------------------------------------------------------------

    def _finish(self, dashboard_id: UUID, run: Run) -> None:
        def open_item(plan: DashboardPlan | None) -> PlanItem | None:
            # failed: a person ran the analysis again on its own page, and now there is a result.
            waits = ("running", "failed") if run.status in _WITH_RESULT else ("running",)
            return next((i for i in plan.items if i.analysis_id == run.analysis_id and i.status in waits), None) if plan else None

        item = open_item(self.read(dashboard_id))
        if item is None:
            return
        candidates, picked = [], []
        if run.status in _WITH_RESULT:
            candidates = self._results_of(run)
            picked = self._pick(dashboard_id, item, candidates)
        with self._repository.together():
            stored = self._repository.lock_dashboard_plan(dashboard_id)
            plan = DashboardPlan.model_validate(stored) if stored else None
            item = open_item(plan)
            if item is None:
                return  # discarded, or this end was reported twice
            item.run_id = run.id
            if run.status in _WITH_RESULT:
                self._place(dashboard_id, item, run, {c.ref: c for c in candidates}, picked)
            else:
                item.status, item.note = "failed", _why(run)
            next_run = self._next(dashboard_id, plan)
        self._start(next_run)

    def _pick(self, dashboard_id: UUID, item: PlanItem, candidates: list[Candidate]) -> list[Picked]:
        if len(candidates) > 1:
            try:
                picked = self._ask(dashboard_id, lambda llm: pick_results(llm, item.title, item.brief or "", candidates))
                if picked:
                    return picked
            except Exception as exc:  # a busy model must not keep a finished result off the dashboard
                logger.warning("Dashboard %s: the results of %r were chosen by the rule: %s", dashboard_id, item.title, exc)
        return without_llm(candidates)

    def _place(self, dashboard_id: UUID, item: PlanItem, run: Run, candidates: dict[str, Candidate],
               picked: list[Picked]) -> None:
        added, problem = 0, None
        for one in picked:
            result = candidates[one.result]
            title = one.title or (item.title if len(picked) == 1 else None)
            problem = self._add(dashboard_id, item, run.id, result.chart, result.metric and result.metric.name, title)
            added += problem is None
        if added:
            item.status = "added"
            item.note = ("The analysis asks for a review: open it and check its warning."
                         if run.status is RunStatus.NEEDS_REVIEW else None)
        else:
            item.status, item.note = "failed", problem or "The analysis found no chart or key number to show."

    def _add_existing(self, dashboard_id: UUID, item: PlanItem) -> None:
        item.note = self._add(dashboard_id, item, item.run_id, item.chart, item.metric, item.title)
        item.status = "failed" if item.note else "added"

    def _add(self, dashboard_id: UUID, item: PlanItem, run_id: UUID, chart: ChartSpec | None, metric: str | None,
             title: str | None) -> str | None:
        """Put one result on the dashboard. Returns why it was not possible."""
        try:
            self._dashboards.add_card(
                dashboard_id, run_id, chart=chart, metric=None if chart else metric, wish=Wish(item.place, item.width),
                chart_title=_neutral(title, chart), brief=item.focus)
        except DashboardCardExistsError:
            pass  # somebody added it meanwhile
        except _NOT_ADDED as exc:
            return str(exc)
        return None

    def _next(self, dashboard_id: UUID, plan: DashboardPlan) -> UUID | None:
        """Save the plan; when no analysis of it runs, take the next one. Returns the run to start after the commit."""
        run_id = None
        while plan.running is None and (item := next((i for i in plan.items if i.status == "waiting"), None)):
            try:
                self._datasets.get(item.dataset)
            except UnknownDatasetError:
                item.status, item.note = "failed", SOURCE_REMOVED
                continue
            run_id = self._new_run(dashboard_id, item)
            item.status = "running"
        if plan.running is None and plan.status == "building":
            plan.status = "done"
        self._save(dashboard_id, plan)
        return run_id

    def _new_run(self, dashboard_id: UUID, item: PlanItem) -> UUID:
        if item.analysis_id is not None and (analysis := self._repository.get_analysis(item.analysis_id)):
            run = self._repository.create_run(analysis.brief, self._settings.llm_model, analysis_id=analysis.id)
        else:  # the first try, or its analysis was deleted
            analysis, run = self._repository.create_analysis(
                item.brief, self._settings.llm_model, item.dataset, title=item.title, for_dashboard_id=dashboard_id,
                plan_approved=True)
        item.analysis_id, item.analysis_title, item.run_id = analysis.id, analysis.title, run.id
        return run.id

    def _start(self, run_id: UUID | None) -> None:
        if run_id is not None:
            self._start_run(run_id)

    def _works(self, item: PlanItem) -> bool:
        return item.analysis_id is not None and any(
            run.status not in FINAL_RUN_STATUSES for run in self._repository.list_analysis_runs(item.analysis_id))

    def _locked(self, dashboard_id: UUID) -> DashboardPlan:
        stored = self._repository.lock_dashboard_plan(dashboard_id)
        if stored is None:
            raise PlanNotPossibleError("This dashboard has no plan any more.")
        return DashboardPlan.model_validate(stored)

    def _save(self, dashboard_id: UUID, plan: DashboardPlan) -> None:
        self._repository.set_dashboard_plan(dashboard_id, plan.model_dump(mode="json", exclude={"items": {"__all__": {"run_status"}}}))

    @staticmethod
    def _refuse_while_building(stored: dict | None) -> None:
        if stored and stored.get("status") == "building":
            raise PlanNotPossibleError("This dashboard is being built from a brief now. Wait until it ends, or stop it.")

    # -- what the agent reads -------------------------------------------------------------------------------

    def _ask(self, dashboard_id: UUID, call: Callable[[StructuredLlm], T]) -> T:
        """One LLM call within the daily budget; its tokens are recorded, also when it fails."""
        model, llm = self._settings.llm_model, None
        try:
            llm = self._llm_factory(model, TokenBudget(
                max_tokens_per_run=self._settings.llm_max_tokens_per_run,
                daily_token_limit=self._settings.llm_daily_token_limit,
                used_today=self._repository.tokens_used_today()))
            return call(llm)
        finally:
            if llm is not None and (usage := llm.usage_for(NODE)).total_tokens:
                self._repository.add_dashboard_call(dashboard_id, getattr(llm, "model_name", model),
                                                    usage.input_tokens, usage.output_tokens)

    def _candidates(self, dashboard_id: UUID) -> tuple[list[Candidate], dict[str, PlanItem], bool]:
        """The results of finished analyses that are not on the dashboard, the newest first; each ready as an
        item of the plan; and whether there are more than the agent can read."""
        candidates: list[Candidate] = []
        items: dict[str, PlanItem] = {}
        seen: set[tuple] = set()
        room = MAX_RESULTS_TEXT
        results, older = self._dashboards.finished_results(dashboard_id)
        origins = self._repository.origins_of_runs({r.record.run.id for r in results}) if results else {}
        for result in results:
            run, title = result.record.run, result.record.analysis_title
            name = self._datasets.name_of(run.dataset)
            found = [(c, None) for c, added in result.charts if not added] + [
                (None, m) for m, added in result.numbers if not added]
            for chart, metric in found:
                label = chart.title if chart else metric.description or metric.name
                same = (run.dataset, bool(chart), label.strip().lower())
                if same in seen:  # the same analysis, run again: the newest counts
                    continue
                query = _query(chart, metric, result.report)
                period = self._period(CardContent(chart=chart, metric=metric, query=query), run, origins)
                ref = f"{'c' if chart else 'n'}{len(candidates) + 1}"
                text = _text(ref, chart, metric, query) + f"; {period}; from \"{title}\" ({_clip(run.question)}); source {name}"
                if len(text) > room:
                    older = True
                    break
                room -= len(text)
                seen.add(same)
                candidates.append(Candidate(ref, text, chart, metric))
                items[ref] = PlanItem(
                    id=0, kind="existing", title=label, dataset=run.dataset, dataset_name=name, place=1, chart=chart,
                    metric=metric.name if metric else None, period=period, analysis_id=run.analysis_id,
                    analysis_title=title, run_id=run.id)
        return candidates, items, older

    def _period(self, content: CardContent, run: Run, origins: dict) -> str:
        rolling = read_rolling(content, run.dataset, origins.get(run.id), self._datasets)
        start, end = rolling.period.start, rolling.period.end or rolling.data_end
        days = f"{start or 'all data'} to {end}" if end else f"calculated {run.finished_at.date()}"
        kept = rolling.default == "rolling" and not rolling.why_not
        return f"covers {days}, {'kept up to date every day' if kept else 'stays as it is'}"

    def _results_of(self, run: Run) -> list[Candidate]:
        report = self._dashboards.report_of(run)
        charts = [Candidate(f"c{n}", _text(f"c{n}", c, None, _query(c, None, report)), chart=c)
                  for n, c in enumerate(report.charts, start=1)]
        return charts + [Candidate(f"n{n}", _text(f"n{n}", None, m, _query(None, m, report)), metric=m)
                         for n, m in enumerate(report.key_metrics, start=1)]

    def _sources_text(self) -> str:
        """Every data source with what it holds, so that the agent asks no analysis for data that is not there."""
        sources = Sources(self._datasets)
        texts = []
        for dataset_id in [*self._datasets.ids, *(upload.id for upload in self._repository.list_uploads())]:
            try:
                dataset = self._datasets.get(dataset_id)
                source, newest = sources.open(dataset_id)
                tables = source.get_schema().tables
            except (CannotCalculateError, UnknownDatasetError) as exc:
                logger.warning("Data source %s is left out of a plan: %s", dataset_id, exc)
                continue
            except Exception:
                logger.warning("Data source %s is left out of a plan", dataset_id, exc_info=True)
                continue
            lines = [f"## {dataset.id}: {dataset.name}", dataset.description]
            if newest:
                lines.append(f"Its data goes up to {newest.isoformat()}.")
            if dataset.metrics:
                lines.append("Agreed numbers: " + "; ".join(f"{m.name}: {m.description}" for m in dataset.metrics))
            lines += [f"- {table.name}: {', '.join(column.name for column in table.columns)}" for table in tables]
            if dataset.masked_columns:
                lines.append(f"Masked personal data, no real values: {', '.join(dataset.masked_columns)}")
            texts.append("\n".join(lines))
        return "\n\n".join(texts) or "None: only existing results can be used."

    # -- from the answer to a plan ----------------------------------------------------------------------------

    def _read_draft(self, brief: str, draft: PlanDraft, candidates: dict[str, Candidate],
                    existing: dict[str, PlanItem]) -> DashboardPlan:
        """The items that are possible. What the agent named and does not exist is dropped."""
        plan = DashboardPlan(brief=brief, status="proposed", missing=[text.strip() for text in draft.missing if text.strip()])
        used: set[str] = set()
        new = 0
        for planned in draft.items:
            if len(plan.items) == MAX_ITEMS:
                break
            title = " ".join(planned.title.split())
            place = {"id": len(plan.items) + 1, "place": len(plan.items) + 1, "focus": (planned.focus or "").strip()}
            if planned.source == "existing":
                ref = clean_ref(planned.result)
                if ref not in candidates or ref in used:
                    logger.warning("The plan names a result that does not exist or twice: %r", planned.result)
                    continue
                used.add(ref)
                item = existing[ref]
                plan.items.append(item.model_copy(update={
                    **place, "title": _neutral(title, item.chart) or item.title,
                    "width": planned.width if item.chart else None}))
                continue
            question = (planned.brief or "").strip() or title  # the user reads it before saying yes
            dataset = self._dataset(planned.dataset)
            if dataset is None or len(question) < 3:
                logger.warning("The plan names no data source that exists: %r", planned.dataset)
                plan.missing.append(f"{title}: no data source was found for it.")
                continue
            if new == MAX_NEW:
                plan.missing.append(f"{title}: one plan starts at most {MAX_NEW} new analyses. Add it later with “Add chart”.")
                continue
            new += 1
            plan.items.append(PlanItem(kind="new", title=title, brief=question, dataset=dataset.id, dataset_name=dataset.name,
                                       width=planned.width, **place))
        return plan

    def _dataset(self, named: str | None):
        """The data source the agent named: by its id, or by words that fit exactly one ('Sales'). None: unclear.
        With only one there is nothing to choose."""
        named = (named or "").strip()
        try:
            return self._datasets.get(named)
        except UnknownDatasetError:
            pass
        names = {dataset_id: self._datasets.get(dataset_id).name for dataset_id in self._datasets.ids}
        names |= {upload.id: upload.name for upload in self._repository.list_uploads()}
        if named and len(names) > 1:
            words = named.casefold()
            names = {i: name for i, name in names.items() if words in f"{i}: {name}".casefold() or name.casefold() in words}
        return self._datasets.get(next(iter(names))) if len(names) == 1 else None


# -- small helpers ------------------------------------------------------------------------------------------


def _query(chart: ChartSpec | None, metric: Metric | None, report: ReportContent) -> QueryOutput | None:
    queries = report.analysis.queries if report.analysis else []
    if chart:
        return next((q for q in queries if q.purpose == chart.query), None)
    return query_of(metric, queries)


def _text(ref: str, chart: ChartSpec | None, metric: Metric | None, query: QueryOutput | None) -> str:
    """One result in a line. The purpose of its query often says more than its title."""
    about = f" [{query.purpose}]" if query else ""
    if chart:
        return f"- {ref}: {chart.type} chart \"{chart.title}\", {', '.join(chart.y)} by {chart.x}{about}"
    unit = f" ({metric.unit})" if metric.unit else ""
    return f"- {ref}: key number \"{metric.description or metric.name}\"{unit}, {metric.name}{about}"


def _clip(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _neutral(title: str | None, chart: ChartSpec | None) -> str | None:
    """A title that stays true when the numbers change. None: the chart keeps its own (a number always does)."""
    title = " ".join((title or "").split())
    if chart is None or not title or names_a_period(title):
        return None
    if set(re.findall(r"\d+", title)) - set(re.findall(r"\d+", chart.title)):  # "Top 10 dishes" may stay
        return None
    return title


def _why(run: Run) -> str:
    if run.status is RunStatus.REJECTED:
        return "You rejected its SQL."
    if run.status is RunStatus.CANCELLED:
        return "You stopped it."
    return run.error or "The analysis ended without a result."
