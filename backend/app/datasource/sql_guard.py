"""SQL guard: decides whether a query may run, before it reaches the database.

The guard parses the SQL with sqlglot into a syntax tree (nothing is executed)
and checks it:

1. exactly one statement, and it is a SELECT (UNION/INTERSECT/EXCEPT and WITH included)
2. no data-changing or admin operation anywhere in the tree (INSERT, DELETE inside
   a WITH, SELECT INTO, FOR UPDATE locks, SET, COPY, ...)
3. no blocked functions (e.g. pg_sleep, dblink, set_config on PostgreSQL)
4. only allowlisted tables/views of the approved schema (CTE names are fine)
5. a LIMIT no larger than max_rows; the guard adds or lowers it when needed

A view with hidden columns (personal data) is replaced by a subquery without them:

    FROM bank_views.customers AS c
    FROM (SELECT customer_id, region FROM bank_views.customers) AS c

So the database itself does not know the hidden columns in the rest of the query: SELECT *, a
condition, a join or a whole row cannot reach them, however the SQL is written.

The checked tree is then printed back to SQL. That printed SQL is what runs, so
the database executes exactly what was validated, never the raw input text.

The guard is a second wall. The first is the database role itself (read-only,
SELECT on approved views only), which stops anything the guard might miss.
"""

import re
from collections.abc import Mapping, Sequence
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
# As the name of a column these need quotes (the reserved words of PostgreSQL, Oracle and DuckDB).
_RESERVED = frozenset("""
    access all analyse analyze and any array as asc asymmetric audit authorization between binary both by case cast
    check cluster collate collation column comment compress concurrently connect constraint create cross
    current_catalog current_date current_role current_schema current_time current_timestamp current_user date default
    deferrable delete desc distinct do drop else end except exclusive exists false fetch file for foreign freeze from
    full grant group having identified ilike immediate in increment index initial initially inner insert integer
    intersect into is isnull join lateral leading left level like limit localtime localtimestamp lock long
    maxextents minus mode modify natural not notnull nowait null number of offline offset on online only option or
    order outer overlaps pctfree placing primary prior public qualify raw references rename resource returning revoke
    right row rowid rownum rows select session session_user set share similar size smallint some start successful
    symmetric synonym sysdate system_user table tablesample then to trailing trigger true uid union unique unpivot
    update user using validate values varchar varchar2 variadic verbose view when whenever where window with
""".split())
FORBIDDEN_NODES = tuple(getattr(exp, name) for name in _FORBIDDEN_NODE_NAMES if hasattr(exp, name))


