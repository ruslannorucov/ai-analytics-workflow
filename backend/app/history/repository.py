"""Run history storage (roadmap addition C): reads and writes the app schema.

Connects as app_writer (APP_DATABASE_URL), a role that can read and write only
app.runs, app.run_steps and app.run_events. It cannot see company data, and the
analytics_reader role the agents use cannot see this history.

Plain SQL through SQLAlchemy Core, like the Data Source Layer. Every method runs
in its own short transaction.

Life of a run (Phase 3 uses the first and the read methods; Phases 4-5 the rest):
    create_run -> start_run -> [start_step -> finish_step]* -> finish_run
    append_event at every step, so the UI can replay the run later.
"""

import datetime as dt
import json
import logging
import threading
from collections.abc import Collection, Iterator
from contextlib import AbstractContextManager, contextmanager
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from pydantic_core import to_jsonable_python
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import ArgumentError, DBAPIError, OperationalError, SQLAlchemyError

from app.llm.pricing import ModelPrice
from app.models.agent_outputs import UNANSWERABLE
from app.models.enums import FINAL_RUN_STATUSES, FINAL_STEP_STATUSES, RunStatus, StepStatus
from app.teams.scope import current_scope, every_team

from .models import (
    Analysis,
    AnalysisMessage,
    AnalysisSummary,
    CapabilityGapRecord,
    Dashboard,
    DashboardCard,
    DashboardRef,
    FinalReport,
    FinishedRun,
    ReportEdit,
    Run,
    RunEvent,
    RunOfAnalysis,
    RunOrigin,
    RunStep,
    Upload,
)

logger = logging.getLogger(__name__)

JsonInput = dict[str, Any] | BaseModel | None

_RUN_COLUMNS = """id, analysis_id, seq, trigger, question, model, dataset, status, created_at, started_at, finished_at, duration_ms,
    prompt_tokens, completion_tokens, total_tokens, cost_estimate_usd, final_result, error"""
_STEP_COLUMNS = """id, run_id, node_id, attempt, status, started_at, finished_at, duration_ms,
    prompt_tokens, completion_tokens, input, output, error"""
_ANALYSIS_COLUMNS = "id, title, brief, dataset, kind, created_at, dashboard, dashboard_day, for_dashboard_id, plan_approved"
_UPLOAD_COLUMNS = "id, name, filename, size_bytes, profile, data_bytes, created_at"
_EDIT_COLUMNS = "run_id, version, charts, source, created_at"
_FINAL_COLUMNS = "analysis_id, version, run_ids, content, source, model, created_at"
_DASHBOARD_COLUMNS = """d.id, d.title, d.created_at, d.updated_at, d.insights_at, d.filters, d.plan,
    (SELECT count(*) FROM app.dashboard_cards c WHERE c.dashboard_id = d.id) AS card_count"""
_CARD_COLUMNS = """c.id, c.dashboard_id, c.analysis_id, c.run_id, c.dataset, c.kind, c.content, c.edit, c.result, c.insight,
    c.data_at, c.position, c.place, c.width, c.created_at, CASE WHEN a.hidden_at IS NULL THEN a.title END AS analysis_title"""
_MESSAGE_COLUMNS = "id, analysis_id, seq, role, kind, content, run_id, details, model, total_tokens, created_at"
TITLE_LENGTH = 120
_EVENT_COLUMNS = "id, run_id, seq, event_type, node_id, payload, created_at"
# Milliseconds from started_at to now, for duration_ms.
_ELAPSED_MS = "GREATEST(0, round(extract(epoch FROM now() - started_at) * 1000))::integer"


class RunHistoryError(Exception):
    """Run history could not be read or written. Messages never contain passwords."""


class RunHistoryUnavailableError(RunHistoryError):
    """The run history database cannot be reached."""


class RunNotFoundError(RunHistoryError):
    """No run (or step) with that id, or it is already finished."""


class DashboardNotFoundError(RunHistoryError):
    """No dashboard (or card on it) with that id, or it was deleted."""


class DashboardCardExistsError(RunHistoryError):
    """The same result is already on the dashboard."""


class DashboardFullError(RunHistoryError):
    """The dashboard holds as many cards as a page can show."""


class ReportEditConflictError(RunHistoryError):
    """The report was edited since the version the change was based on (another tab or the chat)."""


class RunStillActiveError(RunHistoryError):
    """The run has not finished yet, so it cannot be removed from the history."""


