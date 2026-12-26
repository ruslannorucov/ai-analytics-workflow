"""Load the trial bank up to yesterday, or do nothing when it is already there.

Usage (from the backend/ folder, after setup_database.py):
    python modules/trial_bank/scripts/load_bank.py                    # up to yesterday
    python modules/trial_bank/scripts/load_bank.py --until 2026-12-24 # up to another day

The data comes from bank_data.py: synthetic, but deterministic, so the past stays the same when
later days are added. The whole data is written in one transaction: a failure leaves the
previous data, and nobody sees a half-loaded bank. Connects with DATABASE_ADMIN_URL.
"""

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import bank_data  # noqa: E402
from db_common import connect, load_env  # noqa: E402


def load(conn, until: dt.date) -> None:
    rows = bank_data.generate(until)
    tables = sql.SQL(", ").join(sql.Identifier("trial_bank", table) for table in bank_data.TABLES)
    with conn.transaction():
        conn.execute(sql.SQL("TRUNCATE {}").format(tables))
        for table in bank_data.TABLES:
            columns = sql.SQL(", ").join(map(sql.Identifier, bank_data.TABLE_COLUMNS[table]))
            statement = sql.SQL("COPY trial_bank.{} ({}) FROM STDIN").format(sql.Identifier(table), columns)
            with conn.cursor() as cur, cur.copy(statement) as copy:
                for row in rows[table]:
                    copy.write_row(row)
    conn.execute(sql.SQL("ANALYZE {}").format(tables))  # so the views get good query plans


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--until", type=dt.date.fromisoformat, default=dt.date.today() - dt.timedelta(days=1),
                        help="the last day of the data (YYYY-MM-DD); yesterday when it is not given")
    until = parser.parse_args().until
    started = time.perf_counter()
    with connect("DATABASE_ADMIN_URL", autocommit=True) as conn:
        loaded = conn.execute("SELECT max(until) FROM trial_bank.loaded").fetchone()[0]
        if loaded == until:
            print(f"[SKIP] trial bank: already loaded up to {until}")
            return 0
        load(conn, until)
        loans = conn.execute("SELECT count(*) FROM trial_bank.loans").fetchone()[0]
    print(f"[ OK ] trial bank: {loans:,} loans, up to {until} ({time.perf_counter() - started:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
