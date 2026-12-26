-- 030: The activity log: who did what, and when (app/audit).
--
-- One row per action. The application may add rows and read them. It cannot change or delete
-- one, and it cannot choose their time: the grants below leave that out. The only way to
-- remove rows is app.prune_audit_log, which keeps at least a year and leaves a row of its own.
--
-- There is no foreign key: a row describes the moment, whatever happens later to the person
-- or the analysis. That is why it has copies of their names.

CREATE TABLE app.audit_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at           timestamptz NOT NULL DEFAULT now(),
    user_id      uuid,
    user_name    text NOT NULL,
    user_email   text,
    user_role    text,
    action       text NOT NULL,
    outcome      text NOT NULL DEFAULT 'done' CHECK (outcome IN ('done', 'refused', 'failed')),
    target_type  text,
    target_id    text,
    target_name  text,
    details      jsonb NOT NULL DEFAULT '{}',
    address      text
);
CREATE INDEX ix_audit_log_at ON app.audit_log (at);
CREATE INDEX ix_audit_log_user ON app.audit_log (user_id, id);

COMMENT ON TABLE app.audit_log IS 'Who did what, and when. Rows are only added.';
COMMENT ON COLUMN app.audit_log.user_id IS 'NULL: nobody was logged in, or the platform did it itself (user_name says which).';
COMMENT ON COLUMN app.audit_log.action IS 'A name of app/audit/actions.py, e.g. sql.approved.';
COMMENT ON COLUMN app.audit_log.outcome IS 'done; refused: not allowed, or a wrong password; failed: an error of the server.';
COMMENT ON COLUMN app.audit_log.details IS 'What the action was about: the question, the SQL, the file, the old and the new role.';
COMMENT ON COLUMN app.audit_log.address IS 'The network address the request came from.';

GRANT SELECT ON app.audit_log TO app_writer;
GRANT INSERT (user_id, user_name, user_email, user_role, action, outcome, target_type, target_id, target_name,
              details, address) ON app.audit_log TO app_writer;

-- Runs with the rights of the owner of the table, so the application can call it without
-- having the right to delete.
CREATE FUNCTION app.prune_audit_log(keep_months integer) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
DECLARE
    oldest_kept timestamptz;
    removed bigint;
BEGIN
    IF keep_months IS NULL OR keep_months < 12 THEN
        RAISE EXCEPTION 'The activity log is kept for at least 12 months.';
    END IF;
    oldest_kept := pg_catalog.now() - pg_catalog.make_interval(months => keep_months);
    DELETE FROM app.audit_log WHERE at < oldest_kept;
    GET DIAGNOSTICS removed = ROW_COUNT;
    IF removed > 0 THEN
        INSERT INTO app.audit_log (user_name, action, details)
        VALUES ('The platform', 'log.pruned',
                pg_catalog.jsonb_build_object('removed', removed, 'keep_months', keep_months, 'before', oldest_kept));
    END IF;
    RETURN removed;
END $$;

REVOKE EXECUTE ON FUNCTION app.prune_audit_log(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.prune_audit_log(integer) TO app_writer;