class RunRepository:
    def __init__(self, url: str):
        try:
            parsed = make_url(url).set(drivername="postgresql+psycopg")
        except ArgumentError:
            raise RunHistoryError("The run history database URL is not a valid connection URL.") from None
        self._engine = create_engine(
            parsed,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={"connect_timeout": 10, "application_name": "ai-analytics-workflow-api"},
        )
        # .conn, .setting: the connection of an open together() block of this thread, and for which team it works
        self._shared = threading.local()

    def close(self) -> None:
        self._engine.dispose()

    def ping(self) -> None:
        """Raise RunHistoryError unless the app schema can be read."""
        with self._transaction() as conn:
            conn.execute(text("SELECT 1 FROM app.runs LIMIT 1"))

    # -- analyses ------------------------------------------------------------------

    def create_analysis(self, brief: str, model: str, dataset: str, *, title: str | None = None,
                        for_dashboard_id: UUID | None = None, plan_approved: bool = False) -> tuple[Analysis, Run]:
        """Record an analysis and its first run (seq 1, the brief as its question), in one transaction.

        for_dashboard_id: the dashboard its results are meant for. plan_approved: a person
        approved this brief already, so its runs ask only for the SQL.
        """
        with self._transaction() as conn:
            analysis = Analysis.model_validate(conn.execute(
                text(f"INSERT INTO app.analyses (title, brief, dataset, for_dashboard_id, plan_approved) "
                     f"VALUES (:title, :brief, :dataset, :for_dashboard, :approved) RETURNING {_ANALYSIS_COLUMNS}"),
                {"title": analysis_title(title or brief), "brief": brief, "dataset": dataset,
                 "for_dashboard": for_dashboard_id, "approved": plan_approved},
            ).one())
            run = self._insert_run(conn, analysis.id, 1, "initial", brief, model, dataset)
        logger.info("Analysis %s created with run %s (model %s, dataset %s)", analysis.id, run.id, model, dataset)
        return analysis, run

    def get_analysis(self, analysis_id: UUID, kind: str = "analysis") -> Analysis | None:
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_ANALYSIS_COLUMNS} FROM app.analyses "
                     "WHERE id = :id AND kind = :kind AND hidden_at IS NULL"),
                {"id": analysis_id, "kind": kind},
            ).one_or_none()
        return Analysis.model_validate(row) if row else None

    def get_dashboard_chat(self, dashboard_id: UUID) -> Analysis | None:
        """The chat of a dashboard; None when nobody asked anything yet."""
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_ANALYSIS_COLUMNS} FROM app.analyses "
                     "WHERE kind = 'dashboard' AND for_dashboard_id = :dashboard"),
                {"dashboard": dashboard_id},
            ).one_or_none()
        return Analysis.model_validate(row) if row else None

    def open_dashboard_chat(self, dashboard: Dashboard) -> Analysis:
        """The chat of a dashboard, created by its first question."""
        with self._transaction() as conn:
            conn.execute(
                text("INSERT INTO app.analyses (title, brief, kind, for_dashboard_id) "
                     "VALUES (:title, :brief, 'dashboard', :dashboard) "
                     "ON CONFLICT (for_dashboard_id) WHERE kind = 'dashboard' DO NOTHING"),
                {"title": dashboard.title, "brief": f"Chat of the dashboard {dashboard.title}",
                 "dashboard": dashboard.id},
            )
        return self.get_dashboard_chat(dashboard.id)

    def list_analyses(self, limit: int = 20, offset: int = 0) -> list[AnalysisSummary]:
        """Most recently active first, each with the status of its main result (see AnalysisSummary)."""
        # The Orchestrator said the data cannot answer it: recorded as failed, shown as "not possible".
        not_possible = """(r.status = 'failed' AND EXISTS (
            SELECT 1 FROM app.run_steps s WHERE s.run_id = r.id AND s.node_id = 'orchestrator'
              AND s.output ->> 'summary' = :unanswerable)) AS not_possible"""
        with self._transaction() as conn:
            rows = conn.execute(
                text(
                    f"""SELECT a.id, a.title, a.brief, a.dataset, a.kind, a.created_at, a.dashboard, a.dashboard_day,
                              a.for_dashboard_id, a.plan_approved,
                              shown.status, shown.not_possible, last.created_at AS updated_at, last.run_count,
                              CASE WHEN shown.status NOT IN ('completed', 'needs_review')
                                     OR last.status IN ('completed', 'needs_review') THEN NULL
                                   WHEN last.not_possible THEN 'not_possible' ELSE last.status END AS last_problem
                    FROM app.analyses a
                    JOIN LATERAL (
                        SELECT r.id, r.status, r.created_at, count(*) OVER () AS run_count, {not_possible}
                        FROM app.runs r WHERE r.analysis_id = a.id AND r.hidden_at IS NULL
                        ORDER BY r.seq DESC LIMIT 1
                    ) last ON true
                    JOIN LATERAL (
                        SELECT r.id, r.status, {not_possible}
                        FROM app.runs r WHERE r.analysis_id = a.id AND r.hidden_at IS NULL
                        ORDER BY {_not_final('r.status')} DESC, r.status IN ('completed', 'needs_review') DESC,
                                 r.trigger = 'initial' DESC, r.seq DESC LIMIT 1
                    ) shown ON true
                    WHERE a.hidden_at IS NULL AND a.kind = 'analysis'
                    ORDER BY last.created_at DESC, a.id LIMIT :limit OFFSET :offset"""
                ),
                {"limit": limit, "offset": offset, "unanswerable": UNANSWERABLE},
            ).all()
        return [AnalysisSummary.model_validate(row) for row in rows]

    def rename_analysis(self, analysis_id: UUID, title: str) -> Analysis:
        return self._update_analysis(analysis_id, title=title)

    def change_brief(self, analysis_id: UUID, brief: str, model: str) -> Run:
        """Give the analysis a new brief and record a run that plans from it. Earlier runs keep their question.

        The title follows the brief, unless the user gave the analysis a name of its own.
        """
        with self.together():
            analysis = self.get_analysis(analysis_id)
            if analysis is None:
                raise RunNotFoundError(f"Analysis {analysis_id} not found.")
            named = analysis.title != analysis_title(analysis.brief)
            self._update_analysis(analysis_id, title=analysis.title if named else analysis_title(brief), brief=brief)
            return self.create_run(brief, model, analysis_id=analysis_id, trigger="initial")

    def _update_analysis(self, analysis_id: UUID, *, title: str, brief: str | None = None) -> Analysis:
        with self._transaction() as conn:
            row = conn.execute(
                text("UPDATE app.analyses SET title = :title, brief = COALESCE(CAST(:brief AS text), brief), "
                     "plan_approved = plan_approved AND CAST(:brief AS text) IS NULL "
                     f"WHERE id = :id AND kind = 'analysis' AND hidden_at IS NULL RETURNING {_ANALYSIS_COLUMNS}"),
                {"id": analysis_id, "title": title, "brief": brief},
            ).one_or_none()
        if row is None:
            raise RunNotFoundError(f"Analysis {analysis_id} not found.")
        return Analysis.model_validate(row)

    def list_analysis_runs(self, analysis_id: UUID) -> list[Run]:
        """The visible runs of an analysis, in order (seq)."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_RUN_COLUMNS} FROM app.runs WHERE analysis_id = :id AND hidden_at IS NULL ORDER BY seq"),
                {"id": analysis_id},
            ).all()
        return [Run.model_validate(row) for row in rows]

    def hide_analysis(self, analysis_id: UUID) -> None:
        """Remove an analysis and its runs from the history (soft delete). Refused while a run is active."""
        with self._transaction() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM app.analyses WHERE id = :id AND kind = 'analysis' AND hidden_at IS NULL FOR UPDATE"),
                {"id": analysis_id},
            ).one_or_none()
            if exists is None:
                raise RunNotFoundError(f"Analysis {analysis_id} not found.")
            active = conn.execute(
                text(f"SELECT 1 FROM app.runs WHERE analysis_id = :id AND hidden_at IS NULL AND {_not_final('status')} "
                     "LIMIT 1"),
                {"id": analysis_id},
            ).one_or_none()
            if active is not None:
                raise RunStillActiveError(f"Analysis {analysis_id} has a run that has not finished yet.")
            conn.execute(text("UPDATE app.runs SET hidden_at = now() WHERE analysis_id = :id AND hidden_at IS NULL"),
                         {"id": analysis_id})
            conn.execute(text("UPDATE app.analyses SET hidden_at = now() WHERE id = :id"), {"id": analysis_id})

    # -- analysis chat -------------------------------------------------------------

    def add_message(
        self, analysis_id: UUID, role: str, kind: str, content: str, *, run_id: UUID | None = None,
        details: JsonInput = None, model: str | None = None, tokens: tuple[int, int] = (0, 0),
    ) -> AnalysisMessage:
        """Append a message to the chat of an analysis (the next seq)."""
        with self._transaction() as conn:
            exists = conn.execute(  # the lock makes seq unique when two messages arrive at once
                text("SELECT 1 FROM app.analyses WHERE id = :id AND hidden_at IS NULL FOR UPDATE"),
                {"id": analysis_id},
            ).one_or_none()
            if exists is None:
                raise RunNotFoundError(f"Analysis {analysis_id} not found.")
            row = conn.execute(
                text(
                    "INSERT INTO app.analysis_messages "
                    "(analysis_id, seq, role, kind, content, run_id, details, model, prompt_tokens, completion_tokens) "
                    "SELECT :analysis_id, COALESCE(max(seq), 0) + 1, :role, :kind, :content, :run_id, "
                    "CAST(:details AS jsonb), :model, :prompt_tokens, :completion_tokens "
                    f"FROM app.analysis_messages WHERE analysis_id = :analysis_id RETURNING {_MESSAGE_COLUMNS}"
                ),
                {"analysis_id": analysis_id, "role": role, "kind": kind, "content": content, "run_id": run_id,
                 "details": _json(details), "model": model, "prompt_tokens": tokens[0], "completion_tokens": tokens[1]},
            ).one()
        return AnalysisMessage.model_validate(row)

    def list_messages(self, analysis_id: UUID, limit: int = 200) -> list[AnalysisMessage]:
        """The chat of an analysis, oldest first (at most the last `limit` messages)."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_MESSAGE_COLUMNS} FROM ("
                    f"SELECT {_MESSAGE_COLUMNS} FROM app.analysis_messages WHERE analysis_id = :id "
                    "ORDER BY seq DESC LIMIT :limit) last ORDER BY seq"
                ),
                {"id": analysis_id, "limit": limit},
            ).all()
        return [AnalysisMessage.model_validate(row) for row in rows]

    # -- uploaded files -------------------------------------------------------------

    def create_upload(self, upload_id: str, name: str, filename: str, size_bytes: int, profile: dict,
                      data: bytes) -> Upload:
        with self._transaction() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO app.uploads (id, name, filename, size_bytes, profile, data) "
                    "VALUES (:id, :name, :filename, :size, CAST(:profile AS jsonb), :data) "
                    f"RETURNING {_UPLOAD_COLUMNS}"
                ),
                {"id": upload_id, "name": name, "filename": filename, "size": size_bytes,
                 "profile": _json(profile), "data": data},
            ).one()
        return Upload.model_validate(row)

    def get_upload(self, upload_id: str) -> Upload | None:
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_UPLOAD_COLUMNS} FROM app.uploads WHERE id = :id AND hidden_at IS NULL"),
                {"id": upload_id},
            ).one_or_none()
        return Upload.model_validate(row) if row else None

    def get_upload_data(self, upload_id: str) -> bytes | None:
        """The stored DuckDB file (compressed) of an upload."""
        with self._transaction() as conn:
            data = conn.execute(
                text("SELECT data FROM app.uploads WHERE id = :id AND hidden_at IS NULL"), {"id": upload_id}
            ).scalar_one_or_none()
        return bytes(data) if data is not None else None

    def list_uploads(self, limit: int = 50) -> list[Upload]:
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_UPLOAD_COLUMNS} FROM app.uploads WHERE hidden_at IS NULL "
                     "ORDER BY created_at DESC LIMIT :limit"),
                {"limit": limit},
            ).all()
        return [Upload.model_validate(row) for row in rows]

    def hide_upload(self, upload_id: str) -> None:
        """Remove an upload from the list; analyses about it keep their results."""
        with self._transaction() as conn:
            row = conn.execute(
                text("UPDATE app.uploads SET hidden_at = now() WHERE id = :id AND hidden_at IS NULL RETURNING id"),
                {"id": upload_id},
            ).one_or_none()
        if row is None:
            raise RunNotFoundError(f"Upload {upload_id} not found.")

    # -- final reports --------------------------------------------------------------

    def latest_final_report(self, analysis_id: UUID) -> FinalReport | None:
        """The newest version of the analysis's final report (None: never combined)."""
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_FINAL_COLUMNS} FROM app.final_reports WHERE analysis_id = :id "
                     "ORDER BY version DESC LIMIT 1"),
                {"id": analysis_id},
            ).one_or_none()
        return FinalReport.model_validate(row) if row else None

    def add_final_report(self, analysis_id: UUID, run_ids: list[UUID], content: JsonInput, source: str,
                         model: str) -> FinalReport:
        """Save the next version of the final report."""
        with self._transaction() as conn:
            found = conn.execute(  # one version at a time per analysis
                text("SELECT 1 FROM app.analyses WHERE id = :id FOR UPDATE"), {"id": analysis_id}
            ).one_or_none()
            if found is None:
                raise RunNotFoundError(f"Analysis {analysis_id} not found.")
            row = conn.execute(
                text(
                    "INSERT INTO app.final_reports (analysis_id, version, run_ids, content, source, model) "
                    "SELECT :id, coalesce(max(version), 0) + 1, :run_ids, CAST(:content AS jsonb), :source, :model "
                    f"FROM app.final_reports WHERE analysis_id = :id RETURNING {_FINAL_COLUMNS}"
                ),
                {"id": analysis_id, "run_ids": list(run_ids), "content": _json(content), "source": source,
                 "model": model},
            ).one()
        return FinalReport.model_validate(row)

    # -- dashboards ---------------------------------------------------------------------

    def create_dashboard(self, title: str) -> Dashboard:
        with self._transaction() as conn:
            row = conn.execute(
                text("INSERT INTO app.dashboards (title) VALUES (:title) "
                     "RETURNING id, title, created_at, updated_at, insights_at, filters, plan, 0 AS card_count"),
                {"title": title},
            ).one()
        return Dashboard.model_validate(row)

    def list_dashboards(self) -> list[Dashboard]:
        """The last changed first."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_DASHBOARD_COLUMNS} FROM app.dashboards d WHERE d.hidden_at IS NULL "
                     "ORDER BY d.updated_at DESC, d.id")
            ).all()
        return [Dashboard.model_validate(row) for row in rows]

    def get_dashboard(self, dashboard_id: UUID) -> Dashboard:
        """Raises DashboardNotFoundError."""
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_DASHBOARD_COLUMNS} FROM app.dashboards d WHERE d.id = :id AND d.hidden_at IS NULL"),
                {"id": dashboard_id},
            ).one_or_none()
        if row is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id} not found.")
        return Dashboard.model_validate(row)

    def rename_dashboard(self, dashboard_id: UUID, title: str) -> None:
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id, "title = :title", title=title)

    def set_dashboard_filters(self, dashboard_id: UUID, filters: dict[str, Any] | None) -> None:
        """The saved filters of a whole dashboard; None: it has none."""
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id, "filters = CAST(:filters AS jsonb)", filters=_json(filters))

    def lock_dashboard_plan(self, dashboard_id: UUID) -> dict[str, Any] | None:
        """The plan from a brief (DashboardPlan), for a change inside together(): others wait until it is stored."""
        with self._transaction() as conn:
            row = conn.execute(
                text("SELECT plan FROM app.dashboards WHERE id = :id AND hidden_at IS NULL FOR UPDATE"),
                {"id": dashboard_id},
            ).one_or_none()
        if row is None:
            raise DashboardNotFoundError(f"Dashboard {dashboard_id} not found.")
        return row.plan

    def set_dashboard_plan(self, dashboard_id: UUID, plan: dict[str, Any] | None) -> None:
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id, "plan = CAST(:plan AS jsonb)", plan=_json(plan))

    def dashboards_being_built(self) -> list[UUID]:
        """The dashboards whose plan was accepted and has not ended."""
        with self._transaction() as conn:
            return list(conn.execute(
                text("SELECT id FROM app.dashboards WHERE hidden_at IS NULL AND plan ->> 'status' = 'building'")
            ).scalars())

    def hide_dashboard(self, dashboard_id: UUID) -> None:
        """Remove a dashboard from the list (soft delete); the analyses behind its cards stay."""
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id, "hidden_at = now()")

    def list_dashboard_cards(self, dashboard_id: UUID) -> list[DashboardCard]:
        """The cards of a dashboard, in the order in which they were added."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_CARD_COLUMNS} FROM app.dashboard_cards c JOIN app.analyses a ON a.id = c.analysis_id "
                     "WHERE c.dashboard_id = :id ORDER BY c.position"),
                {"id": dashboard_id},
            ).all()
        return [DashboardCard.model_validate(row) for row in rows]

    def add_dashboard_card(self, dashboard_id: UUID, run: Run, kind: str, content: dict[str, Any], *,
                           max_cards: int, edit: dict[str, Any] | None = None, place: int | None = None,
                           width: str | None = None) -> DashboardCard:
        """Put a result of a finished run on a dashboard, after its other cards. edit: what the person chose with it.

        place, width: where the Dashboard Agent wants it (None: code decides, see layout.py).

        Raises DashboardNotFoundError, DashboardCardExistsError and DashboardFullError.
        """
        values = {"dashboard": dashboard_id, "run": run.id, "analysis": run.analysis_id, "dataset": run.dataset,
                  "kind": kind, "content": _json(content), "edit": _json(edit), "data_at": run.finished_at,
                  "place": place, "width": width}
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id)  # also locks it: one card at a time gets the next position
            count, same = conn.execute(
                text("SELECT count(*), count(*) FILTER (WHERE run_id = :run AND content = CAST(:content AS jsonb)) "
                     "FROM app.dashboard_cards WHERE dashboard_id = :dashboard"),
                values,
            ).one()
            if same:
                raise DashboardCardExistsError("This is already on the dashboard.")
            if count >= max_cards:
                raise DashboardFullError(f"A dashboard holds at most {max_cards} cards. Use another one.")
            row = conn.execute(
                text(
                    f"""WITH c AS (
                        INSERT INTO app.dashboard_cards
                            (dashboard_id, analysis_id, run_id, dataset, kind, content, edit, data_at, place, width, position)
                        SELECT :dashboard, :analysis, :run, :dataset, :kind, CAST(:content AS jsonb),
                               CAST(:edit AS jsonb), :data_at, CAST(:place AS integer), CAST(:width AS text),
                               COALESCE(max(position), 0) + 1
                        FROM app.dashboard_cards WHERE dashboard_id = :dashboard RETURNING *)
                    SELECT {_CARD_COLUMNS} FROM c JOIN app.analyses a ON a.id = c.analysis_id"""
                ),
                values,
            ).one()
        return DashboardCard.model_validate(row)

    def remove_dashboard_card(self, dashboard_id: UUID, card_id: UUID) -> None:
        """Take a card off a dashboard. It is a copy: the analysis keeps its result."""
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id)
            removed = conn.execute(
                text("DELETE FROM app.dashboard_cards WHERE id = :card AND dashboard_id = :dashboard RETURNING id"),
                {"card": card_id, "dashboard": dashboard_id},
            ).one_or_none()
            if removed is None:
                raise DashboardNotFoundError(f"Card {card_id} is not on this dashboard.")

    def edit_dashboard_card(self, dashboard_id: UUID, card_id: UUID, edit: dict[str, Any] | None) -> None:
        """Store what a person changed on a card (None: as it was added). Its result stays."""
        with self._transaction() as conn:
            _change_dashboard(conn, dashboard_id)
            found = conn.execute(
                text("UPDATE app.dashboard_cards SET edit = CAST(:edit AS jsonb) "
                     "WHERE id = :card AND dashboard_id = :dashboard RETURNING id"),
                {"edit": _json(edit), "card": card_id, "dashboard": dashboard_id},
            ).one_or_none()
            if found is None:
                raise DashboardNotFoundError(f"Card {card_id} is not on this dashboard.")

    # The daily refresh (app/dashboards/refresh.py). None of it counts as a change of the
    # dashboard: the list stays in the order in which people worked on them.

    def origins_of_runs(self, run_ids: Collection[UUID]) -> dict[UUID, RunOrigin]:
        """What was asked in these runs, and the newest day of their data at that time (from the activity log)."""
        with self._transaction() as conn:
            rows = conn.execute(
                text("""SELECT r.id AS run_id, r.question, (
                            SELECT e.payload ->> 'message' FROM app.run_events e
                            WHERE e.run_id = r.id AND e.event_type = 'log'
                              AND e.payload ->> 'message' LIKE '%latest day with data is%'
                            ORDER BY e.seq DESC LIMIT 1) AS coverage
                        FROM app.runs r WHERE r.id = ANY(:ids)"""),
                {"ids": list(run_ids)},
            ).all()
        return {row.run_id: RunOrigin.model_validate(row) for row in rows}

    def claim_dashboard_refresh(self, dashboard_id: UUID, *, stale_minutes: int) -> bool:
        """Start a refresh, unless one is running. One that runs for longer than stale_minutes has died."""
        return self._claim(dashboard_id, "refresh_started_at", dt.timedelta(minutes=stale_minutes))

    def end_dashboard_refresh(self, dashboard_id: UUID) -> None:
        with self._transaction() as conn:
            conn.execute(text("UPDATE app.dashboards SET refresh_started_at = NULL WHERE id = :id"), {"id": dashboard_id})

    def claim_dashboard_insights(self, dashboard_id: UUID, *, every: dt.timedelta) -> bool:
        """Take the turn to write insights: False when they were asked for less than `every` ago."""
        return self._claim(dashboard_id, "insights_at", every)

    def set_dashboard_insights_at(self, dashboard_id: UUID, at: dt.datetime) -> None:
        with self._transaction() as conn:
            conn.execute(text("UPDATE app.dashboards SET insights_at = :at WHERE id = :id"),
                         {"id": dashboard_id, "at": at})

    def _claim(self, dashboard_id: UUID, column: str, every: dt.timedelta) -> bool:
        with self._transaction() as conn:
            return conn.execute(
                text(f"UPDATE app.dashboards SET {column} = now() WHERE id = :id AND hidden_at IS NULL "
                     f"AND ({column} IS NULL OR {column} <= now() - CAST(:every AS interval)) RETURNING id"),
                {"id": dashboard_id, "every": every},
            ).one_or_none() is not None

    def save_card_result(self, card_id: UUID, result: dict[str, Any]) -> None:
        """The refreshed numbers of a card; a card that was removed meanwhile is no error."""
        with self._transaction() as conn:
            conn.execute(text("UPDATE app.dashboard_cards SET result = CAST(:value AS jsonb) WHERE id = :id"),
                         {"id": card_id, "value": _json(result)})

    def save_card_insight(self, card_id: UUID, insight: dict[str, Any]) -> None:
        with self._transaction() as conn:
            conn.execute(text("UPDATE app.dashboard_cards SET insight = CAST(:value AS jsonb) WHERE id = :id"),
                         {"id": card_id, "value": _json(insight)})

    def add_dashboard_call(self, dashboard_id: UUID, model: str, prompt_tokens: int, completion_tokens: int) -> None:
        """Count the tokens of an LLM call about a dashboard outside its chat (insights, plan)."""
        with self._transaction() as conn:
            conn.execute(
                text("INSERT INTO app.dashboard_insight_calls (dashboard_id, model, prompt_tokens, completion_tokens) "
                     "VALUES (:id, :model, :prompt, :completion)"),
                {"id": dashboard_id, "model": model, "prompt": prompt_tokens, "completion": completion_tokens},
            )

    def dashboards_with(self, analysis_id: UUID) -> list[DashboardRef]:
        """The dashboards that show a result of this analysis, by name."""
        with self._transaction() as conn:
            rows = conn.execute(
                text("SELECT d.id, d.title FROM app.dashboards d WHERE d.hidden_at IS NULL AND EXISTS "
                     "(SELECT 1 FROM app.dashboard_cards c WHERE c.dashboard_id = d.id AND c.analysis_id = :id) "
                     "ORDER BY d.title, d.id"),
                {"id": analysis_id},
            ).all()
        return [DashboardRef.model_validate(row) for row in rows]

    def list_dashboard_runs(self, dashboard_id: UUID) -> list[RunOfAnalysis]:
        """The runs of the analyses behind a dashboard: those of its cards, and those started for it.

        First the runs whose results are on it, then the others, the newest first.
        """
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"""WITH cards AS (SELECT analysis_id, run_id FROM app.dashboard_cards WHERE dashboard_id = :id),
                         behind AS (SELECT id, title FROM app.analyses a
                                    WHERE kind = 'analysis' AND hidden_at IS NULL
                                      AND (for_dashboard_id = :id OR id IN (SELECT analysis_id FROM cards)))
                    SELECT {_RUN_COLUMNS}, (SELECT title FROM behind WHERE behind.id = analysis_id) AS title
                    FROM app.runs WHERE hidden_at IS NULL AND analysis_id IN (SELECT id FROM behind)
                    ORDER BY id IN (SELECT run_id FROM cards) DESC, created_at DESC, id"""),
                {"id": dashboard_id},
            ).all()
        return [RunOfAnalysis(run=Run.model_validate(row), analysis_title=row.title) for row in rows]

    def list_finished_runs(self, limit: int, analysis_id: UUID | None = None) -> list[FinishedRun]:
        """The runs with a result, of all analyses or of one, the last finished first.

        To list their charts and numbers without loading every row: the query rows are left
        out, except for runs that recorded no chart: our code may suggest one from the rows.
        """
        with self._transaction() as conn:
            runs = conn.execute(
                text(f"""SELECT {_RUN_COLUMNS}, (SELECT title FROM app.analyses a WHERE a.id = analysis_id) AS title
                    FROM app.runs WHERE status IN ('completed', 'needs_review') AND hidden_at IS NULL
                      AND analysis_id IN (SELECT id FROM app.analyses WHERE kind = 'analysis' AND hidden_at IS NULL)
                      AND (CAST(:analysis AS uuid) IS NULL OR analysis_id = :analysis)
                    ORDER BY finished_at DESC, id LIMIT :limit"""),
                {"analysis": analysis_id, "limit": limit},
            ).all()
            ids = {"ids": [run.id for run in runs]}
            steps = conn.execute(
                text("""SELECT id, run_id, node_id, attempt, status, started_at, finished_at, duration_ms,
                        prompt_tokens, completion_tokens, NULL AS input, error,
                        CASE WHEN node_id = 'sql_analysis' AND jsonb_typeof(output #> '{payload,queries}') = 'array'
                              AND EXISTS (SELECT 1 FROM app.run_steps i WHERE i.run_id = s.run_id
                                          AND i.node_id = 'insight' AND i.output -> 'charts' <> '[]')
                             THEN jsonb_set(output, '{payload,queries}', (
                                 SELECT COALESCE(jsonb_agg(q || '{"sample_rows": [], "chart_rows": []}' ORDER BY n), '[]')
                                 FROM jsonb_array_elements(output #> '{payload,queries}') WITH ORDINALITY AS e (q, n)))
                             ELSE output END AS output
                    FROM app.run_steps s
                    WHERE run_id = ANY(:ids) AND node_id IN ('sql_analysis', 'insight') ORDER BY id"""),
                ids,
            ).all()
            edits = conn.execute(
                text(f"SELECT DISTINCT ON (run_id) {_EDIT_COLUMNS} FROM app.report_edits "
                     "WHERE run_id = ANY(:ids) ORDER BY run_id, version DESC"),
                ids,
            ).all()
        steps_of: dict[UUID, list[RunStep]] = {}
        for row in steps:
            steps_of.setdefault(row.run_id, []).append(RunStep.model_validate(row))
        edit_of = {row.run_id: ReportEdit.model_validate(row) for row in edits}
        return [FinishedRun(run=Run.model_validate(row), analysis_title=row.title, steps=steps_of.get(row.id, []),
                            edit=edit_of.get(row.id)) for row in runs]

    # -- report edits ---------------------------------------------------------------

    def latest_report_edit(self, run_id: UUID) -> ReportEdit | None:
        """The newest saved version of a run's report charts (None: the report is as the agents made it)."""
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_EDIT_COLUMNS} FROM app.report_edits WHERE run_id = :id ORDER BY version DESC LIMIT 1"),
                {"id": run_id},
            ).one_or_none()
        return ReportEdit.model_validate(row) if row else None

    def add_report_edit(self, run_id: UUID, charts: list[dict], source: str, base_version: int) -> ReportEdit:
        """Save a new version. base_version: the version the edit started from (0 = the original).

        Raises ReportEditConflictError when a newer version was saved in the meantime.
        """
        with self._transaction() as conn:
            _lock_run(conn, run_id)  # one save at a time per run
            current = conn.execute(
                text("SELECT coalesce(max(version), 0) FROM app.report_edits WHERE run_id = :id"), {"id": run_id}
            ).scalar_one()
            if current != base_version:
                raise ReportEditConflictError(
                    f"The report changed since version {base_version} (now version {current}). Reload and try again."
                )
            row = conn.execute(
                text(
                    "INSERT INTO app.report_edits (run_id, version, charts, source) "
                    f"VALUES (:id, :version, CAST(:charts AS jsonb), :source) RETURNING {_EDIT_COLUMNS}"
                ),
                {"id": run_id, "version": current + 1, "charts": _json(charts), "source": source},
            ).one()
        return ReportEdit.model_validate(row)

    def undo_report_edit(self, run_id: UUID) -> ReportEdit | None:
        """Remove the newest version; returns the version that is current now (None: the original)."""
        with self._transaction() as conn:
            _lock_run(conn, run_id)
            conn.execute(
                text("DELETE FROM app.report_edits WHERE run_id = :id AND version = "
                     "(SELECT max(version) FROM app.report_edits WHERE run_id = :id)"),
                {"id": run_id},
            )
        return self.latest_report_edit(run_id)

    def reset_report_edits(self, run_id: UUID) -> None:
        """Back to the report as the agents made it: every saved version is removed."""
        with self._transaction() as conn:
            conn.execute(text("DELETE FROM app.report_edits WHERE run_id = :id"), {"id": run_id})

    # -- runs ----------------------------------------------------------------------

    def create_run(
        self, question: str, model: str, dataset: str | None = None, *,
        analysis_id: UUID | None = None, trigger: str = "initial",
    ) -> Run:
        """A new run: in an analysis (the next seq, its dataset), or with an analysis of its own
        (the question as brief), which needs a dataset."""
        if analysis_id is None:
            if dataset is None:
                raise ValueError("A run outside an analysis needs a dataset.")
            return self.create_analysis(question, model, dataset)[1]
        with self._transaction() as conn:
            owner = conn.execute(  # the lock makes seq unique when two runs start at once
                text("SELECT dataset FROM app.analyses WHERE id = :id AND hidden_at IS NULL FOR UPDATE"),
                {"id": analysis_id},
            ).one_or_none()
            if owner is None:
                raise RunNotFoundError(f"Analysis {analysis_id} not found.")
            seq = conn.execute(
                text("SELECT COALESCE(max(seq), 0) + 1 FROM app.runs WHERE analysis_id = :id"), {"id": analysis_id}
            ).scalar_one()
            run = self._insert_run(conn, analysis_id, seq, trigger, question, model, owner.dataset)
        logger.info("Run %s created in analysis %s (seq %d, %s)", run.id, analysis_id, seq, trigger)
        return run

    @staticmethod
    def _insert_run(conn: Connection, analysis_id: UUID, seq: int, trigger: str, question: str, model: str,
                    dataset: str) -> Run:
        return Run.model_validate(conn.execute(
            text("INSERT INTO app.runs (analysis_id, seq, trigger, question, model, dataset) "
                 f"VALUES (:analysis_id, :seq, :trigger, :question, :model, :dataset) RETURNING {_RUN_COLUMNS}"),
            {"analysis_id": analysis_id, "seq": seq, "trigger": trigger, "question": question, "model": model,
             "dataset": dataset},
        ).one())

    def get_run(self, run_id: UUID) -> Run | None:
        with self._transaction() as conn:
            row = conn.execute(
                text(f"SELECT {_RUN_COLUMNS} FROM app.runs WHERE id = :id AND hidden_at IS NULL"), {"id": run_id}
            ).one_or_none()
        return Run.model_validate(row) if row else None

    def list_runs(self, limit: int = 20, offset: int = 0) -> list[Run]:
        """Most recent first."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_RUN_COLUMNS} FROM app.runs WHERE hidden_at IS NULL "
                    "ORDER BY created_at DESC, id LIMIT :limit OFFSET :offset"
                ),
                {"limit": limit, "offset": offset},
            ).all()
        return [Run.model_validate(row) for row in rows]

    def hide_run(self, run_id: UUID) -> None:
        """Remove a finished run from the history (soft delete: hidden_at is set).

        The row stays: it still counts toward the daily token budget, and the
        writer role has no DELETE privilege on run history by design.
        """
        with self._transaction() as conn:
            hidden = conn.execute(
                text(
                    "UPDATE app.runs SET hidden_at = now() "
                    f"WHERE id = :id AND hidden_at IS NULL AND NOT ({_not_final('status')}) RETURNING id"
                ),
                {"id": run_id},
            ).one_or_none()
            if hidden is not None:  # an analysis left without visible runs leaves the history too
                conn.execute(
                    text("""UPDATE app.analyses a SET hidden_at = now()
                         WHERE a.id = (SELECT analysis_id FROM app.runs WHERE id = :id) AND a.hidden_at IS NULL
                           AND NOT EXISTS (SELECT 1 FROM app.runs r WHERE r.analysis_id = a.id AND r.hidden_at IS NULL)"""),
                    {"id": run_id},
                )
                return
            exists = conn.execute(
                text("SELECT 1 FROM app.runs WHERE id = :id AND hidden_at IS NULL"), {"id": run_id}
            ).one_or_none()
        if exists is None:
            raise RunNotFoundError(f"Run {run_id} not found.")
        raise RunStillActiveError(f"Run {run_id} has not finished yet.")

    def tokens_used_today(self, exclude_run: UUID | None = None) -> int:
        """Tokens used since midnight UTC by all runs, chat answers and dashboard insights (for the daily budget).

        exclude_run: leave out a run whose own tokens the caller counts separately.
        """
        today = "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
        with every_team(), self._transaction() as conn:  # one limit for the whole installation
            return conn.execute(
                text(
                    "SELECT (SELECT COALESCE(sum(total_tokens), 0) FROM app.runs "
                    f"        WHERE created_at >= {today} AND id IS DISTINCT FROM :exclude)"
                    " + (SELECT COALESCE(sum(total_tokens), 0) FROM app.analysis_messages "
                    f"   WHERE created_at >= {today})"
                    " + (SELECT COALESCE(sum(total_tokens), 0) FROM app.dashboard_insight_calls "
                    f"   WHERE created_at >= {today})"
                ),
                {"exclude": exclude_run},
            ).scalar_one()

    def runs_with_old_checkpoints(self, days: int) -> list[UUID]:
        """Ended runs whose saved progress nobody needs any more: removed from the history, or older than `days`."""
        with self._transaction() as conn:
            return list(conn.execute(
                text("SELECT r.id FROM app.runs r WHERE r.finished_at IS NOT NULL "
                     "AND (r.hidden_at IS NOT NULL OR r.finished_at < now() - make_interval(days => :days)) "
                     "AND EXISTS (SELECT 1 FROM app.checkpoints c WHERE c.thread_id = r.id::text)"),
                {"days": days},
            ).scalars())

    def list_runs_with_status(self, status: RunStatus) -> list[Run]:
        """Every run in `status`, hidden or not, oldest first (for startup recovery)."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_RUN_COLUMNS} FROM app.runs WHERE status = :status ORDER BY created_at"),
                {"status": status.value},
            ).all()
        return [Run.model_validate(row) for row in rows]

    def start_run(self, run_id: UUID) -> Run:
        return self._update_run(run_id, "status = 'running', started_at = now()", "status = 'pending'", {})

    def set_run_status(self, run_id: UUID, status: RunStatus) -> Run:
        """Change a started run's status, e.g. to awaiting_approval and back to running."""
        if status in FINAL_RUN_STATUSES or status is RunStatus.PENDING:
            raise ValueError(f"use finish_run for final statuses; {status.value} is not allowed here")
        started = f"{_not_final('status')} AND status <> 'pending'"
        return self._update_run(run_id, "status = :status", started, {"status": status.value})

    def finish_run(
        self,
        run_id: UUID,
        status: RunStatus,
        *,
        final_result: JsonInput = None,
        error: str | None = None,
        price: ModelPrice | None = None,
        extra_cost: Decimal = Decimal(0),
    ) -> Run:
        """End a run. With the model's price, its cost estimate is computed from the run's token totals
        (the sum of its finished steps), plus extra_cost (what calls on a fallback model cost more);
        without a price, cost_estimate_usd stays NULL."""
        if status not in FINAL_RUN_STATUSES:
            raise ValueError(f"{status.value} is not a final run status")
        return self._update_run(
            run_id,
            f"""status = :status, finished_at = now(), duration_ms = {_ELAPSED_MS},
                final_result = CAST(:final_result AS jsonb), error = :error,
                cost_estimate_usd = round((prompt_tokens * CAST(:input_price AS numeric)
                    + completion_tokens * CAST(:output_price AS numeric)) / 1000000
                    + CAST(:extra_cost AS numeric), 6)""",
            _not_final("status"),
            {
                "status": status.value, "final_result": _json(final_result), "error": error,
                "input_price": price.input_per_million if price else None,
                "output_price": price.output_per_million if price else None,
                "extra_cost": extra_cost,
            },
        )

    def fail_unfinished_runs(self, error: str, keep: Collection[UUID] = ()) -> list[tuple[Run, list[RunStep]]]:
        """Mark every unfinished run (pending, running, awaiting approval) and its open steps failed,
        except the runs in `keep` (paused runs that can still continue).

        For startup, after a stop lost the runs this process was executing. Returns the
        runs and the steps it changed, so the caller can record events for them.
        """
        unfinished = ", ".join(f"'{s.value}'" for s in RunStatus if s not in FINAL_RUN_STATUSES)
        open_steps = ", ".join(f"'{s.value}'" for s in StepStatus if s not in FINAL_STEP_STATUSES)
        elapsed = f"CASE WHEN started_at IS NULL THEN NULL ELSE {_ELAPSED_MS} END"
        with self._transaction() as conn:
            run_rows = conn.execute(
                text(
                    f"""UPDATE app.runs SET status = 'failed', finished_at = now(), duration_ms = {elapsed},
                        error = :error
                    WHERE status IN ({unfinished}) AND NOT (id = ANY(:keep)) RETURNING {_RUN_COLUMNS}"""
                ),
                {"error": error, "keep": list(keep)},
            ).all()
            step_rows = conn.execute(
                text(
                    f"""UPDATE app.run_steps SET status = 'failed', finished_at = now(), duration_ms = {elapsed},
                        error = :error
                    WHERE run_id = ANY(:run_ids) AND status IN ({open_steps}) RETURNING {_STEP_COLUMNS}"""
                ),
                {"error": error, "run_ids": [row.id for row in run_rows]},
            ).all()
        steps = [RunStep.model_validate(row) for row in step_rows]
        return [
            (run, sorted((s for s in steps if s.run_id == run.id), key=lambda s: s.id))
            for run in (Run.model_validate(row) for row in run_rows)
        ]

    # -- steps ---------------------------------------------------------------------

    def start_step(self, run_id: UUID, node_id: str, input: JsonInput = None) -> RunStep:
        """Record that a node started. A node that runs again gets the next attempt number."""
        with self._transaction() as conn:
            _lock_run(conn, run_id)
            row = conn.execute(
                text(
                    f"""INSERT INTO app.run_steps (run_id, node_id, attempt, status, started_at, input)
                    SELECT :run_id, :node_id, COALESCE(max(attempt), 0) + 1, 'running', now(), CAST(:input AS jsonb)
                    FROM app.run_steps WHERE run_id = :run_id AND node_id = :node_id
                    RETURNING {_STEP_COLUMNS}"""
                ),
                {"run_id": run_id, "node_id": node_id, "input": _json(input)},
            ).one()
        return RunStep.model_validate(row)

    def set_step_status(self, step_id: int, status: StepStatus, *, tokens: tuple[int, int] | None = None) -> RunStep:
        """Change an open step's status. `tokens` (prompt, completion): what the step used so far,
        saved when a run pauses so it still counts after a restart. Run totals change only in finish_step."""
        if status in FINAL_STEP_STATUSES or status is StepStatus.PENDING:
            raise ValueError(f"use finish_step for final statuses; {status.value} is not allowed here")
        assignments, params = "status = :status", {"status": status.value}
        if tokens is not None:
            if min(tokens) < 0:
                raise ValueError("token counts cannot be negative")
            assignments += ", prompt_tokens = :prompt_tokens, completion_tokens = :completion_tokens"
            params.update(prompt_tokens=tokens[0], completion_tokens=tokens[1])
        with self._transaction() as conn:
            return self._update_step(conn, step_id, assignments, params)

    def finish_step(
        self,
        step_id: int,
        status: StepStatus,
        *,
        output: JsonInput = None,
        error: str | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> RunStep:
        """Record a node's result. Its token usage is added to the run totals in the same transaction."""
        if status not in FINAL_STEP_STATUSES:
            raise ValueError(f"{status.value} is not a final step status")
        if prompt_tokens < 0 or completion_tokens < 0:
            raise ValueError("token counts cannot be negative")
        with self._transaction() as conn:
            step = self._update_step(
                conn,
                step_id,
                f"""status = :status, finished_at = now(), duration_ms = {_ELAPSED_MS},
                    output = CAST(:output AS jsonb), error = :error,
                    prompt_tokens = :prompt_tokens, completion_tokens = :completion_tokens""",
                {
                    "status": status.value,
                    "output": _json(output),
                    "error": error,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                },
            )
            conn.execute(
                text(
                    """UPDATE app.runs
                    SET prompt_tokens = prompt_tokens + :p, completion_tokens = completion_tokens + :c,
                        total_tokens = total_tokens + :p + :c
                    WHERE id = :run_id"""
                ),
                {"p": prompt_tokens, "c": completion_tokens, "run_id": step.run_id},
            )
        return step

    def skip_steps(self, run_id: UUID, node_ids: list[str]) -> None:
        """Record that nodes that never started will not run in this run, in one statement."""
        with self._transaction() as conn:
            conn.execute(
                text("INSERT INTO app.run_steps (run_id, node_id, status, finished_at) "
                     "SELECT :run_id, node_id, 'skipped', now() "
                     "FROM unnest(CAST(:nodes AS text[])) WITH ORDINALITY AS n (node_id, position) ORDER BY position"),
                {"run_id": run_id, "nodes": node_ids},
            )

    def add_late_usage(self, run_id: UUID, prompt_tokens: int, completion_tokens: int, cost: Decimal | None) -> None:
        """Add the tokens of an LLM call that returned after its run was stopped (budget and cost)."""
        with self._transaction() as conn:
            conn.execute(
                text("UPDATE app.runs SET prompt_tokens = prompt_tokens + :p, completion_tokens = completion_tokens + :c, "
                     "total_tokens = total_tokens + :p + :c, "
                     # still NULL: the run is just ending, and finish_run prices the new totals
                     "cost_estimate_usd = cost_estimate_usd + COALESCE(CAST(:cost AS numeric), 0) WHERE id = :id"),
                {"p": prompt_tokens, "c": completion_tokens, "cost": cost, "id": run_id},
            )

    def skip_step(self, run_id: UUID, node_id: str) -> RunStep:
        """Record that a node will not run in this run (not in the plan, or the run ended first)."""
        with self._transaction() as conn:
            _lock_run(conn, run_id)
            row = conn.execute(
                text(
                    f"""INSERT INTO app.run_steps (run_id, node_id, attempt, status, finished_at)
                    SELECT :run_id, :node_id, COALESCE(max(attempt), 0) + 1, 'skipped', now()
                    FROM app.run_steps WHERE run_id = :run_id AND node_id = :node_id
                    RETURNING {_STEP_COLUMNS}"""
                ),
                {"run_id": run_id, "node_id": node_id},
            ).one()
        return RunStep.model_validate(row)

    # -- capability gaps ("I can't do this") --------------------------------------------

    def add_capability_gaps(self, run_id: UUID, node_id: str, gaps: list) -> None:
        """Store what an agent said the platform cannot do. `gaps`: CapabilityGap models."""
        if not gaps:
            return
        with self._transaction() as conn:
            conn.execute(
                text("INSERT INTO app.capability_gaps (run_id, node_id, kind, request, reason) "
                     "VALUES (:run_id, :node_id, :kind, :request, :reason)"),
                [{"run_id": run_id, "node_id": node_id, "kind": gap.kind, "request": gap.request,
                  "reason": gap.reason} for gap in gaps],
            )

    def list_capability_gaps(self, limit: int = 50, offset: int = 0) -> list[CapabilityGapRecord]:
        """Most recent first, without the gaps of runs removed from the history."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(
                    """SELECT g.id, g.run_id, g.node_id, g.kind, g.request, g.reason, g.created_at,
                              r.question, r.dataset
                    FROM app.capability_gaps g JOIN app.runs r ON r.id = g.run_id
                    WHERE r.hidden_at IS NULL
                    ORDER BY g.created_at DESC, g.id DESC LIMIT :limit OFFSET :offset"""
                ),
                {"limit": limit, "offset": offset},
            ).all()
        return [CapabilityGapRecord.model_validate(row) for row in rows]

    def list_steps(self, run_id: UUID) -> list[RunStep]:
        with self._transaction() as conn:
            rows = conn.execute(
                text(f"SELECT {_STEP_COLUMNS} FROM app.run_steps WHERE run_id = :run_id ORDER BY id"),
                {"run_id": run_id},
            ).all()
        return [RunStep.model_validate(row) for row in rows]

    # -- events --------------------------------------------------------------------

    def append_event(
        self, run_id: UUID, event_type: str, node_id: str | None = None, payload: JsonInput = None
    ) -> RunEvent:
        """Store an event with the next sequence number of its run."""
        with self._transaction() as conn:
            _lock_run(conn, run_id)  # two writers cannot take the same seq
            row = conn.execute(
                text(
                    f"""INSERT INTO app.run_events (run_id, seq, event_type, node_id, payload)
                    SELECT :run_id, COALESCE(max(seq), 0) + 1, :event_type, :node_id, CAST(:payload AS jsonb)
                    FROM app.run_events WHERE run_id = :run_id
                    RETURNING {_EVENT_COLUMNS}"""
                ),
                {"run_id": run_id, "event_type": event_type, "node_id": node_id, "payload": _json(payload) or "{}"},
            ).one()
        return RunEvent.model_validate(row)

    def append_events(self, run_id: UUID, events: list[tuple[str, str | None, JsonInput]]) -> None:
        """Store several events (type, node id, payload) in order, in one statement."""
        rows = [{"type": kind, "node": node, "payload": to_jsonable_python(payload or {})} for kind, node, payload in events]
        with self._transaction() as conn:
            _lock_run(conn, run_id)
            conn.execute(
                text(
                    """INSERT INTO app.run_events (run_id, seq, event_type, node_id, payload)
                    SELECT :run_id, last.seq + e.position, e.event ->> 'type', e.event ->> 'node', e.event -> 'payload'
                    FROM jsonb_array_elements(CAST(:events AS jsonb)) WITH ORDINALITY AS e (event, position),
                         (SELECT COALESCE(max(seq), 0) AS seq FROM app.run_events WHERE run_id = :run_id) AS last
                    ORDER BY e.position"""
                ),
                {"run_id": run_id, "events": json.dumps(rows, ensure_ascii=False)},
            )

    def list_events(self, run_id: UUID, after_seq: int = 0) -> list[RunEvent]:
        """Events in order; after_seq lets a reconnecting client skip what it has seen."""
        with self._transaction() as conn:
            rows = conn.execute(
                text(
                    f"SELECT {_EVENT_COLUMNS} FROM app.run_events "
                    "WHERE run_id = :run_id AND seq > :after ORDER BY seq"
                ),
                {"run_id": run_id, "after": after_seq},
            ).all()
        return [RunEvent.model_validate(row) for row in rows]

    # -- helpers -------------------------------------------------------------------

    @contextmanager
    def _transaction(self) -> Iterator[Connection]:
        """One connection and one transaction for the current team; database errors become RunHistoryError."""
        setting = current_scope().database_setting
        shared = getattr(self._shared, "conn", None)
        if shared is not None:  # inside together(): that block commits
            with self._for_another_team(shared, setting):
                yield shared
            return
        try:
            with self._engine.begin() as conn:
                if setting:  # else the database assumes the first team: no extra round trip
                    _set_team(conn, setting)
                yield conn
        except SQLAlchemyError as exc:
            raise _translate(exc) from None

    @contextmanager
    def _for_another_team(self, conn: Connection, setting: str) -> Iterator[None]:
        before = self._shared.setting
        if setting == before:
            yield
            return
        _set_team(conn, setting)
        self._shared.setting = setting
        try:
            yield
        finally:
            self._shared.setting = before
        _set_team(conn, before)  # not after an error: the block ends without storing anything

    def transaction(self) -> AbstractContextManager[Connection]:
        """For the other tables of the app schema (app/auth): the same pool and the same errors."""
        return self._transaction()

    @contextmanager
    def together(self) -> Iterator[None]:
        """Every write of this thread in the block is one transaction: all of it is stored, or nothing.

        Also faster on a distant database, which answers one commit instead of many.
        """
        with self._transaction() as conn:
            self._shared.conn, self._shared.setting = conn, current_scope().database_setting
            try:
                yield
            finally:
                self._shared.conn = None

    def _update_run(self, run_id: UUID, assignments: str, condition: str, params: dict) -> Run:
        with self._transaction() as conn:
            row = conn.execute(
                text(f"UPDATE app.runs SET {assignments} WHERE id = :id AND {condition} RETURNING {_RUN_COLUMNS}"),
                {"id": run_id, **params},
            ).one_or_none()
        if row is None:
            raise RunNotFoundError(f"Run {run_id} does not exist or is not in a state that allows this change.")
        return Run.model_validate(row)

    @staticmethod
    def _update_step(conn: Connection, step_id: int, assignments: str, params: dict) -> RunStep:
        row = conn.execute(
            text(
                f"UPDATE app.run_steps SET {assignments} WHERE id = :id AND {_not_final('status', steps=True)} "
                f"RETURNING {_STEP_COLUMNS}"
            ),
            {"id": step_id, **params},
        ).one_or_none()
        if row is None:
            raise RunNotFoundError(f"Step {step_id} does not exist or has already finished.")
        return RunStep.model_validate(row)


def analysis_title(brief: str) -> str:
    """A title for the history list: the brief's first words, at most TITLE_LENGTH characters."""
    words = " ".join(brief.split())
    if len(words) <= TITLE_LENGTH:
        return words
    return words[: TITLE_LENGTH - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _lock_run(conn: Connection, run_id: UUID) -> None:
    found = conn.execute(text("SELECT 1 FROM app.runs WHERE id = :id FOR UPDATE"), {"id": run_id}).one_or_none()
    if found is None:
        raise RunNotFoundError(f"Run {run_id} does not exist.")


def _change_dashboard(conn: Connection, dashboard_id: UUID, change: str = "", **values: Any) -> None:
    """Every change of a dashboard goes through its row: locks it and says when it was changed."""
    found = conn.execute(
        text(f"UPDATE app.dashboards SET updated_at = now(){', ' + change if change else ''} "
             "WHERE id = :id AND hidden_at IS NULL RETURNING id"),
        {"id": dashboard_id, **values},
    ).one_or_none()
    if found is None:
        raise DashboardNotFoundError(f"Dashboard {dashboard_id} not found.")


def _not_final(column: str, steps: bool = False) -> str:
    final = FINAL_STEP_STATUSES if steps else FINAL_RUN_STATUSES
    values = ", ".join(f"'{status.value}'" for status in sorted(final))
    return f"{column} NOT IN ({values})"


def _json(value: JsonInput) -> str | None:
    """Serialise a dict or Pydantic model to JSON text for a jsonb parameter."""
    if value is None:
        return None
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    return json.dumps(to_jsonable_python(value))


def _set_team(conn: Connection, setting: str) -> None:
    """Until the end of the transaction, the database shows only the rows of this team (migration 032)."""
    conn.execute(text("SELECT set_config('app.team_id', :setting, true)"), {"setting": setting})


def _translate(exc: SQLAlchemyError) -> RunHistoryError:
    if isinstance(exc, DBAPIError):
        message = (str(exc.orig).strip().splitlines() or [type(exc.orig).__name__])[0]
        if isinstance(exc, OperationalError) or exc.connection_invalidated:
            return RunHistoryUnavailableError(f"Cannot reach the run history database: {message}")
        return RunHistoryError(f"Run history database error: {message}")
    return RunHistoryError(f"Run history database error: {type(exc).__name__}")
