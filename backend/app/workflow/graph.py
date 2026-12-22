"""Build the LangGraph workflow from the workflow definition (definition.py).

One graph node per WorkflowNode, one edge per WorkflowEdge: the graph that runs
and the picture GET /workflow sends to the UI come from the same definition and
cannot drift apart.

Every agent is wrapped in the same way (_agent_node):
    record node_started -> run the agent -> record node_completed / node_failed
    -> record data_passed when the output moves on to the next node
An agent that raises becomes a failed AgentResult, so one broken agent ends the
run cleanly instead of crashing it. Before each node the graph looks at the run's
cancel token: a stopped run raises RunCancelledError, which leaves the graph.

Routing (M1): the Orchestrator's result carries a route, the agents of this run
in order, computed by code from the plan. After each node a router reads the
agent's next_action: "continue" follows the edge to the next node of the route,
anything else ends the run. Nodes outside the route are recorded as skipped as
soon as the route is known; nodes the run never reached are recorded as skipped
when it ends (recorder.run_finished). No LLM call decides a step: the plan does.
"""

import logging
from dataclasses import dataclass

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from app.agents import AGENTS, Agent, AgentContext, WorkflowState
from app.agents.state import dump
from app.cancellation import RunCancelledError
from app.datasource import DataSourceConnectionError, DataSourceError
from app.llm import LlmError
from app.models.agent_outputs import AgentResult, AgentStatus, NextAction
from app.models.enums import NodeId, StepStatus
from app.public_errors import internal_error

from .definition import WORKFLOW, WorkflowDefinition, WorkflowEdge
from .recorder import RunRecorder

logger = logging.getLogger(__name__)

SKIPPED_BY_PLAN = "Not needed for this question: the plan does not use this agent."
SKIPPED_NO_FILE = "Not needed: this analysis reads a database, not an uploaded file."


@dataclass(kw_only=True)
class WorkflowContext(AgentContext):
    """AgentContext plus the recorder, which only the graph uses."""

    recorder: RunRecorder


def build_workflow_graph(
    checkpointer: BaseCheckpointSaver,
    definition: WorkflowDefinition = WORKFLOW,
    agents: dict[str, Agent] = AGENTS,
) -> CompiledStateGraph:
    node_ids = {node.id for node in definition.nodes}
    if node_ids != set(agents):
        raise ValueError(f"agents {sorted(agents)} do not match the workflow nodes {sorted(node_ids)}")

    builder = StateGraph(WorkflowState, context_schema=WorkflowContext)
    for node in definition.nodes:
        outgoing = [edge for edge in definition.edges if edge.source == node.id]
        builder.add_node(node.id.value, _agent_node(agents[node.id], outgoing, definition))
        targets = [edge.target.value for edge in outgoing] + [END]
        builder.add_conditional_edges(node.id.value, _router(node.id.value, outgoing), targets)
    # An uploaded file starts with the Excel Agent; a database with the Orchestrator.
    starts = [node.value for node in definition.start_nodes]
    builder.add_conditional_edges(START, _start(definition), starts)
    # The checkpointer saves the state after every node: it is what lets a run
    # pause at interrupt() and continue later with Command(resume=...).
    return builder.compile(checkpointer=checkpointer)


def next_edge(node_id: str, outgoing: list[WorkflowEdge], state: dict) -> WorkflowEdge | None:
    """The edge a run follows after `node_id`, or None when the run ends there."""
    result = state.get(node_id)
    if result is None or result.next_action is not NextAction.CONTINUE:
        return None
    route = state.get("route")
    if not route:  # a run planned before routes existed (its checkpoint has none)
        return outgoing[0] if len(outgoing) == 1 else None
    if node_id not in route or route.index(node_id) == len(route) - 1:
        return None
    target = route[route.index(node_id) + 1]
    return next((edge for edge in outgoing if edge.target.value == target), None)


def check_route(route: list[str], definition: WorkflowDefinition) -> None:
    """A route must start at a start node and follow edges of the definition."""
    starts = [node.value for node in definition.start_nodes]
    if not route or route[0] not in starts:
        raise ValueError(f"route {route} does not start at one of {', '.join(starts)}")
    edges = {(edge.source.value, edge.target.value) for edge in definition.edges}
    for source, target in zip(route, route[1:]):
        if (source, target) not in edges:
            raise ValueError(f"route {route}: there is no edge from {source} to {target}")


def _agent_node(agent: Agent, outgoing: list[WorkflowEdge], definition: WorkflowDefinition):
    node_id = agent.node_id.value

    def node(state: WorkflowState, runtime: Runtime[WorkflowContext], config: RunnableConfig) -> dict:
        ctx = runtime.context
        ctx.cancel.check()
        ctx.recorder.node_started(node_id, dump(agent.step_input(state)))
        try:
            update = agent.run(state, ctx, config)
            result: AgentResult = update[node_id]
        except (GraphBubbleUp, RunCancelledError):
            raise  # interrupt(): the run pauses here; or a person stopped it. Not an error
        except Exception as exc:
            result = agent.output_model(
                status=AgentStatus.FAILED,
                summary=f"{node_id} failed.",
                error=public_error(node_id, exc),
                next_action=NextAction.STOP,
            )
            update = {node_id: result}

        if update.get("route"):
            try:
                check_route(update["route"], definition)
            except ValueError as exc:
                result = agent.output_model(status=AgentStatus.FAILED, summary=f"{node_id} failed.",
                                            error=public_error(node_id, exc), next_action=NextAction.STOP)
                update = {node_id: result}

        rejected = update.get("sql_rejected") or update.get("plan_rejected")
        status = StepStatus.REJECTED if rejected else StepStatus(result.status.value)
        ctx.recorder.node_finished(node_id, result, status, ctx.llm.usage_for(node_id))
        if getattr(result, "capability_gaps", None):
            ctx.recorder.capability_gaps(node_id, result.capability_gaps)
        if update.get("route"):
            record_skipped(ctx.recorder, update["route"], definition)
        edge = next_edge(node_id, outgoing, {**state, **update})
        if edge is not None:
            ctx.recorder.data_passed(edge, result)
        return update

    node.__name__ = node_id
    return node


def record_skipped(recorder: RunRecorder, route: list[str], definition: WorkflowDefinition) -> None:
    """The nodes outside the route of a run are skipped."""
    for node in definition.nodes:
        if node.id.value not in route:
            recorder.node_skipped(node.id.value, SKIPPED_NO_FILE if node.id is NodeId.EXCEL else SKIPPED_BY_PLAN)


def _start(definition: WorkflowDefinition):
    def start(state: WorkflowState) -> str:
        first = NodeId.EXCEL if state.get("file") else NodeId.ORCHESTRATOR
        return first.value if first in definition.start_nodes else definition.start_nodes[-1].value

    return start


def _router(node_id: str, outgoing: list[WorkflowEdge]):
    def route(state: WorkflowState) -> str:
        edge = next_edge(node_id, outgoing, state)
        return edge.target.value if edge else END

    return route


def public_error(node_id: str, exc: Exception) -> str:
    """The error of a failed agent as users see it (see app/public_errors.py).

    LLM layer errors and query errors are written for users; a lost database
    connection or an unexpected crash is logged with a reference instead.
    """
    if isinstance(exc, DataSourceConnectionError):
        return internal_error(logger, "The analytics database is not reachable", exc,
                              log_message=f"Agent {node_id}: analytics database not reachable")
    if isinstance(exc, (LlmError, DataSourceError)):
        return " ".join(str(exc).split())[:500]
    return internal_error(logger, "The agent stopped because of an internal error", exc,
                          log_message=f"Agent {node_id} crashed")
