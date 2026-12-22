"""The plan of a dashboard from a brief: what the Dashboard Agent proposed, and how far each item is.

    proposed   the user reads the list and says which items they want
    building   the existing results are on the dashboard; the new analyses run one after another
    done       every analysis has ended; an item that failed can be tried again
    failed     the agent gave no plan (busy, out of quota): the brief is kept, to try again

Stored in app.dashboards.plan. How far a running analysis is comes from its run (read_plan).
"""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.history import RunRepository
from app.models.agent_outputs import ChartSpec
from app.models.enums import RunStatus

ChartWidth = Literal["wide", "half"]
ItemStatus = Literal["proposed", "left_out", "waiting", "running", "added", "failed"]


class PlanItem(BaseModel):
    """One thing the brief asks for: a result that exists, or a new analysis."""

    id: int
    kind: Literal["existing", "new"]
    title: str
    dataset: str
    dataset_name: str
    place: int = Field(description="Its place on the page, 1 first.")
    width: ChartWidth | None = None
    focus: str = Field(default="", description="What its daily insight should look at, when the brief says so.")
    # kind existing
    chart: ChartSpec | None = None
    metric: str | None = Field(default=None, description="The name of a key number.")
    period: str | None = Field(default=None, description="The days it covers and whether it is kept up to date.")
    # kind new
    brief: str | None = Field(default=None, description="The question of the new analysis.")
    # both; of a new analysis once it has started
    analysis_id: UUID | None = None
    analysis_title: str | None = None
    run_id: UUID | None = None
    status: ItemStatus = "proposed"
    note: str | None = Field(default=None, description="Why it failed, or what to check.")
    run_status: RunStatus | None = Field(default=None, description="Of a running analysis: where it is now.")


class DashboardPlan(BaseModel):
    brief: str
    status: Literal["proposed", "building", "done", "failed"]
    items: list[PlanItem] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list, description="What the brief asks for and no data source has.")
    older_results: bool = Field(default=False, description="There were more results than the agent could read.")
    error: str | None = Field(default=None, description="failed: why, for the user.")

    def item(self, item_id: int) -> PlanItem | None:
        return next((item for item in self.items if item.id == item_id), None)

    @property
    def running(self) -> PlanItem | None:
        return next((item for item in self.items if item.status == "running"), None)


def read_plan(stored: dict | None, repository: RunRepository) -> DashboardPlan | None:
    """The plan for the page, with the state of the analysis that runs now."""
    if stored is None:
        return None
    plan = DashboardPlan.model_validate(stored)
    if (item := plan.running) and item.run_id:
        # "Run it again" on the page of the analysis makes a newer run than the one that was started here.
        runs = [run for run in repository.list_analysis_runs(item.analysis_id) if run.trigger == "initial"]
        if runs:
            item.run_id, item.run_status = runs[-1].id, runs[-1].status
    return plan
