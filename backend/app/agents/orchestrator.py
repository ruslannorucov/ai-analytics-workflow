"""Orchestrator Agent: understands the question and plans the analysis.

Input:  the user's question, the approved schema (views + column descriptions), the
        business context of the dataset (rules, metric definitions, dimensions) and
        the period the data covers, read from the database.
Output: OrchestratorOutput with an AnalysisPlan, or a failed result when the
        question cannot be answered with the available data.

The plan tells the other agents what to do: the SQL & Data Analysis Agent gets the
sql_analysis steps, the Insight Agent the objective and assumptions. In this first
version the order of the agents is fixed by the workflow definition; the plan
decides the content of their work, not the route.
"""

from langchain_core.runnables import RunnableConfig
from pydantic import BaseModel, ConfigDict, Field

from app.datasets import describe_coverage
from app.datasource import DataSourceError
from app.models.agent_outputs import AgentStatus, AnalysisPlan, NextAction, OrchestratorOutput
from app.models.enums import NodeId

from .base import Agent
from .context import AgentContext
from .language import ANSWER_IN_QUESTION_LANGUAGE
from .state import WorkflowState

NODE = NodeId.ORCHESTRATOR


class OrchestratorDecision(BaseModel):
    """What the LLM returns: can the question be answered, and if so, the plan."""

    model_config = ConfigDict(extra="forbid")

    answerable: bool = Field(description="True when the approved views contain the data needed to answer.")
    reason: str = Field(min_length=1, max_length=400, description="One sentence: why it is (not) answerable.")
    plan: AnalysisPlan | None = Field(default=None, description="The analysis plan. Required when answerable.")


SYSTEM_PROMPT = """\
You are the Orchestrator Agent of an AI analytics platform. You turn a business
question into a short analysis plan for two other agents:

- sql_analysis: writes read-only SQL over the approved views listed below, runs it
  and computes metrics with Pandas. It can only read these views.
- insight: interprets the results, separates verified findings from hypotheses and
  writes the business answer. It cannot query data.

Rules for the plan:
- 2 to 4 steps. First the sql_analysis steps, then exactly one insight step that
  depends on them.
- Each sql_analysis task names the metric, the grouping (e.g. by month, by branch)
  and the filter it needs. Prefer a few aggregated results over raw rows.
- When the business context defines a metric the question asks about, name that
  metric in the task so its definition is used.
- required_views: only names from the list below, without the schema prefix.
- Relative dates ("last three months", "this year") refer to the data, not to
  today's date: the data period below (or the view descriptions) says which period
  the data covers and which months are incomplete. Never count an incomplete month: if the data ends with
  incomplete months, "the last three months" are the three complete months before
  them. Write the exact months you chose in assumptions.
- relationship_checks: fill only when the question asks whether two measures are
  related ("is X related to Y", "does X affect Y", "why do some categories get worse
  reviews"). Name both measures and what they are compared across. Leave it empty
  for a distribution, a total, a ranking or a trend: then no correlation is computed.
- If the approved views cannot answer the question, set answerable to false,
  explain why in reason and leave plan empty.
""" + ANSWER_IN_QUESTION_LANGUAGE


def run(state: WorkflowState, ctx: AgentContext, config: RunnableConfig) -> dict:
    schema = ctx.data_source.get_schema()
    name = f" of {ctx.dataset.name}" if ctx.dataset else ""
    ctx.log(NODE, f"Planning with {len(schema.tables)} approved views{name}")
    prompt = [f"Approved data:\n{schema.to_prompt()}"]
    if ctx.dataset:
        prompt.append(f"Business context:\n{ctx.dataset.to_prompt(with_examples=False)}")
    period = _data_period(ctx)
    if period:
        prompt.append(f"Data period: {period}")
    prompt.append(f"Question: {state['question']}")
    decision = ctx.llm.structured(NODE, OrchestratorDecision, system=SYSTEM_PROMPT, user="\n\n".join(prompt))

    if not decision.answerable or decision.plan is None:
        reason = decision.reason or "The question cannot be answered with the approved data."
        ctx.log(NODE, f"Question cannot be answered: {reason}", level="warning")
        return {NODE: OrchestratorOutput(
            status=AgentStatus.FAILED,
            summary="The question cannot be answered with the approved data.",
            error=reason,
            next_action=NextAction.STOP,
        )}

    plan = decision.plan
    known = set(schema.table_names)
    unknown = [view for view in plan.required_views if view not in known]
    if unknown:
        # The plan is only guidance: the SQL guard enforces the allowlist anyway.
        ctx.log(NODE, f"Ignoring unknown views in the plan: {', '.join(unknown)}", level="warning")
        plan = plan.model_copy(update={"required_views": [v for v in plan.required_views if v in known]})

    ctx.log(NODE, f"Plan ready: {len(plan.steps)} steps", steps=[step.task for step in plan.steps])
    return {NODE: OrchestratorOutput(
        status=AgentStatus.COMPLETED,
        summary=_clip(f"Plan with {len(plan.steps)} steps: {plan.objective}"),
        next_action=NextAction.CONTINUE,
        payload=plan,
    )}


def _data_period(ctx: AgentContext) -> str | None:
    """Which days the data covers, read now: a dataset that grows every day moves "last month"."""
    sql = ctx.dataset.coverage_sql() if ctx.dataset else None
    if sql is None:
        return None
    try:
        result = ctx.data_source.execute_query(sql)  # a fixed template query, through the SQL guard
    except DataSourceError as exc:
        ctx.log(NODE, f"Could not read the data period, planning without it: {exc}", level="warning")
        return None
    period = describe_coverage(*result.rows[0]) if result.rows else None
    if period:
        ctx.log(NODE, period)
    return period


def _clip(text: str, limit: int = 500) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


ORCHESTRATOR_AGENT = Agent(
    node_id=NODE,
    run=run,
    output_model=OrchestratorOutput,
    step_input=lambda state: {"question": state["question"], "dataset": state.get("dataset")},
)
