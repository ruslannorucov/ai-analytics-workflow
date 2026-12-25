"""GET /datasets: the datasets a question can be asked about, for the dataset picker.

Read from the templates only (no database call), so the list loads even when a
database is down; GET /health says whether each dataset can be reached.
"""

from fastapi import APIRouter

from .deps import DatasetsDep
from .schemas import DatasetList, DatasetSummary

router = APIRouter(prefix="/datasets", tags=["datasets"])


@router.get("", response_model=DatasetList)
def list_datasets(datasets: DatasetsDep) -> DatasetList:
    """The datasets in the server's order; `default` is used when a run names none.

    No items and no default: this server has only the files people upload (GET /uploads)."""
    return DatasetList(
        default=datasets.default_id,
        items=[
            DatasetSummary(id=t.id, name=t.name, description=t.description, domain=t.domain,
                           currency=t.currency, sample_questions=t.sample_questions)
            for t in datasets.templates
        ],
    )
