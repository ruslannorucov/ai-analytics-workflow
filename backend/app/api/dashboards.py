"""Dashboards people build from the results of their analyses.

GET    /dashboards                       the list
POST   /dashboards                       a new one: empty, or with its first card
GET    /dashboards/{id}                  its cards, placed by code
PATCH  /dashboards/{id}                  another name, changed cards, removed cards (the Edit mode)
DELETE /dashboards/{id}                  remove it (the analyses stay)
POST   /dashboards/{id}/cards            add a chart or a key number of a finished run
DELETE /dashboards/{id}/cards/{card_id}  take a card off
POST   /dashboards/period                the days a result covers, before it is added
POST   /dashboards/{id}/refresh          today's numbers for its cards (the page calls it when they are due)
POST   /dashboards/{id}/insights         then the short texts about them (one LLM call)
GET    /dashboards/{id}/filters          what it can be filtered by
POST   /dashboards/{id}/filtered         the page through filters that are not stored
PUT    /dashboards/{id}/filters          the filters everybody sees when it opens
GET    /dashboards/{id}/results          the charts and key numbers "Add chart" offers
POST   /dashboards/{id}/plan             what a dashboard for this brief would show (one LLM call)
GET    /dashboards/{id}/plan             that plan, and how far it is
POST   /dashboards/{id}/plan/build       yes to some of its items: add what exists, start what is new
POST   /dashboards/{id}/plan/items/{n}/retry   an item that failed, once more
DELETE /dashboards/{id}/plan             forget it, and stop what still runs
GET    /dashboards/{id}/messages         its chat
POST   /dashboards/{id}/messages         ask (also .../{message_id}/accept and .../{message_id}/retry)

Every card is a stored result: opening the page runs no query and calls no AI. Filters run the
approved SQL of the cards with one more condition, read-only as always; anybody who can see
the dashboard can filter it, saving the filters for everybody needs the role Member. The daily job refreshes
the numbers; when it has not run yet, the page asks for the refresh after it has opened. The chat
answers from the cards and the analyses behind them; when a question needs other numbers it
offers a new analysis, which starts only when the user accepts. Every role can read, and the
refresh that is due runs for whoever opens the page first (once a day); every change, every
question and a refresh on demand needs the role Member.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.chat import EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError
from app.dashboards import (
    ActiveFilters,
    AvailableResults,
    CardNotPossibleError,
    CardPeriod,
    DashboardCardView,
    DashboardEmptyError,
    DashboardPlan,
    DashboardView,
    FilterOptions,
    Filters,
    PlanNotPossibleError,
)
from app.history import DashboardCardExistsError, DashboardFullError, DashboardNotFoundError
from app.reports import ReportEditError, ReportNotAvailableError

from .analyses import answered, check_message, check_text_length
from .deps import (
    NEEDS_MEMBER,
    ActivityDep,
    DashboardBuilderDep,
    DashboardChatDep,
    DashboardFiltersDep,
    DashboardRefresherDep,
    DashboardsDep,
    SettingsDep,
    require_member,
    require_member_to_force,
)
from .schemas import (
    DashboardCardAdded,
    DashboardCardCreate,
    DashboardCreate,
    DashboardFiltersSave,
    DashboardInsights,
    DashboardList,
    DashboardMessageCreate,
    DashboardMessageRetry,
    DashboardPlanAccept,
    DashboardPlanCreate,
    DashboardResult,
    DashboardUpdate,
    MessageList,
)

router = APIRouter(prefix="/dashboards", tags=["dashboards"])

NOT_FOUND = {404: {"description": "No such dashboard, card or run."}}
CHANGE = {
    "dependencies": [Depends(require_member)],
    "responses": {**NOT_FOUND, **NEEDS_MEMBER},
}
FORCE = {**CHANGE, "dependencies": [Depends(require_member_to_force)]}
ADD = {
    "dependencies": CHANGE["dependencies"],
    "responses": {
        **CHANGE["responses"],
        409: {"description": "Already on the dashboard, the dashboard is full, or the run has no result."},
        422: {"description": "The chart or number is not in the results of the run."},
    },
}


@router.get("", response_model=DashboardList)
def list_dashboards(dashboards: DashboardsDep) -> DashboardList:
    """The dashboards, the last changed first."""
    return DashboardList(items=dashboards.summaries())


@router.post("", response_model=DashboardView, status_code=status.HTTP_201_CREATED, **ADD)
def create_dashboard(body: DashboardCreate, response: Response, dashboards: DashboardsDep,
                     entry: ActivityDep) -> DashboardView:
    """A new dashboard. When its first card cannot be added, no dashboard is created."""
    title = _title(body.title)
    with _http_errors():
        if body.card is None:
            view = dashboards.create(title)
        else:
            view = dashboards.create(title, body.card.run_id, chart=body.card.chart, metric=body.card.metric,
                                     period=body.card.period)
    entry.about("dashboard", view.id)
    entry.add(results=[_result(card) for card in view.cards])
    response.headers["Location"] = f"/dashboards/{view.id}"
    return view


@router.post("/period", response_model=CardPeriod, responses={**NOT_FOUND, 422: ADD["responses"][422]})
def get_period(body: DashboardResult, dashboards: DashboardsDep) -> CardPeriod:
    """The days a result covers and whether they would move with the data. Changes nothing."""
    with _http_errors():
        return dashboards.period_of(body.run_id, chart=body.chart, metric=body.metric)


@router.get("/{dashboard_id}", response_model=DashboardView, responses=NOT_FOUND)
def get_dashboard(dashboard_id: UUID, dashboards: DashboardsDep) -> DashboardView:
    """The dashboard with its cards in page order, each with its data source and its analysis."""
    with _http_errors():
        return dashboards.view(dashboard_id)


@router.patch("/{dashboard_id}", response_model=DashboardView, dependencies=CHANGE["dependencies"], responses={
    **CHANGE["responses"], 422: {"description": "The name is empty, or a card cannot be shown like this."}})
def edit_dashboard(dashboard_id: UUID, body: DashboardUpdate, dashboards: DashboardsDep,
                   entry: ActivityDep) -> DashboardView:
    """Save changes: another name, how cards look, cards to remove. All of them are stored, or none.

    A changed chart is drawn from the rows its card already has. The analysis does not change.
    """
    title = None if body.title is None else _title(body.title)
    entry.add(new_name=title, changed_results=len(body.cards) or None, removed_results=len(body.remove) or None)
    with _http_errors():
        return dashboards.edit(dashboard_id, title=title, cards=body.cards, remove=body.remove)


@router.delete("/{dashboard_id}", status_code=status.HTTP_204_NO_CONTENT, **CHANGE)
def delete_dashboard(dashboard_id: UUID, dashboards: DashboardsDep) -> Response:
    """Remove a dashboard from the list (hidden, not erased). The analyses behind its cards stay."""
    with _http_errors():
        dashboards.hide(dashboard_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{dashboard_id}/cards", response_model=DashboardCardAdded, status_code=status.HTTP_201_CREATED, **ADD)
def add_card(dashboard_id: UUID, body: DashboardCardCreate, dashboards: DashboardsDep,
             entry: ActivityDep) -> DashboardCardAdded:
    """Add a chart or a key number of a finished run, from any data source.

    The browser names the result; its numbers, rows and SQL are copied from the recorded run.
    """
    with _http_errors():
        card = dashboards.add_card(dashboard_id, body.run_id, chart=body.chart, metric=body.metric,
                                   period=body.period)
    entry.add(result=body.chart.title if body.chart else body.metric)
    return DashboardCardAdded(id=card.id)


@router.delete("/{dashboard_id}/cards/{card_id}", status_code=status.HTTP_204_NO_CONTENT, **CHANGE)
def remove_card(dashboard_id: UUID, card_id: UUID, dashboards: DashboardsDep, entry: ActivityDep) -> Response:
    """Take a card off the dashboard. The analysis keeps its result."""
    with _http_errors():
        entry.add(result=next((_result(card) for card in dashboards.view(dashboard_id).cards if card.id == card_id), None))
        dashboards.remove_card(dashboard_id, card_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{dashboard_id}/refresh", response_model=DashboardView, **FORCE)
def refresh_dashboard(dashboard_id: UUID, dashboards: DashboardsDep, refresher: DashboardRefresherDep,
                      filters: DashboardFiltersDep, entry: ActivityDep, force: bool = False) -> DashboardView:
    """Run the stored queries again for the newest data, with their dates moved. No AI.

    Only cards that are due, at most once in 12 hours. force=true: all of them now; needs the
    role Member. A card that cannot be refreshed keeps its numbers and says why (refresh_error).
    """
    with _http_errors():
        refresher.refresh(dashboard_id, force=force)
        if force:
            filters.forget()
        else:
            entry.skip()  # the page asks for it by itself; that somebody opened it is recorded
        return dashboards.view(dashboard_id)


@router.post("/{dashboard_id}/insights", response_model=DashboardInsights, **FORCE)
def write_insights(dashboard_id: UUID, dashboards: DashboardsDep, refresher: DashboardRefresherDep,
                   entry: ActivityDep, force: bool = False) -> DashboardInsights:
    """Write about the cards whose numbers or brief changed: one LLM call, at most once in 12 hours.

    force=true: now; needs the role Member. When nothing changed, there is no call.
    """
    with _http_errors():
        error = refresher.write_insights(dashboard_id, force=force)
        if force:
            entry.add(change="insights written", problem=error)
        else:
            entry.skip()
        return DashboardInsights(dashboard=dashboards.view(dashboard_id), error=error)


@router.get("/{dashboard_id}/filters", response_model=FilterOptions, responses=NOT_FOUND)
def get_filter_options(dashboard_id: UUID, filters: DashboardFiltersDep) -> FilterOptions:
    """The fields of the data sources behind the cards, their values, and which cards each of them fits."""
    with _http_errors():
        return filters.options(dashboard_id)


@router.post("/{dashboard_id}/filtered", response_model=DashboardView, responses=NOT_FOUND)
def get_filtered(dashboard_id: UUID, body: ActiveFilters, filters: DashboardFiltersDep,
                 entry: ActivityDep) -> DashboardView:
    """The dashboard with these filters in place of the saved ones. Nothing is stored; no AI.

    Every card says what the filters did to it (`filtered`): a filter that does not fit a card
    leaves it as it is and is listed under `skipped`, with the reason.
    """
    entry.add(filters=_filters(body.filters, *body.cards.values()), clicked=body.click.value if body.click else None)
    with _http_errors():
        return filters.view(dashboard_id, body)


@router.put("/{dashboard_id}/filters", response_model=DashboardView, **CHANGE)
def save_filters(dashboard_id: UUID, body: DashboardFiltersSave, dashboards: DashboardsDep,
                 refresher: DashboardRefresherDep, entry: ActivityDep) -> DashboardView:
    """Keep these filters for everybody. The numbers of the cards are calculated and stored with them.

    From then on the daily refresh and the insights are about the filtered numbers.
    """
    entry.add(filters=_filters(body.filters, *body.cards.values()) or "none")
    with _http_errors():
        dashboards.save_filters(dashboard_id, body.filters, body.cards)
        refresher.refresh(dashboard_id, new_filters=True)
        return dashboards.view(dashboard_id)


@router.get("/{dashboard_id}/results", response_model=AvailableResults, responses=NOT_FOUND)
def list_results(dashboard_id: UUID, dashboards: DashboardsDep, analysis_id: UUID | None = None) -> AvailableResults:
    """What can be added: the charts and key numbers of finished analyses, of every data source.

    Without their rows. analysis_id: only the results of this analysis.
    """
    with _http_errors():
        return dashboards.results(dashboard_id, analysis_id)


PLAN = {
    "dependencies": CHANGE["dependencies"],
    "responses": {**CHANGE["responses"], 409: {"description": "The plan is not in a state that allows this."}},
}


@router.post("/{dashboard_id}/plan", response_model=DashboardPlan, status_code=status.HTTP_201_CREATED, **PLAN)
def plan_dashboard(dashboard_id: UUID, body: DashboardPlanCreate, settings: SettingsDep,
                   builder: DashboardBuilderDep, entry: ActivityDep) -> DashboardPlan:
    """Read a brief and propose the charts and numbers for it: from finished analyses, or as new ones.

    Nothing is added and nothing starts before POST .../plan/build. It replaces an earlier plan.
    When the AI does not answer, the plan has the status `failed` with the reason in `error`.
    """
    brief = check_text_length(body.brief, settings)
    entry.add(question=brief)
    with _http_errors():
        return builder.plan(dashboard_id, brief, name_it=body.name_it)


@router.get("/{dashboard_id}/plan", response_model=DashboardPlan | None, responses=NOT_FOUND)
def get_plan(dashboard_id: UUID, builder: DashboardBuilderDep) -> DashboardPlan | None:
    """The plan and how far each item is; null when there is none. Small enough to ask every few seconds."""
    with _http_errors():
        return builder.read(dashboard_id)


@router.post("/{dashboard_id}/plan/build", response_model=DashboardPlan, **PLAN)
def build_dashboard(dashboard_id: UUID, body: DashboardPlanAccept, builder: DashboardBuilderDep,
                    entry: ActivityDep) -> DashboardPlan:
    """Your yes to the plan. What exists is on the dashboard when this returns; new analyses run one after another.

    Each asks for the approval of its SQL (run_status awaiting_approval: POST /runs/{run_id}/approval).
    """
    with _http_errors():
        plan = builder.build(dashboard_id, body.items)
    chosen = [item for item in plan.items if item.id in body.items]
    entry.add(results=[item.title for item in chosen if item.kind == "existing"],
              started=[item.brief or item.title for item in chosen if item.kind == "new"])
    return plan


@router.post("/{dashboard_id}/plan/items/{item_id}/retry", response_model=DashboardPlan, **PLAN)
def retry_item(dashboard_id: UUID, item_id: int, builder: DashboardBuilderDep, entry: ActivityDep) -> DashboardPlan:
    """Try an item that failed again: a new run of its analysis, after those that wait."""
    with _http_errors():
        plan = builder.retry(dashboard_id, item_id)
    item = plan.item(item_id)
    entry.add(tried_again=item.brief or item.title if item else None)
    return plan


@router.delete("/{dashboard_id}/plan", status_code=status.HTTP_204_NO_CONTENT, **CHANGE)
def discard_plan(dashboard_id: UUID, builder: DashboardBuilderDep) -> Response:
    """Forget the plan. The analysis that runs for it is stopped; what is on the dashboard stays."""
    with _http_errors():
        builder.discard(dashboard_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{dashboard_id}/messages", response_model=MessageList, responses=NOT_FOUND)
def list_messages(dashboard_id: UUID, chat: DashboardChatDep) -> MessageList:
    """The chat of the dashboard, oldest first. Empty when nobody asked anything yet."""
    with _http_errors():
        return MessageList(items=chat.messages(dashboard_id))


@router.post("/{dashboard_id}/messages", response_model=MessageList, status_code=status.HTTP_201_CREATED,
             dependencies=CHANGE["dependencies"], responses={
                 **CHANGE["responses"], 409: {"description": "The dashboard is empty, or edit_of is not your newest question."}})
def post_message(dashboard_id: UUID, body: DashboardMessageCreate, settings: SettingsDep,
                 chat: DashboardChatDep, entry: ActivityDep) -> MessageList:
    """Ask about the dashboard. Returns your message and the answer (both recorded).

    The answer's kind says what happened: answer, clarification, offer (this needs a new
    analysis: POST .../messages/{id}/accept starts it), new_analysis (you said yes to an
    offer: details.analysis_id is the analysis) or error. details.sources: the cards and
    analyses an answer rests on. One LLM call, a few seconds.
    """
    text = check_message(body.text, settings)
    entry.add(question=text)
    with _http_errors():
        return answered(entry, chat.ask(dashboard_id, text, body.edit_of, body.filters))


@router.post("/{dashboard_id}/messages/{message_id}/accept", response_model=MessageList,
             status_code=status.HTTP_201_CREATED, dependencies=CHANGE["dependencies"], responses={
                 **CHANGE["responses"], 409: {"description": "The offer is not open any more, or its data was removed."}})
def accept_offer(dashboard_id: UUID, message_id: int, chat: DashboardChatDep, entry: ActivityDep) -> MessageList:
    """Start the analysis an offer proposed (the "Start new analysis" button). No LLM call.

    Returns your yes and the answer; the new analysis is at /analyses/{details.analysis_id}
    and asks for the approval of its plan as usual.
    """
    with _http_errors():
        return answered(entry, chat.accept_offer(dashboard_id, message_id))


@router.post("/{dashboard_id}/messages/{message_id}/retry", response_model=MessageList,
             status_code=status.HTTP_201_CREATED, dependencies=CHANGE["dependencies"], responses={
                 **CHANGE["responses"], 409: {"description": "The message is not the newest error."}})
def retry_message(dashboard_id: UUID, message_id: int, chat: DashboardChatDep, entry: ActivityDep,
                  body: DashboardMessageRetry | None = None) -> MessageList:
    """Answer the question behind an error message again. Only the new answer is returned."""
    with _http_errors():
        return answered(entry, [chat.retry(dashboard_id, message_id, body.filters if body else None)])


def _title(text: str) -> str:
    title = " ".join(text.split())
    if not title:
        raise HTTPException(status_code=422, detail="The name is empty.")
    return title


def _result(card: DashboardCardView) -> str:
    """The name of a card, for the activity log."""
    return card.chart.title if card.chart else card.metric.description or card.metric.name if card.metric else ""


def _filters(*all_filters: Filters) -> list[str]:
    """Filters in words, for the activity log: "branch: North, South"."""
    words = []
    for filters in all_filters:
        words += [f"{field.field}: {', '.join(field.values)}" for field in filters.fields]
        if day := filters.date:
            words.append(f"period: {day.preset}" if day.preset else f"period: last {day.last} {day.unit}s" if day.last
                         else f"period: {day.start or 'the start'} to {day.end or 'today'}")
    return words


@contextmanager
def _http_errors() -> Iterator[None]:
    """RunNotFoundError becomes a 404 in errors.py, like everywhere."""
    try:
        yield
    except DashboardNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except (DashboardCardExistsError, DashboardFullError, ReportNotAvailableError, DashboardEmptyError,
            PlanNotPossibleError, EditNotPossibleError, OfferNotOpenError, RetryNotPossibleError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except (CardNotPossibleError, ReportEditError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
