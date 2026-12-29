# Data Source Layer (Phase 2)

The Data Source Layer is the only way agents reach a database. Agents never get a
connection, a driver or a URL: they get a `DataSource` object with a small contract.

```
Agent (Phase 4)
   |  get_schema() / validate_query(sql) / execute_query(sql)
   v
DataSource (interface, backend/app/datasource/base.py)
   |-- SqlGuard (sqlglot)        checks the SQL before anything runs
   |-- PostgresDataSource        SQLAlchemy Core + psycopg, read-only transaction
   |-- OracleDataSource          module oracle (oracle.md)
   v
PostgreSQL / Supabase, role analytics_reader, schema analytics
```

## The contract

| Method | What it does |
|---|---|
| `get_schema()` | Approved tables/views with column types and the `COMMENT` descriptions from Phase 1. `SchemaInfo.to_prompt()` renders them as text for the LLM. |
| `validate_query(sql)` | Runs the SQL guard only and returns a `GuardedQuery` (the SQL that would run, tables read, row limit). Used by the human approval step (Phase 4 to 6). |
| `execute_query(sql, cancel)` | Validates, then runs read-only with a row limit and timeout. `cancel` (optional) is the `CancelToken` of a run: stopping the run interrupts the query (`RunCancelledError`). Returns a `QueryResult` (columns, rows, duration, `hit_row_limit`). |

`execute_query` always calls the guard first. Database-specific subclasses only
implement `_load_schema` and `_run`, so no implementation can skip the guard.

Errors are all `DataSourceError` subclasses with password-free messages:
`QueryRejectedError` (with a `code` such as `table_not_allowed`), `QueryTimeoutError`,
`QueryExecutionError`, `DataSourceConnectionError`, `DataSourceConfigError`.
An agent can send a rejection message back to the LLM to fix its SQL.

## SQL guard rules

1. Exactly one statement, and it is a `SELECT` (with `WITH`, `UNION`, subqueries).
2. No data-changing or admin operation anywhere in the tree: `INSERT/UPDATE/DELETE`
   (also inside `WITH`), `SELECT ... INTO`, `FOR UPDATE`, `SET`, `COPY`, DDL, ...
3. No blocked functions. PostgreSQL: `pg_*` (e.g. `pg_sleep`, `pg_read_file`),
   `lo_*`, `dblink*`, `set_config`, sequences, `query_to_xml` and friends.
4. Only allowlisted views of the approved schema. Other schemas (`olist`, `app`,
   `pg_catalog`, `information_schema`) and table functions are refused.
5. `LIMIT` at most `SQL_MAX_ROWS`; the guard adds or lowers it.
6. No personal column ([datasets.md](datasets.md#personal-data)). A view that has some is replaced by a
   subquery with its other columns, so the rest of the statement cannot reach them in any form
   (`SELECT *`, a whole row, `row_to_json`, a join, a condition):

   ```sql
   SELECT * FROM customers c
   SELECT * FROM (SELECT customer_id, segment, ... FROM customers) AS c LIMIT 1000
   ```

   A query that names such a column is refused with `column_hidden` and the reason.

The guard prints the checked syntax tree back to SQL, and that SQL is what runs.
The database never receives the raw text, only what was validated.

## Execution controls (PostgreSQL)

Each query runs in its own transaction:

```
SET TRANSACTION READ ONLY
set_config('statement_timeout', '<SQL_TIMEOUT_SECONDS>s', true)   -- SET LOCAL
set_config('search_path', '<the dataset schema>', true)
<guarded SQL>
ROLLBACK
```

These sit on top of the Phase 1 role rules, so there are four independent layers:
role privileges, role session defaults, the SQL guard with per-query controls,
and (Phase 4 to 6) human approval. `tests/test_postgres_datasource.py` bypasses the
guard on purpose and shows the role still refuses writes and raw tables.

## DuckDB (uploaded files)

M1 PR 6: an uploaded Excel or CSV file is stored as a DuckDB database file (schema
`upload`, one table per sheet). `DuckDbDataSource` (`app/datasource/duckdb.py`)
opens it inside the API process; there is no server and no network.

| Wall | PostgreSQL | DuckDB |
|---|---|---|
| Read-only | role privileges, `READ ONLY` transaction | file opened `read_only=True` |
| Other data | no grants on other schemas | `enable_external_access = false`: no other files, URLs or extensions (`read_csv('/etc/passwd')`, `httpfs`) |
| Settings | role defaults | `lock_configuration = true`: a query cannot switch the walls off |
| SQL guard | one `SELECT` on approved views, `LIMIT` | same, and file, settings and catalog functions refused (`read_*`, `glob`, `getenv`, `duckdb_*`, `pragma_*`, `query`, ...) |
| Timeout | `statement_timeout` | a timer interrupts the query |
| Stop by a person | cancel request over a second connection | `interrupt()` |

`tests/test_uploads.py` runs forbidden statements past the guard and shows that
DuckDB itself refuses them.

The dataset catalog writes the file to a temporary directory the first time a run
needs it and keeps up to 20 files open (least recently used closed first).

## Configuration

The layer itself reads no environment variables: it receives a `DataSourceSettings`
object. The application builds one per dataset from its settings and the
dataset's template (`app/datasets/catalog.py`, `Settings.data_source_settings`,
see [datasets.md](datasets.md)), so a future version can build it from a stored
company connection instead.

| Variable | Default | Meaning |
|---|---|---|
| `ANALYTICS_DATABASE_URL` | required | URL of the read-only role. The scheme picks the implementation (`postgresql://`, with the module `oracle` also `oracle://`). |
| `schema` in the dataset template | - | Schema with the approved views (M1: was `ANALYTICS_SCHEMA`). |
| `allowed_views` in the dataset template | all readable views | Optional allowlist (M1: was `ANALYTICS_ALLOWED_TABLES`). |
| `SQL_MAX_ROWS` | `1000` | Most rows one query returns. |
| `SQL_TIMEOUT_SECONDS` | `30` | Per-query timeout. |

## Adding another database

0. Another PostgreSQL needs no code: a connection and a template ([teams.md](teams.md#a-database-user-for-each-team)).
1. Write a subclass of `DataSource` with `database_type`, `sql_dialect` (sqlglot dialect), its
   blocked functions, `sql_notes` for the SQL agent, `_load_schema` and `_run`. The example is
   [Oracle](oracle.md).
2. Put it into a module: `source.py` with `DATA_SOURCE_TYPES`, named by `data_sources` in `module.toml`,
   and its driver in the `requirements.txt` of the module. Only the packages with this module have it.
3. Create a read-only user and approved views in that database, as in Phase 1.

Agents and the API do not change.

## Try it and test it

From `backend/`, with `ANALYTICS_DATABASE_URL` set and the Phase 1 data loaded:

```
pip install -r requirements-dev.txt
python modules/demos/scripts/try_data_source.py   # schema, a real query, refused queries
python -m pytest                    # guard unit tests + database tests
```

The guard tests need no database. The database tests are skipped when the
database URLs are not set.
