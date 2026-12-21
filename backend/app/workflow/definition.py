"""The workflow graph, defined once.

GET /workflow serves this definition so the React Flow UI can draw the nodes and
edges (Phase 6). The LangGraph graph is built from the same definition in Phase 4,
so the picture in the browser and the graph that really runs cannot drift apart.

This module describes only the structure. Node states (running, completed, ...)
never come from here: they come from real execution events (Phase 5).

M1: the edges are the paths a run may take. A run about an uploaded file starts
at the Excel Agent, any other run at the Orchestrator (start_nodes). Which path a run really takes is
decided by its plan (the Orchestrator's route, computed by code from the plan):
after each node the graph follows the edge to the next node of the route, and
the nodes outside the route are reported as skipped.
"""

from typing import Literal

from pydantic import BaseModel

from app.models.enums import NodeId


class HumanCheckpoint(BaseModel):
    """A point inside a node where the run pauses for a person (roadmap addition A).

    It is not a LangGraph node of its own: the agent calls interrupt() inside its
    node. The UI draws it next to that node; its state comes from the
    awaiting_approval and approval_received events of the node.
    """

    id: str
    label: str
    description: str


class WorkflowNode(BaseModel):
    id: NodeId
    label: str
    kind: Literal["agent"]
    description: str
    output_model: str  # name of the payload model this node produces (see app/models/agent_outputs.py)
    checkpoint: HumanCheckpoint | None = None
    #: The kind of dataset the node works for; None = every run. The UI leaves the node
    #: out of the picture of other runs (a database run has no Excel step to show).
    only_for: Literal["database", "file"] | None = None


class WorkflowEdge(BaseModel):
    id: str
    source: NodeId
    target: NodeId
    label: str  # what travels along the edge


class WorkflowDefinition(BaseModel):
    id: str
    name: str
    version: int
    entry_node: NodeId  # the first node of the picture
    #: Nodes a run may start at: the Excel Agent for an uploaded file, else the Orchestrator.
    start_nodes: list[NodeId]
    nodes: list[WorkflowNode]
    edges: list[WorkflowEdge]

    def node(self, node_id: NodeId) -> WorkflowNode:
        return next(node for node in self.nodes if node.id == node_id)


WORKFLOW = WorkflowDefinition(
    id="analytics",
    name="Analytical question workflow",
    version=4,
    entry_node=NodeId.EXCEL,
    start_nodes=[NodeId.EXCEL, NodeId.ORCHESTRATOR],
    nodes=[
        WorkflowNode(
            id=NodeId.EXCEL,
            label="Excel Agent",
            kind="agent",
            description="Opens an uploaded Excel/CSV file with DuckDB and profiles its sheets; personal data was "
                        "masked at upload. Runs only when the analysis is about a file. Code only, no LLM.",
            output_model="FileProfile",
            only_for="file",
        ),
        WorkflowNode(
            id=NodeId.ORCHESTRATOR,
            label="Orchestrator Agent",
            kind="agent",
            description="Understands the question and creates the analysis plan.",
            output_model="AnalysisPlan",
            checkpoint=HumanCheckpoint(
                id="plan_review",
                label="Plan review",
                description="You approve the plan before any SQL is written, or ask for changes.",
            ),
        ),
        WorkflowNode(
            id=NodeId.SQL_ANALYSIS,
            label="SQL & Data Analysis Agent",
            kind="agent",
            description="Writes SQL, runs it through the Data Source Layer and analyses the results with Pandas.",
            output_model="SqlAnalysisResult",
            checkpoint=HumanCheckpoint(
                id="sql_review",
                label="SQL review",
                description="You approve the SQL before it runs, or reject it with feedback.",
            ),
        ),
        WorkflowNode(
            id=NodeId.DATA_QUALITY,
            label="Data Quality Agent",
            kind="agent",
            description="Checks the data behind the answer: completeness, duplicates, invalid values, gaps, "
                        "freshness. Code only, no LLM.",
            output_model="QualityReport",
        ),
        WorkflowNode(
            id=NodeId.INSIGHT,
            label="Insight Agent",
            kind="agent",
            description="Interprets the results, separates verified findings from hypotheses and writes the answer.",
            output_model="InsightReport",
        ),
    ],
    edges=[
        WorkflowEdge(
            id="excel-orchestrator",
            source=NodeId.EXCEL,
            target=NodeId.ORCHESTRATOR,
            label="File profile",
        ),
        WorkflowEdge(
            id="orchestrator-sql_analysis",
            source=NodeId.ORCHESTRATOR,
            target=NodeId.SQL_ANALYSIS,
            label="Analysis plan",
        ),
        WorkflowEdge(
            id="sql_analysis-data_quality",
            source=NodeId.SQL_ANALYSIS,
            target=NodeId.DATA_QUALITY,
            label="Query results",
        ),
        WorkflowEdge(
            id="data_quality-insight",
            source=NodeId.DATA_QUALITY,
            target=NodeId.INSIGHT,
            label="Results and quality report",
        ),
    ],
)
