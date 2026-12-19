"""GET /workflow: the graph structure the UI draws (nodes and edges, no states)."""

from fastapi import APIRouter

from app.workflow import WORKFLOW, WorkflowDefinition

router = APIRouter(tags=["workflow"])


@router.get("/workflow", response_model=WorkflowDefinition)
def get_workflow() -> WorkflowDefinition:
    return WORKFLOW
