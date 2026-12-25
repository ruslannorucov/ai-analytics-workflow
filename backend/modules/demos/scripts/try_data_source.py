"""Phase 2 demo: use the Data Source Layer the way an AI agent will.

Usage (from the backend/ folder):
    python modules/demos/scripts/try_data_source.py

Shows:
1. the schema the agents see (approved views with descriptions)
2. a real analytical query, with the SQL that actually ran
3. queries the SQL guard refuses, and why
"""

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.config import ConfigError, get_settings  # noqa: E402
from app.datasets import DatasetError  # noqa: E402
from app.datasource import DataSourceError, QueryRejectedError, create_data_source  # noqa: E402

DELIVERY_QUERY = """
SELECT purchase_month,
       count(*)                          AS delivered,
       round(100.0 * avg(is_late::int), 1) AS late_pct,
       round(avg(delivery_days), 1)      AS avg_days
FROM order_delivery
WHERE order_status = 'delivered'
  AND order_delivered_customer_date IS NOT NULL
  AND purchase_month >= '2018-01-01'
GROUP BY purchase_month
ORDER BY purchase_month
"""

REFUSED_QUERIES = [
    "DELETE FROM orders",
    "SELECT * FROM olist.orders",
    "SELECT pg_sleep(60)",
    "SELECT * FROM orders; DROP VIEW orders",
    "WITH gone AS (DELETE FROM orders RETURNING *) SELECT * FROM gone",
]


def main() -> int:
    logging.getLogger("app").setLevel(logging.ERROR)  # the demo prints its own results
    try:
        source = create_data_source(get_settings().data_source_settings("ecommerce"))  # the Olist examples below
    except (ConfigError, DataSourceError, DatasetError) as exc:
        print(f"[FAIL] {exc}")
        return 1

    with source:
        print(f"Connected as {source.describe()}\n")
        try:
            schema = source.get_schema()
        except DataSourceError as exc:
            print(f"[FAIL] {exc}")
            return 1

        print("== 1. Schema the agents see ==")
        for table in schema.tables:
            print(f"  {schema.schema}.{table.name:<20} {len(table.columns):>2} columns")
        print(f"\n  The LLM gets it as text ({len(schema.to_prompt()):,} characters). First lines:\n")
        print("    " + "\n    ".join(schema.to_prompt().splitlines()[:6]) + "\n")

        print("== 2. Analytical query ==")
        result = source.execute_query(DELIVERY_QUERY)
        print("  SQL that ran (after the guard):\n")
        print("    " + result.sql.replace("\n", "\n    ") + "\n")
        print(f"  {result.row_count} rows in {result.duration_ms} ms (row limit {result.row_limit})\n")
        print("  " + " | ".join(result.columns))
        for row in result.rows:
            print("  " + " | ".join(str(value) for value in row))

        print("\n== 3. Queries the guard refuses ==")
        for sql in REFUSED_QUERIES:
            try:
                source.execute_query(sql)
                print(f"  [FAIL] allowed: {sql}")
                return 1
            except QueryRejectedError as exc:
                print(f"  [ OK ] {sql}\n         -> {exc.code}: {exc.message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
