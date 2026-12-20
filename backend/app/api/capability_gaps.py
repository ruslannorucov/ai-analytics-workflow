"""GET /capability-gaps: the "I can't do this" log.

Every part of a question the platform could not answer (a missing capability,
missing data, or something it is not allowed to do) is stored by the workflow.
The list is the product backlog that real questions write: which agents and
tools to build next. Gaps of runs removed from the history are left out.
"""

from fastapi import APIRouter, Query

from .deps import RunRepositoryDep
from .schemas import CapabilityGapList

router = APIRouter(prefix="/capability-gaps", tags=["capability gaps"])


@router.get("", response_model=CapabilityGapList)
def list_capability_gaps(
    runs: RunRepositoryDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> CapabilityGapList:
    """Most recent first, with the question and dataset of the run each came from."""
    return CapabilityGapList(items=runs.list_capability_gaps(limit=limit, offset=offset), limit=limit, offset=offset)
