# Oracle as a data source

The module `oracle` ([packages.md](packages.md)) lets a data source read an Oracle database. It is in the bank packages.
The agents, the approval, the checks and the dashboards are the same as with PostgreSQL.

```
CONNECTIONS__COLLECTIONS=oracle://collections_reader:password@db.example.internal:1521/SERVICE_NAME
```

| Part of the address | |
|---|---|
| port | 1521 when it is left out |
| `SERVICE_NAME` | the service name; for an old SID leave it out and write `?sid=NAME` |
| `?protocol=tcps` | TLS. With a certificate of the company's own: `&wallet_location=/certificates`, the folder with `ewallet.pem` |

**Oracle 12.1 or newer.** The driver is Oracle's own (`python-oracledb`) in its thin mode: only Python, no Oracle
Client in the image. Two things of old installations do not work with it, and the error message names them:

- Oracle's **native network encryption**, when the server requires it. TLS works.
- users whose password is stored only in the format of Oracle 10g. Setting the password again repairs that.

## The user and the views

A DBA makes them once for each team. The user can log in and read the views, nothing else:

```sql
CREATE USER collections_views NO AUTHENTICATION;        -- owns the views, nobody logs in with it (18c or newer)
CREATE VIEW collections_views.loans AS SELECT ... ;     -- without names, phone numbers, identity codes
COMMENT ON TABLE collections_views.loans IS 'One row per loan ...';
COMMENT ON COLUMN collections_views.loans.principal IS 'Outstanding principal in AZN';

CREATE PROFILE analytics_readers LIMIT SESSIONS_PER_USER 10;
CREATE USER collections_reader IDENTIFIED BY "..." PROFILE analytics_readers;
GRANT CREATE SESSION TO collections_reader;
GRANT SELECT ON collections_views.loans TO collections_reader;
```

The owner of the views needs `SELECT ... WITH GRANT OPTION` on the tables behind them. The limits of the profile and
Resource Manager hold for the platform too; in `V$SESSION` its `PROGRAM` is `ai-analytics-workflow`.

`./analytics.sh check-data` reports every right that is too much: a system privilege besides `CREATE SESSION`, a table the
user may change, a table it owns.

## The template

Names are written in lower case. SQL in it (metrics, verified queries, checks) is Oracle SQL:

```toml
schema = "collections_views"
connection = "collections"

[[metrics]]
name = "par30_pct"
view = "loans"
expression = "ROUND(100 * SUM(CASE WHEN days_past_due > 30 THEN principal ELSE 0 END) / NULLIF(SUM(principal), 0), 2)"
```

Verified queries matter more here than with PostgreSQL: they show the model the Oracle SQL of your data.

## How it works

[source.py](../backend/modules/oracle/source.py) is one more `DataSource` ([data-source-layer.md](data-source-layer.md)):

- **SQL**: the prompt of the SQL agent gets notes on Oracle (`TRUNC(d, 'MM')`, no `FILTER`, `FROM dual`). The guard reads and
  writes Oracle SQL, the limit becomes `FETCH FIRST n ROWS ONLY`.
- **Refused by the guard**, besides what it refuses everywhere: functions of packages (`UTL_HTTP`, `DBMS_...`, your own),
  sequences, database links (`loans@other`), functions written in the query.
- **Running**: a `READ ONLY` transaction that is always rolled back, a time limit, and a stop from the page reaches the
  database. After a table was loaded with `TRUNCATE`, Oracle refuses such a transaction for a second or two
  (ORA-01466); the query is tried again.
- **Values**: a `DATE` column where every time is midnight becomes days. Column names become lower case.
- **Dashboards** move and filter the dates of Oracle SQL ([date_sql.py](../backend/app/dashboards/date_sql.py)).

## Tests

[test_oracle.py](../backend/tests/test_oracle.py). Half of it needs an Oracle, for example the free one:

```
docker run -d -p 1521:1521 -e ORACLE_PASSWORD=ci-only gvenzl/oracle-free:slim-faststart
export ORACLE_ADMIN_URL=oracle://system:ci-only@localhost:1521/FREEPDB1
pip install -r modules/oracle/requirements.txt
python -m pytest tests/test_oracle.py
```

GitHub runs it on every pull request (job `oracle`). It was built against Oracle Database Free, not against 12c or 19c: the
first connection to such a database is a test of its own.
