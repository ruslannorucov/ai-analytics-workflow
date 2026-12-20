-- 006: LangGraph checkpoints in PostgreSQL, so a run that waits for SQL approval
-- survives a server restart (before this, they lived in the API process's memory).
--
-- The tables are exactly those of langgraph-checkpoint-postgres 3.3 (its
-- MIGRATIONS 0-9 in langgraph/checkpoint/postgres/base.py), created here instead
-- of by PostgresSaver.setup(): app_writer has no CREATE privilege, and all schema
-- changes go through these files. checkpoint_migrations records that versions 0-9
-- are applied, as setup() would. tests/test_checkpoints.py fails when an upgraded
-- library brings a new migration, as a reminder to add it here as 007.
--
-- The library uses unqualified table names, so they live in schema app, which is
-- app_writer's search_path (004) and is also set on every checkpoint connection.

CREATE TABLE app.checkpoint_migrations (
    v integer PRIMARY KEY
);

CREATE TABLE app.checkpoints (
    thread_id            text  NOT NULL,
    checkpoint_ns        text  NOT NULL DEFAULT '',
    checkpoint_id        text  NOT NULL,
    parent_checkpoint_id text,
    type                 text,
    checkpoint           jsonb NOT NULL,
    metadata             jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);

CREATE TABLE app.checkpoint_blobs (
    thread_id     text NOT NULL,
    checkpoint_ns text NOT NULL DEFAULT '',
    channel       text NOT NULL,
    version       text NOT NULL,
    type          text NOT NULL,
    blob          bytea,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);

CREATE TABLE app.checkpoint_writes (
    thread_id     text    NOT NULL,
    checkpoint_ns text    NOT NULL DEFAULT '',
    checkpoint_id text    NOT NULL,
    task_id       text    NOT NULL,
    idx           integer NOT NULL,
    channel       text    NOT NULL,
    type          text,
    blob          bytea   NOT NULL,
    task_path     text    NOT NULL DEFAULT '',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);

CREATE INDEX checkpoints_thread_id_idx ON app.checkpoints (thread_id);
CREATE INDEX checkpoint_blobs_thread_id_idx ON app.checkpoint_blobs (thread_id);
CREATE INDEX checkpoint_writes_thread_id_idx ON app.checkpoint_writes (thread_id);

INSERT INTO app.checkpoint_migrations (v) SELECT generate_series(0, 9);

COMMENT ON TABLE app.checkpoints IS
    'LangGraph state of runs that are not finished (thread_id = run id); deleted when the run ends.';

-- app_writer may delete checkpoints (the backend removes them when a run ends),
-- but still not the run history itself (004).
GRANT SELECT ON app.checkpoint_migrations TO app_writer;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.checkpoints, app.checkpoint_blobs, app.checkpoint_writes TO app_writer;
