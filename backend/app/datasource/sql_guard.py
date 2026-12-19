"""SQL guard: decides whether a query may run, before it reaches the database.

The guard parses the SQL with sqlglot into a syntax tree (nothing is executed)
and checks it:

1. exactly one statement, and it is a SELECT (UNION/INTERSECT/EXCEPT and WITH included)
2. no data-changing or admin operation anywhere in the tree (INSERT, DELETE inside
   a WITH, SELECT INTO, FOR UPDATE locks, SET, COPY, ...)
3. no blocked functions (e.g. pg_sleep, dblink, set_config on PostgreSQL)
4. only allowlisted tables/views of the approved schema (CTE names are fine)
5. a LIMIT no larger than max_rows; the guard adds or lowers it when needed

The checked tree is then printed back to SQL. That printed SQL is what runs, so
the database executes exactly what was validated, never the raw input text.

The guard is a second wall. The first is the database role itself (read-only,
SELECT on approved views only), which stops anything the guard might miss.
"""

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError, TokenError

from .errors import QueryRejectedError

# Node types that change data, change settings or lock rows. Looked up by name so
# the list keeps working if a future sqlglot version renames or drops one of them.
_FORBIDDEN_NODE_NAMES = (
    "Insert", "Update", "Delete", "Merge", "Copy", "Create", "Drop", "Alter",
    "TruncateTable", "Grant", "Command", "Set", "Transaction", "Commit", "Rollback",
    "Into", "Lock", "Use", "Analyze",
)
FORBIDDEN_NODES = tuple(getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name))


@dataclass(frozen=True)
class GuardedQuery:
    """A query that passed the guard, ready to run."""

    original_sql: str
    sql: str  # the SQL that will run: re-printed from the checked tree, with LIMIT
    tables: tuple[str, ...]  # approved tables/views it reads
    row_limit: int  # most rows it can return
    limit_added_by_guard: bool  # True when the guard added or lowered the LIMIT


class SqlGuard:
    def __init__(
        self,
        *,
        dialect: str,
        schema: str,
        allowed_tables: list[str],
        max_rows: int,
        blocked_functions: frozenset[str] = frozenset(),
        blocked_function_prefixes: tuple[str, ...] = (),
    ):
        self.dialect = dialect
        self.schema = schema.lower()
        self.allowed_tables = frozenset(t.lower() for t in allowed_tables)
        self.max_rows = max_rows
        self.blocked_functions = frozenset(f.lower() for f in blocked_functions)
        self.blocked_function_prefixes = tuple(p.lower() for p in blocked_function_prefixes)

    def check(self, sql: str) -> GuardedQuery:
        """Return the guarded query, or raise QueryRejectedError explaining why not."""
        query = self._parse_single_select(sql)
        self._reject_forbidden_nodes(query)
        self._reject_blocked_functions(query)
        tables = self._check_tables(query)
        query, row_limit, limit_added = self._apply_limit(query)
        return GuardedQuery(
            original_sql=sql,
            sql=query.sql(dialect=self.dialect, pretty=True),
            tables=tuple(sorted(tables)),
            row_limit=row_limit,
            limit_added_by_guard=limit_added,
        )

    # -- checks --------------------------------------------------------------

    def _parse_single_select(self, sql: str) -> exp.Expression:
        if not sql or not sql.strip():
            raise QueryRejectedError("empty_query", "The query is empty.")
        try:
            parsed = sqlglot.parse(sql, read=self.dialect)
            # Empty statements and a comment after the last ";" are not statements.
            statements = [s for s in parsed if s is not None and not isinstance(s, exp.Semicolon)]
        except (ParseError, TokenError) as exc:
            first_line = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
            raise QueryRejectedError("parse_error", f"The SQL could not be parsed: {first_line}") from None
        if not statements:
            raise QueryRejectedError("empty_query", "The query contains no SQL statement.")
        if len(statements) != 1:
            raise QueryRejectedError(
                "multiple_statements", f"Exactly one statement is allowed, found {len(statements)}."
            )
        query = statements[0]
        if not isinstance(query, (exp.Select, exp.SetOperation)):
            raise QueryRejectedError(
                "not_select", f"Only SELECT queries are allowed, got {_statement_kind(query)}."
            )
        return query

    def _reject_forbidden_nodes(self, query: exp.Expression) -> None:
        for node in query.walk():
            if isinstance(node, FORBIDDEN_NODES):
                label = "SELECT ... INTO" if isinstance(node, exp.Into) else _statement_kind(node)
                if isinstance(node, exp.Lock):
                    label = "row locking (FOR UPDATE/SHARE)"
                raise QueryRejectedError("forbidden_operation", f"{label} is not allowed in analytical queries.")

    def _reject_blocked_functions(self, query: exp.Expression) -> None:
        for func in query.find_all(exp.Func):
            name = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()
            if name in self.blocked_functions or name.startswith(self.blocked_function_prefixes):
                raise QueryRejectedError("function_not_allowed", f"The function {name}() is not allowed.")

    def _check_tables(self, query: exp.Expression) -> set[str]:
        cte_names = {cte.alias_or_name.lower() for cte in query.find_all(exp.CTE)}
        used: set[str] = set()
        for table in query.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                raise QueryRejectedError(
                    "table_not_allowed",
                    f"Reading from a function ({table.this.sql(dialect=self.dialect)}) is not allowed; "
                    "use the approved tables/views.",
                )
            name = table.name.lower()
            schema = table.db.lower()
            if not schema and not table.catalog and name in cte_names:
                continue  # a WITH subquery defined in this statement
            qualified = ".".join(part for part in (table.catalog, table.db, table.name) if part)
            if table.catalog or (schema and schema != self.schema) or name not in self.allowed_tables:
                raise QueryRejectedError(
                    "table_not_allowed",
                    f"{qualified} is not an approved table/view. Allowed in schema {self.schema}: "
                    f"{', '.join(sorted(self.allowed_tables)) or 'none'}.",
                )
            used.add(name)
        return used

    def _apply_limit(self, query: exp.Expression) -> tuple[exp.Expression, int, bool]:
        current = _literal_limit(query.args.get("limit"))
        if current is not None and current <= self.max_rows:
            return query, current, False
        return query.limit(self.max_rows), self.max_rows, True


def _literal_limit(node: exp.Expression | None) -> int | None:
    """The row count of LIMIT n / FETCH FIRST n ROWS, or None if absent or not a number."""
    if isinstance(node, exp.Limit):
        value = node.expression
    elif isinstance(node, exp.Fetch):
        value = node.args.get("count")
    else:
        return None
    if isinstance(value, exp.Literal) and not value.is_string and value.this.isdigit():
        return int(value.this)
    return None


def _statement_kind(node: exp.Expression) -> str:
    if isinstance(node, exp.Command):
        return str(node.this).upper()
    return type(node).__name__.upper()
