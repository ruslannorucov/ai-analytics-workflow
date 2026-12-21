"""Paused runs in PostgreSQL: they survive a restart and continue with the reviewer's decision.

A "restart" here is a second WorkflowRunner with its own checkpointer and a new
connection pool: it shares nothing with the first one except the database, as a
new API process after a deploy would.
"""

import os

import psycopg
import pytest
from dotenv import dotenv_values
from fakes import FakeLlm
from langgraph.checkpoint.postgres import PostgresSaver, base
from test_workflow import PLAN, QUESTION, REPORT, SQL

from app.agents import ApprovalDecision
from app.config import BACKEND_DIR
from app.models.enums import RunStatus, StepStatus
from app.workflow.checkpoints import close_checkpointer, create_postgres_checkpointer
from app.workflow.runner import RunNotResumableError, WorkflowRunner

CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations")


def _answers():
    return {"OrchestratorDecision": [PLAN], "SqlProposal": [SQL], "InsightReport": [REPORT]}


@pytest.fixture
def start_process(db_settings, datasets, repository):
    """Starts a simulated API process: a runner with its own PostgreSQL checkpointer."""
    checkpointers = []

    def start(answers=None):
        checkpointer = create_postgres_checkpointer(db_settings.app_database_url.get_secret_value())
        checkpointers.append(checkpointer)
        llm = FakeLlm(answers or _answers())
        runner = WorkflowRunner(db_settings, datasets, repository, checkpointer=checkpointer,
                                llm_factory=lambda model, budget, observer: llm)
        return runner, llm

    yield start
    for checkpointer in checkpointers:
        close_checkpointer(checkpointer)


def _checkpoint_rows(db_settings, run_id) -> int:
    with psycopg.connect(_plain(db_settings.app_database_url.get_secret_value())) as conn:
        return conn.execute("SELECT count(*) FROM app.checkpoints WHERE thread_id = %s", [str(run_id)]).fetchone()[0]


def _plain(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def test_paused_run_continues_after_a_restart(start_process, repository, db_settings):
    first, _ = start_process()
    paused = first.submit(QUESTION)
    assert paused.status is RunStatus.AWAITING_APPROVAL
    assert _checkpoint_rows(db_settings, paused.run_id) > 0
    step = repository.list_steps(paused.run_id)[2]  # orchestrator, excel (skipped), sql_analysis
    assert step.status is StepStatus.AWAITING_APPROVAL and step.prompt_tokens > 0  # tokens so far are saved

    # The process stops. A new one starts and recovers: the paused run is kept.
    del first
    second, llm = start_process({"InsightReport": [REPORT]})  # no plan or SQL: those must not be asked again
    assert paused.run_id not in second.recover_interrupted_runs()
    assert repository.get_run(paused.run_id).status is RunStatus.AWAITING_APPROVAL

    outcome = second.resume(paused.run_id, ApprovalDecision(approved=True))

    assert outcome.status is RunStatus.COMPLETED, outcome.error
    assert [call["schema"] for call in llm.calls] == ["InsightReport"]
    steps = repository.list_steps(paused.run_id)
    assert [(s.node_id, s.status) for s in steps] == [
        ("orchestrator", StepStatus.COMPLETED), ("excel", StepStatus.SKIPPED), ("sql_analysis", StepStatus.COMPLETED),
        ("data_quality", StepStatus.COMPLETED), ("insight", StepStatus.COMPLETED),
    ]
    events = [e.event_type for e in repository.list_events(paused.run_id) if e.event_type != "log"]
    assert events == [
        "run_started", "node_started", "node_completed", "node_skipped", "data_passed",
        "node_started", "awaiting_approval",  # first process
        "approval_received", "node_completed", "data_passed",
        "node_started", "node_completed", "data_passed", "node_started", "node_completed",
        "run_completed",  # second process
    ]
    assert _checkpoint_rows(db_settings, paused.run_id) == 0  # deleted when the run ended


def test_rejection_after_a_restart_ends_the_run(start_process, repository):
    first, _ = start_process()
    paused = first.submit(QUESTION)
    second, _ = start_process({})
    outcome = second.resume(paused.run_id, ApprovalDecision(approved=False))
    assert outcome.status is RunStatus.REJECTED
    assert repository.get_run(paused.run_id).status is RunStatus.REJECTED


def test_a_restored_run_accepts_only_one_decision(start_process):
    first, _ = start_process()
    paused = first.submit(QUESTION)
    second, _ = start_process()
    second.accept_decision(paused.run_id, ApprovalDecision(approved=True))
    with pytest.raises(RunNotResumableError):
        second.accept_decision(paused.run_id, ApprovalDecision(approved=False))
    assert second.continue_run(paused.run_id).status is RunStatus.COMPLETED
    with pytest.raises(RunNotResumableError):  # finished: nothing to restore
        start_process()[0].accept_decision(paused.run_id, ApprovalDecision(approved=True))


def test_checkpoint_tables_match_the_library(db_settings):
    """Migration 006 must create exactly what PostgresSaver.setup() would.

    Runs the library's own setup in a scratch schema and compares the columns. When
    an upgrade of langgraph-checkpoint-postgres adds a migration, this fails: add
    it as a new migration file (and record its version in checkpoint_migrations).
    """
    admin_url = os.getenv("DATABASE_ADMIN_URL") or dotenv_values(BACKEND_DIR / ".env").get("DATABASE_ADMIN_URL")
    if not admin_url:
        pytest.skip("DATABASE_ADMIN_URL is not set")
    columns = """SELECT table_name, column_name, data_type, is_nullable, column_default
                 FROM information_schema.columns WHERE table_schema = %s AND table_name = ANY(%s)
                 ORDER BY table_name, column_name"""
    with psycopg.connect(_plain(admin_url), autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS checkpoint_check CASCADE")
        conn.execute("CREATE SCHEMA checkpoint_check")
        try:
            conn.execute("SET search_path TO checkpoint_check")
            conn.row_factory = psycopg.rows.dict_row
            PostgresSaver(conn).setup()
            conn.row_factory = psycopg.rows.tuple_row
            expected = conn.execute(columns, ["checkpoint_check", list(CHECKPOINT_TABLES)]).fetchall()
            actual = conn.execute(columns, ["app", list(CHECKPOINT_TABLES)]).fetchall()
            versions = [row[0] for row in conn.execute("SELECT v FROM app.checkpoint_migrations ORDER BY v")]
        finally:
            conn.execute("DROP SCHEMA checkpoint_check CASCADE")
    assert len(expected) == 23 and actual == expected  # 1 + 7 + 6 + 9 columns
    assert versions == list(range(len(base.MIGRATIONS)))
