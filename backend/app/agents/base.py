"""What every agent provides to the workflow graph."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig

from app.models.agent_outputs import AgentResult
from app.models.enums import NodeId

from .context import AgentContext
from .state import WorkflowState

#: Runs the agent: returns a state update that holds its AgentResult under its node id.
AgentRun = Callable[[WorkflowState, AgentContext, RunnableConfig], dict[str, Any]]


@dataclass(frozen=True)
class Agent:
    node_id: NodeId
    run: AgentRun
    #: The output model, used to build a failed result when the agent crashes.
    output_model: type[AgentResult]
    #: What the agent receives, recorded as the step input (run history, UI details panel).
    step_input: Callable[[WorkflowState], dict[str, Any]]