@dataclass(frozen=True)
class HiddenColumns:
    """A view with personal data: what a query may read of it, and what it may not."""

    visible: tuple[str, ...]
    hidden: tuple[str, ...]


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
        functions_of_packages: bool = True,
        free_tables: frozenset[str] = frozenset(),
        hidden_columns: Mapping[str, HiddenColumns] | None = None,
    ):
        self.dialect = dialect
        self.schema = schema.lower()
        self.allowed_tables = frozenset(t.lower() for t in allowed_tables)
        self.max_rows = max_rows
        self._hidden = {table.lower(): columns for table, columns in (hidden_columns or {}).items()}
        self.functions_of_packages = functions_of_packages
        self.free_tables = free_tables
        self.blocked_functions = frozenset(f.lower() for f in blocked_functions)
        self.blocked_function_prefixes = tuple(p.lower() for p in blocked_function_prefixes)

    def check(self, sql: str) -> GuardedQuery:
        """Return the guarded query, or raise QueryRejectedError explaining why not."""
        query = self._parse_single_select(sql)
        self._reject_forbidden_nodes(query)
        self._reject_blocked_functions(query)
        tables = self._check_tables(query)
        self._hide_columns(query, tables)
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
        if not self.functions_of_packages:
            # Without brackets a call looks like a column: some_package.function, some_sequence.nextval
            sources = {source.alias_or_name.lower() for source in query.find_all(exp.Table, exp.Subquery, exp.CTE)}
            for column in query.find_all(exp.Column):
                if column.table and column.table.lower() not in sources:
                    raise QueryRejectedError(
                        "name_not_allowed", f"{column.sql(dialect=self.dialect)[:80]}: there is no {column.table} in this query.")
            for call in query.find_all(exp.Dot):  # utl_http.request(...), owner.package.function(...), type(...).method()
                if call.find(exp.Func):
                    raise QueryRejectedError(
                        "function_not_allowed", f"{call.sql(dialect=self.dialect)[:80]}: functions of packages are not allowed.")

    def _check_tables(self, query: exp.Expression) -> set[str]:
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
            if not schema and not table.catalog and _is_with_query(table):
                continue
            if not schema and not table.catalog and name in self.free_tables:
                continue
            qualified = ".".join(part for part in (table.catalog, table.db, table.name) if part)
            if table.catalog or (schema and schema != self.schema) or name not in self.allowed_tables:
                raise QueryRejectedError(
                    "table_not_allowed",
                    f"{qualified} is not an approved table/view. Allowed in schema {self.schema}: "
                    f"{', '.join(sorted(self.allowed_tables)) or 'none'}.",
                )
            used.add(name)
        return used

    def _hide_columns(self, query: exp.Expression, tables: set[str]) -> None:
        if not self._hidden:
            return
        for cte in query.find_all(exp.CTE):
            # Which of the two a name means depends on where it stands, so it may mean only one.
            if cte.alias_or_name.lower() in self._hidden:
                raise QueryRejectedError(
                    "name_not_allowed",
                    f"{cte.alias_or_name} is the name of an approved view; give the WITH query another name.")
        self._explain_hidden(query, tables)
        for table in list(query.find_all(exp.Table)):
            columns = self._hidden.get(table.name.lower())
            if columns is None or _is_hidden_already(table, self._columns(columns.visible)):
                continue
            view = exp.Table(this=table.this.copy(), db=table.args.get("db"))
            alias = table.args.get("alias")
            subquery = exp.select(*self._columns(columns.visible)).from_(view).subquery(
                alias.copy() if alias else table.this.copy())
            for part in ("joins", "laterals", "pivots"):  # sqlglot hangs these on the table in "FROM (a JOIN b)"
                if table.args.get(part):
                    subquery.set(part, table.args[part])
            table.replace(subquery)
        for column in query.find_all(exp.Column):  # bank_views.customers.region: only the alias is left in front
            if column.args.get("db") is not None and column.table.lower() in self._hidden:
                column.set("db", None)

    def _columns(self, names: Sequence[str]) -> list[exp.Column]:
        return [_column(name, self.dialect) for name in names]

    def _explain_hidden(self, query: exp.Expression, tables: set[str]) -> None:
        """Say it before a person approves the query. Only an explanation: what is not noticed here
        still fails, because the database does not find the column."""
        sources: dict[str, set[str]] = {}
        for source in query.find_all(exp.Table, exp.Subquery, exp.CTE):
            name = source.name.lower() if isinstance(source, exp.Table) else ""
            sources.setdefault(source.alias_or_name.lower(), set()).add(name)
        only = next(iter(tables)) if len(tables) == 1 else ""
        aliases = {alias.alias.lower() for alias in query.find_all(exp.Alias)}
        for column in query.find_all(exp.Column):
            read_from = sources.get(column.table.lower(), set()) if column.table else {only}
            view = next(iter(read_from)) if len(read_from) == 1 else ""
            if view in self._hidden and column.name.lower() in map(str.lower, self._hidden[view].hidden) and (
                    column.table or column.name.lower() not in aliases):
                raise QueryRejectedError(
                    "column_hidden", f"{view}.{column.name.lower()} holds personal data and is hidden. No query can use it.")

    def _apply_limit(self, query: exp.Expression) -> tuple[exp.Expression, int, bool]:
        current = _literal_limit(query.args.get("limit"))
        if current is not None and current <= self.max_rows:
            return query, current, False
        return query.limit(self.max_rows), self.max_rows, True


def _is_with_query(table: exp.Table) -> bool:
    """Whether this name means a WITH query of the statement and not a table of the database.

    WITH a AS (SELECT * FROM a) reads the table a: a WITH query is only known to the ones after it and
    to the SELECT it belongs to, unless it is RECURSIVE. "A" in quotes is another name than a.
    """
    name, inside = _exact_name(table.this), table
    while inside.parent is not None:
        inside, came_from = inside.parent, inside
        if isinstance(inside, exp.With):
            known = inside.expressions if inside.args.get("recursive") else inside.expressions[:came_from.index]
        elif isinstance(own := inside.args.get("with_"), exp.With) and own is not came_from:
            known = own.expressions
        else:
            continue
        if any(_exact_name(cte.args["alias"].this) == name for cte in known):
            return True
    return False


def _exact_name(identifier: exp.Expression) -> str:
    return identifier.name if identifier.args.get("quoted") else identifier.name.lower()


def _is_hidden_already(table: exp.Table, visible: Sequence[exp.Column]) -> bool:
    """SQL that passed the guard runs again, e.g. every day on a dashboard: it must not grow.

    Exactly what _hide_columns writes, nothing else: an alias with a list of columns, a condition or a
    join in it could show a hidden column under another name.
    """
    select = table.find_ancestor(exp.Select)
    source = select and select.args.get("from_")
    return bool(source and source.this is table and isinstance(select.parent, exp.Subquery)
                and _filled(table) <= {"this", "db"} and _filled(select) == {"expressions", "from_"}
                and select.expressions == list(visible))


def _filled(node: exp.Expression) -> set[str]:
    return {name for name, value in node.args.items() if value}


def _column(name: str, dialect: str) -> exp.Column:
    quoted = not re.fullmatch(r"[a-z_][a-z0-9_]*", name) or name in _RESERVED
    if quoted and dialect == "oracle" and name == name.lower():
        name = name.upper()  # in quotes Oracle wants the name as it stores it (modules/oracle/source.py, _name)
    return exp.column(exp.to_identifier(name, quoted=quoted))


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
