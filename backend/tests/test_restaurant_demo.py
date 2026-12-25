"""Tests for the restaurant demo generator (modules/demos/scripts/restaurant_demo.py). No database needed.

The generator must be deterministic (a day generated alone equals the same day in
a full load), produce consistent keys and relationships, contain the stories an
analysis should find, and the data quality issues the Data Quality Agent should catch.
"""

import datetime as dt
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules" / "demos" / "scripts"))

import restaurant_demo as demo  # noqa: E402


@pytest.fixture(scope="module")
def data():
    rows = demo.generate()
    return {table: [dict(zip(demo.TABLE_COLUMNS[table], row)) for row in rows[table]] for table in rows}


def test_same_seed_same_day_and_other_seed_other_day():
    master = demo.build_master()
    day = dt.date(2026, 5, 9)
    assert demo.generate_day(master, day).rows == demo.generate_day(demo.build_master(), day).rows
    assert demo.generate_day(master, day).rows != demo.generate_day(demo.build_master(7), day, seed=7).rows


def test_a_day_generated_alone_matches_the_full_load():
    day = dt.date(2025, 12, 3)
    full = demo.generate(demo.START, day)
    alone = demo.generate_day(demo.build_master(), day).rows
    for table in demo.DAILY_TABLES:
        assert [r for r in full[table] if _day_of(table, r) == day] == alone[table]


def _day_of(table, row):
    column = {"shifts": 3, "orders": 7, "reservations": 4}.get(table)
    if column is not None:
        value = row[column]
        return value if isinstance(value, dt.date) and not isinstance(value, dt.datetime) else value.date()
    order_id = row[1] if table == "payments" else row[0]
    return dt.datetime.strptime(str(order_id)[:8], "%Y%m%d").date()


def test_keys_are_unique(data):
    keys = {
        "orders": lambda r: r["order_id"],
        "order_items": lambda r: (r["order_id"], r["line_no"]),
        "payments": lambda r: r["payment_id"],
        "shifts": lambda r: r["shift_id"],
        "reservations": lambda r: r["reservation_id"],
        "staff": lambda r: r["staff_id"],
        "customers": lambda r: r["customer_id"],
    }
    for table, key in keys.items():
        values = [key(r) for r in data[table]]
        assert len(values) == len(set(values)), table


def test_relationships_hold(data):
    items = {r["item_id"] for r in data["menu_items"]}
    tables = {r["table_id"]: r["branch_id"] for r in data["dining_tables"]}
    staff = {r["staff_id"]: r for r in data["staff"]}
    joined = {r["customer_id"]: r["joined_on"] for r in data["customers"]}
    orders = {r["order_id"]: r for r in data["orders"]}
    on_shift = {(r["staff_id"], r["shift_date"]) for r in data["shifts"]}

    assert all(r["item_id"] in items and r["order_id"] in orders for r in data["order_items"])
    assert all(r["order_id"] in orders for r in data["payments"])
    for order in data["orders"]:
        day = order["opened_at"].date()
        if order["channel"] == "dine_in":
            assert tables[order["table_id"]] == order["branch_id"]
            waiter = staff[order["waiter_id"]]
            assert waiter["role"] == "waiter" and waiter["branch_id"] == order["branch_id"]
            assert (waiter["staff_id"], day) in on_shift
        else:
            assert order["table_id"] is None and order["waiter_id"] is None
        if order["customer_id"] is not None:
            assert joined[order["customer_id"]] <= day
        if order["closed_at"] is not None:
            assert order["closed_at"] > order["opened_at"]


def test_line_prices_follow_the_price_history(data):
    master = demo.build_master()
    for line in data["order_items"][:5000]:
        day = dt.datetime.strptime(str(line["order_id"])[:8], "%Y%m%d").date()
        assert Decimal(line["unit_price"]) * 100 == demo._price_on(master, line["item_id"], day)[0]


def test_no_personal_data(data):
    assert all(re.fullmatch(r"(SAB|YAS|KHT)-[MWCKD]\d{2}", r["staff_code"]) for r in data["staff"])
    assert set(data["customers"][0]) == {"customer_id", "joined_on", "segment", "birth_year"}


# -- stories ------------------------------------------------------------------------


def _completed(data, **filters):
    return [o for o in data["orders"] if o["status"] == "completed"
            and all(o[k] == v for k, v in filters.items())]


