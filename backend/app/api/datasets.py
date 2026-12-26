"""GET /datasets: the datasets a question can be asked about, for the dataset picker.

Read from the templates only (no database call), so the list loads even when a
database is down; GET /health says whether each dataset can be reached.

GET /datasets/personal-data (owners): which columns are hidden, and which look like personal data
and nobody decided about them (app/personal_data.py).
"""

from fastapi import APIRouter, Depends

from .deps import DatasetsDep, PersonalDataDep, require_owner
from .schemas import DatasetList, DatasetSummary, PersonalDataList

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


@router.get("/personal-data", response_model=PersonalDataList, dependencies=[Depends(require_owner)],
            responses={403: {"description": "Only owners."}})
def get_personal_data(check: PersonalDataDep) -> PersonalDataList:
    """Names of columns and reasons, never values. Checked at most once an hour."""
    return PersonalDataList(items=check.result())
