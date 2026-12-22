"""DashboardRefresher: new numbers for the cards of a dashboard every day, then a short insight per card.

    refresher.refresh(dashboard_id)          the numbers. SQL only, no AI:
        the approved SQL of each card -> its dates moved (period.py) -> the Data Source Layer
        (SQL guard, read-only role, limits) -> the same computation as in the analysis -> .result
    refresher.write_insights(dashboard_id)   one LLM call for all cards whose numbers changed

Two callers: the daily job (scripts/refresh_dashboards.py) and the page, when it opens and the job
has not run yet. Both are safe to repeat: what is fresh is left alone (force: not), and of two at
the same time only one works.

Every card is refreshed on its own. When one fails, it keeps its numbers with their day and says
why, and the others go on. Nothing here changes the analysis, or what a person edited.
"""

import datetime as dt
import logging
import re
from uuid import UUID

from app.agents import analysis
from app.agents.charts import resolve_chart
from app.agents.sql_analysis import SAMPLE_ROWS
from app.chat.base import LlmFactory
from app.config import Settings
from app.datasets import DatasetCatalog, DatasetError
from app.datasource import DataSource, DataSourceConnectionError, DataSourceError, QueryResult
from app.history import RunRepository
from app.llm import LlmError, TokenBudget, create_llm_client
from app.models.agent_outputs import Metric, QueryOutput
from app.public_errors import internal_error

from .cards import FRESH_FOR, RETRY_AFTER, Card, read_cards
from .insights import NODE, write_insights
from .layout import arrange
from .models import CardResult
from .period import move_sql

logger = logging.getLogger(__name__)

STALE_MINUTES = 10  # a refresh that runs for longer was interrupted (24 queries of at most 30 s, usually seconds)
_METRIC = re.compile(r"^(q\d+)_(?:corr_(?P<pair>.+))?")


class _CannotRefresh(Exception):
    """Why a card keeps its numbers; the message is shown on the card."""


class DashboardRefresher:
    def __init__(self, settings: Settings, repository: RunRepository, datasets: DatasetCatalog,
                 llm_factory: LlmFactory | None = None):
        self._settings = settings
        self._repository = repository
        self._datasets = datasets
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    # Unknown dashboards: DashboardNotFoundError.

    def refresh(self, dashboard_id: UUID, *, force: bool = False) -> int:
        """Run the queries of the cards that are due (force: of every rolling card).

        Returns how many cards failed. Does nothing while another refresh of the dashboard runs.
        """
        now = _now()
        due = [card for card in self._cards(dashboard_id)
               if card.mode == "rolling" and (force or card.refresh_due(now))]
        if not due or not self._repository.claim_dashboard_refresh(dashboard_id, stale_minutes=STALE_MINUTES):
            return 0
        failed = 0
        try:
            sources = _Sources(self._datasets)
            for card in due:
                result = self._refresh_card(card, sources)
                failed += result.error is not None
                self._repository.save_card_result(card.id, result.model_dump(mode="json"))
        finally:
            self._repository.end_dashboard_refresh(dashboard_id)
        logger.info("Dashboard %s: %d cards refreshed, %d failed", dashboard_id, len(due) - failed, failed)
        return failed

    def write_insights(self, dashboard_id: UUID, *, force: bool = False) -> str | None:
        """Write about the cards whose numbers or brief changed, once a day (force: now).

        Returns why it did not work, for the user; None: it worked, or there was nothing to do.
        """
        cards = [card for card in self._cards(dashboard_id) if card.insight_due]
        every = dt.timedelta() if force else FRESH_FOR
        if not cards or not self._repository.claim_dashboard_insights(dashboard_id, every=every):
            return None
        model, llm = self._settings.llm_model, None
        try:
            llm = self._llm_factory(model, TokenBudget(
                max_tokens_per_run=self._settings.llm_max_tokens_per_run,
                daily_token_limit=self._settings.llm_daily_token_limit,
                used_today=self._repository.tokens_used_today()))
            written = write_insights(llm, cards, self._datasets.name_of, _now())
        except LlmError as exc:  # written for users, e.g. "Daily token limit ... is reached."
            logger.warning("Dashboard %s got no insights: %s", dashboard_id, exc)
            error = str(exc)
        except Exception as exc:
            error = internal_error(logger, "The insights could not be written because of an internal error", exc,
                                   log_message=f"Insights of dashboard {dashboard_id} failed")
        else:
            for card, insight in written:
                self._repository.save_card_insight(card.id, insight.model_dump(mode="json"))
            error = None
            logger.info("Dashboard %s: %d insights written", dashboard_id, len(written))
        if llm is not None and (usage := llm.usage_for(NODE)).total_tokens:
            self._repository.add_insight_call(dashboard_id, getattr(llm, "model_name", model),
                                              usage.input_tokens, usage.output_tokens)
        if error:  # the next try does not have to wait a day
            self._repository.set_dashboard_insights_at(dashboard_id, _now() - FRESH_FOR + RETRY_AFTER)
        return error

    # -- internals -----------------------------------------------------------------------------------

    def _cards(self, dashboard_id: UUID) -> list[Card]:
        """In the order of the page."""
        self._repository.get_dashboard(dashboard_id)
        cards = read_cards(self._repository.list_dashboard_cards(dashboard_id), self._repository, self._datasets)
        return [cards[index] for index, _ in arrange([card.shown for card in cards])]

    def _refresh_card(self, card: Card, sources: "_Sources") -> CardResult:
        kept = card.result or CardResult(tried_at=_now())
        try:
            return self._new_result(card, sources)
        except _CannotRefresh as exc:
            error = str(exc)
        except Exception as exc:
            error = internal_error(logger, "The numbers could not be refreshed because of an internal error", exc,
                                   log_message=f"Refresh of card {card.id} failed")
        logger.warning("Card %s keeps its numbers: %s", card.id, error)
        return kept.model_copy(update={"tried_at": _now(), "error": error})

    def _new_result(self, card: Card, sources: "_Sources") -> CardResult:
        query, dataset = card.content.query, card.row.dataset
        source, data_end = sources.open(dataset)
        sql = query.sql
        if card.rolling.move is not None:
            if data_end is None:
                raise _CannotRefresh("The data source has no data.")
            sql = move_sql(sql, source.sql_dialect, card.rolling.move, data_end)
        rows = sources.run(dataset, sql)
        if rows.row_count >= source.max_rows and not query.hit_row_limit:
            raise _CannotRefresh(f"The result has more than {source.max_rows:,} rows now, so it would be cut.")
        output = QueryOutput.from_query_result(query.purpose, rows, sample_size=SAMPLE_ROWS)
        metric = None
        if card.content.chart is not None:
            for chart in filter(None, [card.content.chart, card.edit.chart]):
                # Without colours: a highlighted category can be missing for a day, the chart then has the default ones.
                problem = resolve_chart(chart.model_copy(update={"colors": None}), [output])
                if isinstance(problem, str):
                    raise _CannotRefresh(f"The new result cannot be drawn. {problem}")
        else:
            metric = _same_metric(card.content.metric, rows)
            output = output.model_copy(update={"sample_rows": [], "chart_rows": []})  # like when it was added
        result = CardResult(query=output, metric=metric, at=_now(), data_end=data_end, tried_at=_now())
        if metric is not None:
            shown = card.now.metric
            if metric.value != shown.value:
                return result.model_copy(update={"previous": shown, "previous_end": card.data_end})
            if card.result:
                return result.model_copy(update={
                    "previous": card.result.previous, "previous_end": card.result.previous_end})
        return result


