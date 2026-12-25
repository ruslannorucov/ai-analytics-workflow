"""Tests for the generator of the trial bank (modules/trial_bank/scripts/bank_data.py). No database needed.

The past must stay the same when days are added, the money must add up, and the stories and the
data quality issues an analysis should find must be in the data.
"""

import datetime as dt
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules" / "trial_bank" / "scripts"))

import bank_data as bank  # noqa: E402

END = dt.date(2026, 12, 24)


def _tables(end: dt.date) -> dict[str, list[dict]]:
    rows = bank.generate(end)
    return {table: [dict(zip(bank.TABLE_COLUMNS[table], row, strict=True)) for row in rows[table]] for table in rows}


@pytest.fixture(scope="module")
def data():
    return _tables(END)


def share(rows, condition) -> float:
    rows = list(rows)
    return sum(1 for row in rows if condition(row)) / len(rows)


# -- the past does not change ---------------------------------------------------------------


@pytest.mark.parametrize("earlier", [dt.date(2025, 11, 30), dt.date(2026, 11, 13)])
def test_new_days_do_not_change_the_past(data, earlier):
    before = _tables(earlier)
    for table in ("payments", "contacts"):  # also the keys, which follow the order of time
        assert before[table] == data[table][:len(before[table])], table
        when = "paid_at" if table == "payments" else "contacted_at"
        assert before[table][-1][when].date() <= earlier < data[table][len(before[table])][when].date()
    ends = {row["as_of"] for row in before["month_ends"]} - {earlier}  # the newest day is a month end only by chance
    assert ends and [r for r in before["month_ends"] if r["as_of"] in ends] == [
        r for r in data["month_ends"] if r["as_of"] in ends]
    loans = {row["loan_id"]: row for row in data["loans"]}
    fixed = ("customer_id", "branch_id", "product", "sales_channel", "amount", "annual_rate", "disbursed_on", "due_day")
    assert all(row[name] == loans[row["loan_id"]][name] for row in before["loans"] for name in fixed)
    kept = {row["promise_id"]: row for row in data["promises"]}
    assert all(row == kept[row["promise_id"]] for row in before["promises"] if row["status"] != "open")


def test_another_seed_is_another_bank():
    end = dt.date(2025, 1, 31)
    assert bank.generate(end) == bank.generate(end) != bank.generate(end, seed=7)


def test_the_data_starts_in_2025():
    with pytest.raises(ValueError, match="2025-01-01"):
        bank.generate(dt.date(2024, 12, 31))


# -- the tables fit together ----------------------------------------------------------------


def test_keys_and_relationships(data):
    keys = {"customers": "customer_id", "loans": "loan_id", "payments": "payment_id", "contacts": "contact_id",
            "promises": "promise_id", "collectors": "collector_id", "branches": "branch_id"}
    ids = {table: {row[key] for row in data[table]} for table, key in keys.items()}
    for table in keys:
        assert len(ids[table]) == len(data[table]), table
    assert {row["customer_id"] for row in data["loans"]} == ids["customers"]
    for table in ("installments", "payments", "contacts", "promises", "month_ends"):
        assert {row["loan_id"] for row in data[table]} <= ids["loans"], table
    contacts = {row["contact_id"]: row for row in data["contacts"]}
    assert all(contacts[row["contact_id"]]["result"] == "promise" for row in data["promises"])


def test_only_collectors_at_work_make_contacts(data):
    staff = {row["collector_id"]: row for row in data["collectors"]}
    for row in data["contacts"]:
        person, day = staff[row["collector_id"]], row["contacted_at"].date()
        assert person["hired_on"] <= day and (person["left_on"] is None or day <= person["left_on"])
        assert person["team"] == ("early" if row["days_past_due"] <= 30 else "late" if row["days_past_due"] <= 90 else "legal")


def test_the_money_adds_up(data):
    """What the customers paid is what the installments received, for loans whose whole life is in the data."""
    new = {row["loan_id"]: row for row in data["loans"] if row["disbursed_on"] >= bank.START}
    paid, seen = defaultdict(Decimal), set()
    for row in data["payments"]:
        event = (row["loan_id"], row["paid_at"], row["amount"])
        if event not in seen:  # not the payments recorded twice
            seen.add(event)
            paid[row["loan_id"]] += Decimal(row["amount"])
        assert Decimal(row["overdue_part"]) <= Decimal(row["amount"])
        assert (row["days_past_due"] > 0) == (Decimal(row["overdue_part"]) > 0)
    received, principal = defaultdict(Decimal), defaultdict(Decimal)
    for row in data["installments"]:
        received[row["loan_id"]] += Decimal(row["paid_amount"])
        principal[row["loan_id"]] += min(Decimal(row["principal"]), Decimal(row["principal"]) + Decimal(row["interest"])
                                         - Decimal(row["paid_amount"]))
        full = Decimal(row["paid_amount"]) == Decimal(row["principal"]) + Decimal(row["interest"])
        assert full == (row["paid_on"] is not None)
    assert len(new) > 5000 and all(paid[loan_id] == received[loan_id] for loan_id in new)
    closed = [row for row in new.values() if row["closed_on"]]
    assert closed and all(principal[row["loan_id"]] == 0 for row in closed)


