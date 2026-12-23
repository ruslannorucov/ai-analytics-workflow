"""DashboardRefresher: new numbers for the cards of a dashboard every day, then a short insight per card.

    refresher.refresh(dashboard_id)          the numbers. SQL only, no AI:
        the approved SQL of each card -> its dates moved (period.py) -> the Data Source Layer
        (SQL guard, read-only role, limits) -> the same computation as in the analysis -> .result
        (calculate.py; a card with saved filters gets its filtered numbers)
    refresher.write_insights(dashboard_id)   one LLM call for all cards whose numbers changed

Two callers: the daily job (scripts/refresh_dashboards.py) and the page, when it opens and the job
has not run yet. Both are safe to repeat: what is fresh is left alone (force: not), and of two at
the same time only one works.

Every card is refreshed on its own. When one fails, it keeps its numbers with their day and says
why, and the others go on. Nothing here changes the analysis, or what a person edited.
"""

import datetime as dt
import logging
from uuid import UUID

from app.chat.base import LlmFactory
from app.config import Settings
from app.datasets import DatasetCatalog
from app.history import RunRepository
from app.llm import LlmError, TokenBudget, create_llm_client
from app.public_errors import internal_error

from .calculate import CannotCalculateError, Sources, calculate
from .cards import FRESH_FOR, RETRY_AFTER, Card, read_cards
from .insights import NODE, write_insights
from .layout import arrange
from .models import CardResult

logger = logging.getLogger(__name__)

STALE_MINUTES = 10  # a refresh that runs for longer was interrupted (24 queries of at most 30 s, usually seconds)


class DashboardRefresher:
    def __init__(self, settings: Settings, repository: RunRepository, datasets: DatasetCatalog,
                 llm_factory: LlmFactory | None = None):
        self._settings = settings
        self._repository = repository
        self._datasets = datasets
        self._llm_factory = llm_factory or (lambda model, budget: create_llm_client(settings, model, budget))

    # Unknown dashboards: DashboardNotFoundError.

    def refresh(self, dashboard_id: UUID, *, force: bool = False, new_filters: bool = False) -> int:
        """Run the queries of the cards that are due (force: of every card that is kept up to date).

        new_filters: only of the cards whose saved filters changed, also when they just failed.
        Returns how many cards failed. Does nothing while another refresh of the dashboard runs.
        """
        now = _now()
        due = [card for card in self._cards(dashboard_id)
               if (card.filters_changed if new_filters else card.refresh_due(now) or (force and card.kept_current))]
        if not due or not self._repository.claim_dashboard_refresh(dashboard_id, stale_minutes=STALE_MINUTES):
            return 0
        failed = 0
        try:
            sources = Sources(self._datasets)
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
            self._repository.add_dashboard_call(dashboard_id, getattr(llm, "model_name", model),
                                              usage.input_tokens, usage.output_tokens)
        if error:  # the next try does not have to wait a day
            self._repository.set_dashboard_insights_at(dashboard_id, _now() - FRESH_FOR + RETRY_AFTER)
        return error

    # -- internals -----------------------------------------------------------------------------------

    def _cards(self, dashboard_id: UUID) -> list[Card]:
        """In the order of the page."""
        dashboard = self._repository.get_dashboard(dashboard_id)
        cards = read_cards(self._repository.list_dashboard_cards(dashboard_id), self._repository, self._datasets,
                           dashboard.filters)
        return [cards[index] for index, _ in arrange([card.shown for card in cards], [card.wish for card in cards])]

    def _refresh_card(self, card: Card, sources: Sources) -> CardResult:
        kept = card.result or CardResult(tried_at=_now())
        try:
            return calculate(card, card.wanted, sources)
        except CannotCalculateError as exc:
            error = str(exc)
        except Exception as exc:
            error = internal_error(logger, "The numbers could not be refreshed because of an internal error", exc,
                                   log_message=f"Refresh of card {card.id} failed")
        logger.warning("Card %s keeps its numbers: %s", card.id, error)
        return kept.model_copy(update={"tried_at": _now(), "error": error})


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