def test_story_khatai_dinner_falls_and_tables_stay_longer(data):
    def dinner_per_day(branch, start, end):
        n = sum(1 for o in _completed(data, branch_id=branch, channel="dine_in")
                if o["opened_at"].hour >= 18 and start <= o["opened_at"].date() <= end)
        return n / ((end - start).days + 1)

    spring = (dt.date(2026, 4, 1), dt.date(2026, 5, 31))
    autumn = (dt.date(2026, 10, 1), dt.date(2026, 11, 30))
    khatai = dinner_per_day(3, *autumn) / dinner_per_day(3, *spring)
    yasamal = dinner_per_day(2, *autumn) / dinner_per_day(2, *spring)
    assert khatai < 0.8 < 0.9 < yasamal

    def minutes(branch, start, end):
        values = [(o["closed_at"] - o["opened_at"]).total_seconds() / 60
                  for o in _completed(data, branch_id=branch, channel="dine_in")
                  if o["closed_at"] and start <= o["opened_at"].date() <= end]
        return sum(values) / len(values)

    assert minutes(3, *autumn) - minutes(3, *spring) > 12
    assert abs(minutes(2, *autumn) - minutes(2, *spring)) < 5


def test_story_beef_cost_rises_without_menu_price_change(data):
    history = defaultdict(list)
    for r in data["menu_price_history"]:
        history[r["item_id"]].append(r)
    beef = history[402]  # Beef lula kebab
    before = next(r for r in beef if r["valid_to"] == demo.BEEF_PRICE_RISE)
    after = next(r for r in beef if r["valid_from"] == demo.BEEF_PRICE_RISE)
    assert before["price"] == after["price"]
    assert Decimal(after["unit_cost"]) / Decimal(before["unit_cost"]) == pytest.approx(Decimal("1.25"), abs=0.01)
    assert len(history[401]) == 1  # lamb is not affected


def test_story_delivery_grows_and_is_cancelled_more(data):
    def delivery_share(month):
        orders = [o for o in data["orders"] if o["opened_at"].strftime("%Y-%m") == month]
        return sum(o["channel"] == "delivery" for o in orders) / len(orders)

    assert delivery_share("2025-12") < 0.12 < 0.19 < delivery_share("2026-11")

    def cancel_rate(channel):
        orders = [o for o in data["orders"] if o["channel"] == channel]
        return sum(o["status"] == "cancelled" for o in orders) / len(orders)

    assert cancel_rate("delivery") > 4 * cancel_rate("dine_in")


def test_story_friday_evening_no_shows(data):
    groups = defaultdict(Counter)
    for r in data["reservations"]:
        friday_evening = r["reserved_for"].weekday() == 4 and r["reserved_for"].hour >= 18
        groups[friday_evening][r["status"]] += 1
    rate = {k: c["no_show"] / sum(c.values()) for k, c in groups.items()}
    assert rate[True] > 2 * rate[False]


def test_seasons_and_holidays(data):
    def daily_orders(day):
        return sum(1 for o in data["orders"] if o["opened_at"].date() == day)

    assert daily_orders(dt.date(2025, 12, 31)) > 1.3 * daily_orders(dt.date(2025, 12, 24))
    assert daily_orders(dt.date(2026, 1, 1)) < 0.6 * daily_orders(dt.date(2026, 1, 8))
    terrace_tables = {r["table_id"] for r in data["dining_tables"] if r["area"] == "terrace"}
    terrace_months = {o["opened_at"].month for o in data["orders"] if o["table_id"] in terrace_tables}
    assert terrace_months <= {4, 5, 6, 7, 8, 9, 10}


# -- planted data quality issues ----------------------------------------------------------


def test_planted_quality_issues(data):
    outage_day, outage_branch = next(iter(demo.OUTAGES))
    assert not [o for o in data["orders"] if o["branch_id"] == outage_branch and o["opened_at"].date() == outage_day]
    assert [s for s in data["shifts"] if s["branch_id"] == outage_branch and s["shift_date"] == outage_day]

    assert 10 < sum(o["status"] == "completed" and o["closed_at"] is None for o in data["orders"]) < 100
    assert 5 < sum(line["quantity"] < 0 and not line["voided"] for line in data["order_items"]) < 100
    payments = Counter((p["order_id"], p["method"], p["amount"], p["paid_at"]) for p in data["payments"])
    assert 5 < sum(n > 1 for n in payments.values()) < 100
    uncosted = {r["item_id"] for r in data["menu_price_history"] if r["unit_cost"] is None}
    assert uncosted == {305, 806}


def test_payments_cover_completed_checks(data):
    paid = defaultdict(Decimal)
    seen = set()
    for p in data["payments"]:
        key = (p["order_id"], p["method"], p["amount"], p["paid_at"])
        if key not in seen:  # ignore the planted double payments
            paid[p["order_id"]] += Decimal(p["amount"])
            seen.add(key)
    for order in data["orders"][:20000]:
        if order["status"] == "cancelled":
            assert order["order_id"] not in paid
        else:
            assert paid[order["order_id"]] > 0
