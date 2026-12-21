"""The AI agents of the workflow.

Each agent is a function of the shared WorkflowState that returns its typed
AgentResult (app/models/agent_outputs.py). Agents get their tools (LLM, Data
Source, activity log) from AgentContext and never import FastAPI, the run
history or a database driver: they can be tested with a fake LLM, and the same
agents run from the terminal, the API or a test.

    Excel             excel.py          uploaded file -> FileProfile (code only; file analyses only)
    Orchestrator      orchestrator.py   question -> AnalysisPlan
    SQL & Data        sql_analysis.py   plan -> SQL (human approval) -> results + Pandas metrics
    Data Quality      data_quality.py   results + dataset checks -> QualityReport (code only, no LLM)
    Insight           insight.py        results + quality report -> InsightReport
"""

from .base import Agent
from .context import ActivityLog, AgentContext
from .data_quality import DATA_QUALITY_AGENT
from .excel import EXCEL_AGENT
from .insight import INSIGHT_AGENT
from .orchestrator import ORCHESTRATOR_AGENT
from .sql_analysis import SQL_ANALYSIS_AGENT
from .state import ApprovalDecision, WorkflowState

#: Every agent, by the workflow node it implements.
AGENTS: dict[str, Agent] = {
    agent.node_id: agent
    for agent in (EXCEL_AGENT, ORCHESTRATOR_AGENT, SQL_ANALYSIS_AGENT, DATA_QUALITY_AGENT, INSIGHT_AGENT)
}

__all__ = ["AGENTS", "ActivityLog", "Agent", "AgentContext", "ApprovalDecision", "WorkflowState"]
