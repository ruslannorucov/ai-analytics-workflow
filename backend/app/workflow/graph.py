"""Build the LangGraph workflow from the workflow definition (definition.py).

One graph node per WorkflowNode, one edge per WorkflowEdge: the graph that runs
and the picture GET /workflow sends to the UI come from the same definition and
cannot drift apart.

Every agent is wrapped in the same way (_agent_node):
    record node_started -> run the agent -> record node_completed / node_failed
    -> record data_passed when the output moves on to the next node
An agent that raises becomes a failed AgentResult, so one broken agent ends the
run cleanly instead of crashing it. After each node a router reads the agent's
next_action: "continue" follows the edge, anything else ends the run.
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
from app.datasource import DataSourceConnectionError, DataSourceError
from app.llm import LlmError
from app.models.agent_outputs import AgentResult, AgentStatus, NextAction
from app.models.enums import StepStatus
from app.public_errors import internal_error

from .definition import WORKFLOW, WorkflowDefinition, WorkflowEdge
from .recorder import RunRecorder

logger = logging.getLogger(__name__)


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
        if len(outgoing) > 1:
            raise NotImplementedError(f"{node.id} has several outgoing edges; branching is not supported yet")
        edge = outgoing[0] if outgoing else None
        builder.add_node(node.id.value, _agent_node(agents[node.id], edge))
        targets = [edge.target.value, END] if edge else [END]
        builder.add_conditional_edges(node.id.value, _router(node.id.value, edge), targets)
    builder.add_edge(START, definition.entry_node.value)
    # The checkpointer saves the state after every node: it is what lets a run
    # pause at interrupt() and continue later with Command(resume=...).
    return builder.compile(checkpointer=checkpointer)


def _agent_node(agent: Agent, edge: WorkflowEdge | None):
    node_id = agent.node_id.value

    def node(state: WorkflowState, runtime: Runtime[WorkflowContext], config: RunnableConfig) -> dict:
        ctx = runtime.context
        ctx.recorder.node_started(node_id, dump(agent.step_input(state)))
        try:
            update = agent.run(state, ctx, config)
            result: AgentResult = update[node_id]
        except GraphBubbleUp:
            raise  # interrupt(): the run pauses here; not an error
        except Exception as exc:
            result = agent.output_model(
                status=AgentStatus.FAILED,
                summary=f"{node_id} failed.",
                error=public_error(node_id, exc),
                next_action=NextAction.STOP,
            )
            update = {node_id: result}

        status = StepStatus.REJECTED if update.get("sql_rejected") else StepStatus(result.status.value)
        ctx.recorder.node_finished(node_id, result, status, ctx.llm.usage_for(node_id))
        if edge is not None and result.next_action is NextAction.CONTINUE:
            ctx.recorder.data_passed(edge, result)
        return update

    node.__name__ = node_id
    return node


def _router(node_id: str, edge: WorkflowEdge | None):
    def route(state: WorkflowState) -> str:
        result = state.get(node_id)
        if edge is not None and result is not None and result.next_action is NextAction.CONTINUE:
            return edge.target.value
        return END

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