class _Sources:
    """The data sources of one refresh. Two cards with the same SQL share one execution."""

    def __init__(self, datasets: DatasetCatalog):
        self._datasets = datasets
        self._ends: dict[str, dt.date | None] = {}
        self._results: dict[tuple[str, str], QueryResult | _CannotRefresh] = {}

    def open(self, dataset: str) -> tuple[DataSource, dt.date | None]:
        """The source and the newest day of its data."""
        try:
            source = self._datasets.data_source(dataset)
            sql = self._datasets.get(dataset).coverage_sql()
        except DatasetError:
            raise _CannotRefresh("Its data source was removed.") from None
        if dataset not in self._ends:
            rows = self.run(dataset, sql).rows if sql else []
            last = rows[0][1] if rows else None
            self._ends[dataset] = last.date() if isinstance(last, dt.datetime) else last
        return source, self._ends[dataset]

    def run(self, dataset: str, sql: str) -> QueryResult:
        """A failure is kept too: the other cards do not wait for the same dead source again."""
        if (dataset, sql) not in self._results:
            self._results[dataset, sql] = self._execute(dataset, sql)
        result = self._results[dataset, sql]
        if isinstance(result, _CannotRefresh):
            raise result
        return result

    def _execute(self, dataset: str, sql: str) -> QueryResult | _CannotRefresh:
        try:
            return self._datasets.data_source(dataset).execute_query(sql)
        except DataSourceConnectionError as exc:  # the driver's message names hosts: log it, do not show it
            return _CannotRefresh(internal_error(logger, "The data source is not reachable", exc))
        except DataSourceError as exc:
            return _CannotRefresh(f"Its query failed: {exc}")


def _same_metric(metric: Metric, rows: QueryResult) -> Metric:
    """The number of the same name, computed from the new rows as the analysis did it."""
    name = _METRIC.match(metric.name)
    prefix, pair = (name.group(1), name.group("pair")) if name else ("q1", None)
    # q1_corr_price_vs_rating: the correlation was asked for, so it is asked for again.
    pairs = [tuple(pair.split("_vs_", 1))] if pair and "_vs_" in pair else []
    metrics, _ = analysis.profile(prefix, analysis.to_dataframe(rows), pairs)
    found = next((m for m in metrics if m.name == metric.name), None)
    if found is None or found.value is None:
        raise _CannotRefresh("The new result does not have this number.")
    return found


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
