"""The teams: who shares work with whom, and with which data. Only owners reach these routes (main.py).

Who is in a team is a property of the person: PATCH /users/{id} with team_id.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, status

from app.teams import Team, TeamExistsError, TeamNotFoundError, every_team

from .deps import ActivityDep, DatasetsDep, TeamsDep
from .schemas import DatasetName, TeamInput, TeamList

router = APIRouter(prefix="/teams", tags=["teams"])

EXISTS = {409: {"description": "Another team has this name."}}


@router.get("", response_model=TeamList)
def list_teams(teams: TeamsDep, datasets: DatasetsDep) -> TeamList:
    """Every team, the first one first, and the data sources that can be given to them."""
    with every_team():
        names = [DatasetName(id=template.id, name=template.name) for template in datasets.templates]
    return TeamList(items=teams.all(), datasets=names)


@router.post("", response_model=Team, status_code=status.HTTP_201_CREATED, responses=EXISTS)
def create_team(body: TeamInput, teams: TeamsDep, datasets: DatasetsDep, entry: ActivityDep) -> Team:
    _check_datasets(body.datasets, datasets, ())
    try:
        team = teams.create(body.name, body.datasets)
    except TeamExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    entry.about("team", team.id)
    entry.add(data_sources=_in_words(team.datasets))
    return team


@router.put("/{team_id}", response_model=Team, responses={404: {"description": "No such team."}, **EXISTS})
def change_team(team_id: UUID, body: TeamInput, teams: TeamsDep, datasets: DatasetsDep, entry: ActivityDep) -> Team:
    """Another name or other data sources. Results from a data source it loses stay readable; new ones are refused."""
    try:
        before = teams.get(team_id)
        _check_datasets(body.datasets, datasets, before.datasets or ())
        team = teams.update(team_id, body.name, body.datasets)
    except TeamNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    except TeamExistsError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    entry.about("team", team.id)
    if before.name != team.name:
        entry.add(name=f"{before.name} → {team.name}")
    if before.datasets != team.datasets:
        entry.add(data_sources=f"{_in_words(before.datasets)} → {_in_words(team.datasets)}")
    return team


def _check_datasets(wanted: list[str] | None, datasets: DatasetsDep, kept: tuple[str, ...] | list[str]) -> None:
    """kept: what the team has already; a data source that this server does not offer today may stay on its list."""
    with every_team():
        unknown = set(wanted or ()) - set(datasets.ids) - set(kept)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown data source: {', '.join(sorted(unknown))}.")


def _in_words(datasets: list[str] | None) -> str:
    return "all" if datasets is None else ", ".join(datasets) or "none"
