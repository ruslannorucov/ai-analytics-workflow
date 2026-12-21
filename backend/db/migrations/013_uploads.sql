-- 013: Uploaded files (M1 Excel Agent). An Excel or CSV file becomes a dataset of
-- its own: every sheet is a table. The backend reads the file, masks personal data
-- (e-mails, phone numbers, card numbers, names) and stores the cleaned tables as a
-- compressed DuckDB database file. The original file is never stored.
--
--     app.uploads.id ('file_...')  =  app.analyses.dataset / app.runs.dataset of analyses about it

CREATE TABLE app.uploads (
    id                text PRIMARY KEY CHECK (id ~ '^file_[a-f0-9]{12}$'),
    name              text NOT NULL CHECK (length(name) BETWEEN 1 AND 60),
    filename          text NOT NULL CHECK (length(filename) BETWEEN 1 AND 200),
    size_bytes        integer NOT NULL CHECK (size_bytes > 0),
    profile           jsonb NOT NULL,
    data              bytea NOT NULL,
    data_bytes        integer GENERATED ALWAYS AS (octet_length(data)) STORED,
    created_at        timestamptz NOT NULL DEFAULT now(),
    hidden_at         timestamptz
);
CREATE INDEX ix_uploads_created_at ON app.uploads (created_at DESC) WHERE hidden_at IS NULL;

COMMENT ON TABLE app.uploads IS 'Uploaded Excel/CSV files as datasets: cleaned, masked tables; never the original file.';
COMMENT ON COLUMN app.uploads.profile IS
    'Tables (one per sheet) with row counts and columns: original header, type, masked personal data.';
COMMENT ON COLUMN app.uploads.data IS 'The tables as a DuckDB database file, zlib-compressed.';
COMMENT ON COLUMN app.uploads.size_bytes IS 'Size of the uploaded file in bytes.';

-- The backend stores and reads uploads and can remove them from the list (hidden_at).
-- The analytical role never reads them directly: agents query them through DuckDB.
GRANT SELECT, INSERT ON app.uploads TO app_writer;
GRANT UPDATE (hidden_at) ON app.uploads TO app_writer;
