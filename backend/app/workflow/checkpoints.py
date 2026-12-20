"""Where LangGraph saves the state of unfinished runs (the checkpointer).

LangGraph saves a run's WorkflowState after every node. A run that waits for SQL
approval is just its last checkpoint plus the pending interrupt(): to continue,
LangGraph loads that checkpoint and resumes the interrupted node.

- create_memory_checkpointer(): in this process's memory. Enough for tests and
  the terminal script; a paused run is lost when the process stops.
- create_postgres_checkpointer(): in the app schema (migration 006), through the
  app_writer role. A paused run survives a restart or a new deploy, and any later
  process can continue it with the reviewer's decision.

Both refuse to rebuild any class that is not part of the workflow state
(CHECKPOINT_TYPES): loading a checkpoint never creates arbitrary objects.
"""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from sqlalchemy.engine import make_url

from app.agents.state import CHECKPOINT_TYPES

CHECKPOINT_SCHEMA = "app"


def _serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_TYPES)


def create_memory_checkpointer() -> BaseCheckpointSaver:
    return InMemorySaver(serde=_serializer())


def create_postgres_checkpointer(url: str, *, max_connections: int = 3) -> PostgresSaver:
    """A checkpointer on its own small connection pool. Close it with close_checkpointer().

    Connections open lazily, so the API still starts when the database is down.
    PostgresSaver needs autocommit connections that return rows as dicts;
    prepare_threshold=0 turns off prepared statements, which connection poolers
    such as Supabase's do not always support.
    """
    pool = ConnectionPool(
        _psycopg_url(url),
        min_size=0,
        max_size=max_connections,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row,
                "connect_timeout": 10, "application_name": "ai-analytics-workflow-checkpoints"},
        configure=_use_app_schema,
        open=True,
        name="checkpoints",
    )
    return PostgresSaver(pool, serde=_serializer())


def close_checkpointer(checkpointer: BaseCheckpointSaver) -> None:
    pool = getattr(checkpointer, "conn", None)
    if isinstance(pool, ConnectionPool):
        pool.close()


def _use_app_schema(conn: Connection) -> None:
    # The library's SQL names its tables without a schema.
    conn.execute(f"SET search_path TO {CHECKPOINT_SCHEMA}")


def _psycopg_url(url: str) -> str:
    """APP_DATABASE_URL as psycopg expects it (no SQLAlchemy driver suffix)."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