def test_a_loan_is_overdue_until_it_is_paid_or_written_off(data):
    newest = [row for row in data["month_ends"] if row["as_of"] == END]
    open_loans = {row["loan_id"] for row in data["loans"] if not row["closed_on"] and not row["written_off_on"]}
    assert {row["loan_id"] for row in newest} == open_loans
    assert all((row["days_past_due"] > 0) == (Decimal(row["overdue_amount"]) > 0) for row in data["month_ends"])
    assert max(row["days_past_due"] for row in data["month_ends"]) < bank.WRITE_OFF_DAYS
    # The overdue share does not fall away towards the end of the data.
    rates = [share((r for r in data["month_ends"] if r["as_of"] == day), lambda r: r["days_past_due"] > 90)
             for day in (dt.date(2026, 6, 30), END)]
    assert 0.8 < rates[1] / rates[0] < 1.6


# -- stories ---------------------------------------------------------------------------------


def _par30(data, day, channel) -> float:
    loans = {row["loan_id"] for row in data["loans"] if row["product"] == "cash_loan" and row["sales_channel"] == channel}
    rows = [row for row in data["month_ends"] if row["as_of"] == day and row["loan_id"] in loans]
    bad = sum(Decimal(row["outstanding_principal"]) for row in rows if row["days_past_due"] > 30)
    return float(100 * bad / sum(Decimal(row["outstanding_principal"]) for row in rows))


def test_story_partner_shops(data):
    may, november = dt.date(2026, 5, 31), dt.date(2026, 11, 30)
    assert _par30(data, november, "partner") > 2 * _par30(data, may, "partner")
    for channel in ("branch", "mobile_app"):
        assert _par30(data, november, channel) < 1.3 * _par30(data, may, channel)


def test_story_new_collectors(data):
    new = {row["collector_id"] for row in data["collectors"] if row["hired_on"] == bank.NEW_COLLECTORS_ON}
    late = {row["collector_id"] for row in data["collectors"] if row["team"] == "late"}
    contacts = {row["contact_id"]: row for row in data["contacts"]}
    promises = [(contacts[row["contact_id"]]["collector_id"], row["status"]) for row in data["promises"]
                if row["status"] != "open" and contacts[row["contact_id"]]["contacted_at"].date() >= bank.NEW_COLLECTORS_ON]
    kept = [share([status for who, status in promises if who in group], lambda status: status == "kept")
            for group in (new, late - new)]
    assert len(new) == 4 and kept[0] < 0.5 * kept[1]


def test_story_salary_day_and_auto_debit(data):
    auto_debit = {row["loan_id"]: row["auto_debit"] for row in data["loans"]}
    old = [row for row in data["installments"] if row["due_on"] < END - dt.timedelta(days=5)]

    def late(row):
        return ((row["paid_on"] or END) - row["due_on"]).days > 5

    after_20 = share((row for row in old if row["due_on"].day > 20), late)
    assert after_20 > 1.5 * share((row for row in old if row["due_on"].day <= 10), late)
    automatic = share((row for row in old if auto_debit[row["loan_id"]]), late)
    assert automatic < 0.5 * share((row for row in old if not auto_debit[row["loan_id"]]), late)


def test_story_hour_of_the_call(data):
    calls = [row for row in data["contacts"] if row["channel"] == "call"]
    answered = [share((row for row in calls if hours[0] <= row["contacted_at"].hour <= hours[1]),
                      lambda row: row["result"] != "no_answer") for hours in ((9, 11), (17, 19))]
    assert answered[1] > 1.3 * answered[0]


# -- planted data quality issues ---------------------------------------------------------------


def test_planted_quality_issues(data):
    payments = Counter((row["loan_id"], row["paid_at"], row["amount"]) for row in data["payments"])
    assert 50 < sum(count > 1 for count in payments.values()) < 500
    calls = {row["contacted_at"].date() for row in data["contacts"] if row["channel"] in ("call", "visit")}
    first, last = bank.OUTAGE
    workdays = {bank.START + dt.timedelta(days=n) for n in range((END - bank.START).days + 1)}
    silent = {day for day in workdays if day.weekday() < 5 and day not in calls}
    assert {first, last} <= silent and len(silent) <= 4
    assert 0 < share(data["contacts"], lambda row: row["result"] is None) < 0.05
    assert 0 < share(data["customers"], lambda row: row["income_band"] is None) < 0.06


def test_no_personal_data(data):
    assert set(data["customers"][0]) == {"customer_id", "segment", "birth_year", "region", "income_band", "customer_since"}
    assert set(data["collectors"][0]) == {"collector_id", "code", "team", "hired_on", "left_on"}
