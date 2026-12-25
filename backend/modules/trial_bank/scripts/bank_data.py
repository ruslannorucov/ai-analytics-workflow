"""Synthetic data of a fictional bank: consumer loans and the collection of overdue debt.
No real bank, customer or employee is in it.

The numbers are invented, but they hang together like in a real loan book: every loan has its
repayment schedule, customers pay early, late or stop paying, collectors call and visit them,
a customer promises to pay and keeps the promise or not, and a debt that stays unpaid for a year
is written off. Five stories are built in, so an analysis has something real to find (see
STORIES), and a few data quality problems, so the Data Quality Agent has something to catch
(see QUALITY_ISSUES).

Deterministic: every loan has its own random numbers, made from the seed and its key, and lives its
life in the order of time without knowing up to which day the data is asked for. So generate(end) is
always the beginning of generate(a later end): the past does not change when new days are added.

Only the standard library is used. Money is handled in whole qepik (1/100 AZN) and written as
decimal strings, so no rounding error enters the data.
"""

from __future__ import annotations

import calendar
import datetime as dt
import math
import random
from dataclasses import dataclass, field

SEED = 2026
FIRST_LOAN = dt.date(2023, 1, 2)  # the oldest loans of the book
START = dt.date(2025, 1, 1)  # payments, contacts and month ends are kept from here on
WRITE_OFF_DAYS = 360

STORIES = [
    "Partner shops: from May to August 2026 cash loans sold by partner shops were approved too easily. They stop "
    "paying in their first months far more often, so the overdue share of this channel more than doubles from the "
    "summer to the end of 2026, while it stays almost flat in the other channels.",
    "The late collection team: on 2026-10-01 four experienced collectors left and four new ones started. Their "
    "customers promise as often, but keep only about a third as many promises.",
    "Salary day: loans due after the 20th of the month become overdue clearly more often than those due by the 10th.",
    "Auto-debit: loans repaid by automatic debit become overdue about a third as often.",
    "The hour of the call: from 17:00 on customers answer much more often than in the morning.",
]
QUALITY_ISSUES = [
    "Some payments were recorded twice.",
    "On 2026-08-11 and 2026-08-12 the call centre system was down: no calls or visits were recorded.",
    "A few contacts have no result.",
    "Some customers have no income band.",
]

EASY_APPROVAL = (dt.date(2026, 5, 1), dt.date(2026, 8, 31))
NEW_COLLECTORS_ON = dt.date(2026, 10, 1)
OUTAGE = (dt.date(2026, 8, 11), dt.date(2026, 8, 12))

BRANCHES = [  # id, name, region, opened, weight
    (1, "Nasimi", "Baku", dt.date(2009, 4, 6), 24), (2, "Narimanov", "Baku", dt.date(2011, 9, 12), 20),
    (3, "Yasamal", "Baku", dt.date(2014, 3, 3), 16), (4, "Sumgait", "Absheron", dt.date(2012, 5, 21), 13),
    (5, "Ganja", "West", dt.date(2013, 10, 7), 11), (6, "Lankaran", "South", dt.date(2016, 6, 13), 6),
    (7, "Sheki", "North", dt.date(2018, 4, 16), 5), (8, "Guba", "North", dt.date(2019, 9, 2), 5),
]
REGION_OF = {branch[0]: branch[2] for branch in BRANCHES}

#: product: (weight, smallest and largest amount in AZN, step, terms in months, rates in %, monthly chance of trouble)
PRODUCTS = {
    "cash_loan": (65, 500, 15_000, 100, (12, 18, 24, 36), (19, 29), 0.030),
    "car_loan": (11, 8_000, 45_000, 500, (36, 48, 60), (14, 19), 0.017),
    "mortgage": (3, 40_000, 170_000, 1_000, (120, 180, 240, 300), (8, 12), 0.008),
    "micro_business": (21, 2_000, 40_000, 500, (12, 24, 36, 48), (20, 27), 0.025),
}
#: Part of the troubles in which the customer cannot pay (lost a job, lost the business), not only forgot.
HARDSHIP = {"cash_loan": 0.16, "car_loan": 0.13, "mortgage": 0.12, "micro_business": 0.17}
INCOME_RISK = {"under 600": 1.55, "600-1200": 1.15, "1200-2500": 0.8, "over 2500": 0.55}

#: code, team, hired, left. early: up to 30 days overdue, late: 31 to 90, legal: more than 90.
COLLECTORS = (
    [(f"E{n:02d}", "early", dt.date(2022, 1, 10) + dt.timedelta(days=97 * n), None) for n in range(1, 9)]
    + [(f"L{n:02d}", "late", dt.date(2021, 5, 3) + dt.timedelta(days=113 * n),
        NEW_COLLECTORS_ON - dt.timedelta(days=1) if n <= 4 else None) for n in range(1, 8)]
    + [(f"L{n:02d}", "late", NEW_COLLECTORS_ON, None) for n in range(8, 12)]
    + [(f"G{n:02d}", "legal", dt.date(2020, 9, 7) + dt.timedelta(days=211 * n), None) for n in range(1, 4)]
)

TABLE_COLUMNS = {
    "branches": ("branch_id", "name", "region", "opened_on"),
    "collectors": ("collector_id", "code", "team", "hired_on", "left_on"),
    "customers": ("customer_id", "segment", "birth_year", "region", "income_band", "customer_since"),
    "loans": ("loan_id", "customer_id", "branch_id", "product", "sales_channel", "amount", "annual_rate",
              "term_months", "disbursed_on", "due_day", "auto_debit", "closed_on", "written_off_on",
              "written_off_amount"),
    "installments": ("loan_id", "installment_no", "due_on", "principal", "interest", "paid_amount", "paid_on"),
    "payments": ("payment_id", "loan_id", "paid_at", "amount", "channel", "overdue_part", "days_past_due"),
    "contacts": ("contact_id", "loan_id", "collector_id", "contacted_at", "channel", "result", "days_past_due",
                 "overdue_amount"),
    "promises": ("promise_id", "contact_id", "loan_id", "due_on", "amount", "status", "paid_on"),
    "month_ends": ("as_of", "loan_id", "outstanding_principal", "overdue_amount", "days_past_due"),
    "loaded": ("until",),
}
TABLES = list(TABLE_COLUMNS)  # parents before children


def money(qepik: int) -> str:
    return f"{qepik // 100}.{qepik % 100:02d}"


def add_months(day: dt.date, months: int, due_day: int) -> dt.date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return dt.date(year, month + 1, due_day)  # due days end at 28


def month_ends(first: dt.date, end: dt.date) -> list[dt.date]:
    """The last day of every month from `first` on, and `end` itself for the month that is not over."""
    days = []
    day = first
    while True:
        last = day.replace(day=calendar.monthrange(day.year, day.month)[1])
        if last >= end:
            return [*days, end]
        days.append(last)
        day = last + dt.timedelta(days=1)


# -- loans -------------------------------------------------------------------------------


@dataclass
class Customer:
    customer_id: int
    segment: str
    birth_year: int
    region: str
    income_band: str
    since: dt.date
    income_known: bool


@dataclass
class Loan:
    loan_id: int
    customer: Customer
    branch_id: int
    product: str
    sales_channel: str
    amount: int
    rate: float
    term: int
    disbursed_on: dt.date
    due_day: int
    auto_debit: bool
    #: [due, principal, interest] of every installment
    schedule: list[tuple[dt.date, int, int]] = field(default_factory=list)


def _loans_on(day: dt.date, seed: int) -> int:
    """How many loans are paid out on this day: slowly growing, few on weekends, more before holidays."""
    rng = random.Random(f"{seed}:day:{day}")
    years = (day - FIRST_LOAN).days / 365
    expected = 11.5 * (1 + 0.13 * years) * (0.2 if day.weekday() >= 5 else 1.25)
    expected *= {12: 1.25, 3: 1.12, 1: 0.8, 8: 0.92}.get(day.month, 1.0)
    return max(0, round(rng.gauss(expected, math.sqrt(expected))))


def _sales_channel(rng: random.Random, day: dt.date, product: str) -> str:
    if product != "cash_loan":
        return "mobile_app" if product == "micro_business" and rng.random() < 0.15 else "branch"
    partner = 0.34 if EASY_APPROVAL[0] <= day <= EASY_APPROVAL[1] else 0.18
    mobile = min(0.25 + 0.06 * (day - FIRST_LOAN).days / 365, 0.5)
    x = rng.random()
    return "partner" if x < partner else "mobile_app" if x < partner + mobile else "branch"


def make_loans(end: dt.date, seed: int = SEED) -> list[Loan]:
    """Every loan paid out up to `end`, in the order of its key."""
    loans: list[Loan] = []
    customers: list[Customer] = []
    day = FIRST_LOAN
    while day <= end:
        for _ in range(_loans_on(day, seed)):
            loan_id = 100_001 + len(loans)
            rng = random.Random(f"{seed}:loan:{loan_id}")
            branch_id = rng.choices([b[0] for b in BRANCHES], [b[4] for b in BRANCHES])[0]
            product = rng.choices(list(PRODUCTS), [p[0] for p in PRODUCTS.values()])[0]
            if customers and rng.random() < 0.22:
                customer = customers[rng.randrange(len(customers))]
            else:
                customer = _new_customer(rng, 500_001 + len(customers), day, REGION_OF[branch_id], product)
                customers.append(customer)
            loans.append(_new_loan(rng, loan_id, customer, branch_id, product, day))
        day += dt.timedelta(days=1)
    return loans


def _new_customer(rng: random.Random, customer_id: int, day: dt.date, region: str, product: str) -> Customer:
    segment = ("business_owner" if product == "micro_business"
               else rng.choices(["salaried", "self_employed", "pensioner"], [70, 20, 10])[0])
    age = rng.randint(58, 70) if segment == "pensioner" else min(max(round(rng.gauss(38, 10)), 20), 65)
    weights = [42, 40, 15, 3] if segment == "pensioner" else [20, 42, 28, 10]
    return Customer(customer_id, segment, day.year - age, region, rng.choices(list(INCOME_RISK), weights)[0],
                    day - dt.timedelta(days=int(rng.random() ** 2 * 2500)), rng.random() >= 0.03)


def _new_loan(rng: random.Random, loan_id: int, customer: Customer, branch_id: int, product: str, day: dt.date) -> Loan:
    _, low, high, step, terms, rates, _ = PRODUCTS[product]
    amount = round(low * (high / low) ** min(max(rng.gauss(0.5, 0.21), 0), 1) / step) * step
    channel = _sales_channel(rng, day, product)
    auto_debit = rng.random() < {"mobile_app": 0.55, "branch": 0.32, "partner": 0.12}[channel]
    due_day = rng.choices([5, 10, 15, 20, 25, 28], [20, 22, 18, 14, 16, 10])[0]
    loan = Loan(loan_id, customer, branch_id, product, channel, amount * 100, round(rng.uniform(*rates) * 2) / 2,
                rng.choice(terms), day, due_day, auto_debit)
    loan.schedule = _schedule(loan)
    return loan


def _schedule(loan: Loan) -> list[tuple[dt.date, int, int]]:
    """Equal monthly installments; the last one takes the rounding."""
    monthly = loan.rate / 1200
    payment = round(loan.amount * monthly / (1 - (1 + monthly) ** -loan.term))
    first = 1 if add_months(loan.disbursed_on, 1, loan.due_day) >= loan.disbursed_on + dt.timedelta(days=20) else 2
    rows, balance = [], loan.amount
    for number in range(loan.term):
        due = add_months(loan.disbursed_on, first + number, loan.due_day)
        interest = round(balance * monthly)
        principal = balance if number == loan.term - 1 else payment - interest
        balance -= principal
        rows.append((due, principal, interest))
    return rows


# -- the life of a loan ------------------------------------------------------------------


@dataclass
class Payment:
    at: dt.datetime
    amount: int
    channel: str
    overdue_part: int
    dpd: int
    parts: list[tuple[int, int]]  # (index of the installment, amount)
    twice: bool = False


@dataclass
class Contact:
    at: dt.datetime
    collector: int
    channel: str
    result: str | None
    dpd: int
    overdue: int
    promise: tuple[dt.date, int, dt.date | None] | None = None  # due, amount, paid on


@dataclass
class Life:
    loan: Loan
    payments: list[Payment] = field(default_factory=list)
    contacts: list[Contact] = field(default_factory=list)
    written_off_on: dt.date | None = None


class _Simulation:
    """What happens to one loan, day by day while it is overdue and month by month otherwise."""

    def __init__(self, loan: Loan, seed: int, stop: dt.date):
        self.loan = loan
        self.rng = random.Random(f"{seed}:life:{loan.loan_id}")
        self.life = Life(loan)
        self.due = [principal + interest for _, principal, interest in loan.schedule]
        self.next = 0  # the first installment that is not fully paid
        self.paid_of_next = 0
        self.troubles = 0
        self.stop = stop  # nothing after this day is needed
        self.last_payment = loan.disbursed_on

    def run(self) -> Life:
        while self.next < len(self.due) and self.life.written_off_on is None:
            due_on = self.loan.schedule[self.next][0]
            if due_on > self.stop:
                break
            if self.rng.random() < self._chance_of_trouble():
                self.troubles += 1
                if not self._overdue(due_on):
                    break
            else:
                self._pay_as_agreed(due_on)
        return self.life

    def _chance_of_trouble(self) -> float:
        loan, number = self.loan, self.next
        chance = PRODUCTS[loan.product][6] * INCOME_RISK[loan.customer.income_band]
        chance *= 0.35 if loan.auto_debit else 1.2
        chance *= 1.5 if loan.due_day > 20 else 0.85 if loan.due_day <= 10 else 1.0
        chance *= 1.25 if loan.sales_channel == "partner" else 1.0
        chance *= 1 + 0.6 * min(self.troubles, 3)
        if self._easily_approved():
            chance = max(chance * 4, 0.13 if number < 4 else 0.08)
        return min(chance, 0.5)

    def _easily_approved(self) -> bool:
        loan = self.loan
        return loan.sales_channel == "partner" and EASY_APPROVAL[0] <= loan.disbursed_on <= EASY_APPROVAL[1]

    def _pay_as_agreed(self, due_on: dt.date) -> None:
        rng = self.rng
        if self.loan.auto_debit:
            late, channel = 0, "auto_debit"
        else:
            late = rng.randint(1, 4) if rng.random() < 0.11 else -rng.choice([0, 0, 0, 1, 1, 2, 3])
            channel = rng.choices(["mobile_app", "terminal", "branch"], [52, 33, 15])[0]
        day = max(due_on + dt.timedelta(days=late), self.last_payment)
        self._pay(day, self.due[self.next] - self.paid_of_next, channel)

    def _pay(self, day: dt.date, amount: int, channel: str) -> None:
        self.last_payment = day
        overdue, dpd = self._position(day)
        parts, left = [], amount
        while left > 0 and self.next < len(self.due):
            part = min(left, self.due[self.next] - self.paid_of_next)
            parts.append((self.next, part))
            left -= part
            self.paid_of_next += part
            if self.paid_of_next == self.due[self.next]:
                self.next, self.paid_of_next = self.next + 1, 0
        hour = 6 if channel == "auto_debit" else self.rng.randint(9, 21 if channel != "branch" else 16)
        at = dt.datetime.combine(day, dt.time(hour, self.rng.randint(0, 59), self.rng.randint(0, 59)))
        self.life.payments.append(Payment(at, amount - left, channel, min(overdue, amount - left), dpd, parts,
                                          twice=channel == "terminal" and self.rng.random() < 0.004))

    def _position(self, day: dt.date) -> tuple[int, int]:
        """The overdue amount and the days past due at the start of this day."""
        overdue = -self.paid_of_next
        for index in range(self.next, len(self.due)):
            if self.loan.schedule[index][0] >= day:
                break
            overdue += self.due[index]
        if overdue <= 0:
            return 0, 0
        return overdue, (day - self.loan.schedule[self.next][0]).days

    # -- while it is overdue --

    def _overdue(self, day: dt.date) -> bool:
        """Until the debt is repaid or written off. False: the last needed day came first."""
        rng = self.rng
        #: How able the customer is to pay: 1 normally, much less in hardship.
        able = 0.18 if rng.random() < (0.3 if self._easily_approved() else HARDSHIP[self.loan.product]) else 1.0
        next_contact = day + dt.timedelta(days=rng.randint(5, 9))
        promise: tuple[dt.date, int, dt.date | None] | None = None
        reminded = letter = False
        while True:
            day += dt.timedelta(days=1)
            overdue, dpd = self._position(day)
            if day > self.stop:
                return False
            if overdue == 0:
                return True
            if dpd >= WRITE_OFF_DAYS:
                self.life.written_off_on = day
                return True
            if promise:
                if promise[2] == day:
                    self._pay(day, min(promise[1], overdue), self._channel_when_late())
                    promise, next_contact = None, day + dt.timedelta(days=rng.randint(3, 7))
                elif day > promise[0]:  # broken: the collector calls again
                    promise, next_contact = None, day + dt.timedelta(days=rng.randint(1, 3))
                continue
            if rng.random() < able * (0.045 if dpd <= 30 else 0.012 if dpd <= 60 else 0.006 if dpd <= 90 else 0.004):
                self._pay(day, overdue, self._channel_when_late())
                continue
            if dpd >= 3 and not reminded:
                reminded = True
                self._contact(day, "sms", "delivered", overdue, dpd, hour=10)
            if dpd >= 95 and not letter and day.weekday() < 5:
                letter = True
                self._contact(day, "letter", "delivered", overdue, dpd, hour=11)
            elif day >= next_contact and day.weekday() < 5 and not OUTAGE[0] <= day <= OUTAGE[1]:
                promise = self._reach_out(day, overdue, dpd, able)
                pause = (3, 6) if dpd <= 30 else (4, 8) if dpd <= 90 else (12, 24)
                next_contact = day + dt.timedelta(days=rng.randint(*pause))

    def _channel_when_late(self) -> str:
        return self.rng.choices(["mobile_app", "terminal", "branch"], [45, 32, 23])[0]

    def _contact(self, day: dt.date, channel: str, result: str | None, overdue: int, dpd: int, hour: int,
                 collector: int | None = None) -> Contact:
        minute = dt.time(hour, self.rng.randint(0, 59), self.rng.randint(0, 59))
        contact = Contact(dt.datetime.combine(day, minute), collector or self._collector(day, dpd), channel, result,
                          dpd, overdue)
        self.life.contacts.append(contact)
        return contact

    def _collector(self, day: dt.date, dpd: int) -> int:
        team = "early" if dpd <= 30 else "late" if dpd <= 90 else "legal"
        return self.rng.choice([n for n, (_, its_team, hired, left) in enumerate(COLLECTORS, start=1)
                                if its_team == team and hired <= day and (left is None or day <= left)])

    def _reach_out(self, day: dt.date, overdue: int, dpd: int,
                   able: float) -> tuple[dt.date, int, dt.date | None] | None:
        """A call or a visit; the promise it brings, if any."""
        rng = self.rng
        visit = dpd > 45 and rng.random() < 0.3
        hour = rng.randint(10, 17) if visit else rng.choices(range(9, 20), [6, 12, 13, 11, 8, 10, 11, 10, 8, 6, 5])[0]
        silent = 0.3 if visit else 0.48 if hour < 12 else 0.4 if hour < 17 else 0.2
        willing = (0.62 if dpd <= 30 else 0.5 if dpd <= 90 else 0.3) * (1 if able == 1 else 0.6)
        collector = self._collector(day, dpd)
        if rng.random() < silent:
            result = "not_at_home" if visit else "no_answer"
        else:
            result = "promise" if rng.random() < willing else rng.choices(
                ["refused", "asked_to_call_later", "wrong_number"], [55, 38, 0 if visit else 7])[0]
        contact = self._contact(day, "visit" if visit else "call", result, overdue, dpd, hour, collector)
        if result != "promise":
            if result != "refused" and rng.random() < 0.02:
                contact.result = None  # the collector did not write it down
            return None
        due = day + dt.timedelta(days=rng.randint(2, 7))
        amount = overdue if rng.random() < 0.72 else max(overdue // 2 // 100 * 100, 100)
        kept = (0.66 if dpd <= 30 else 0.6 if dpd <= 90 else 0.4) * (able if able == 1 else 0.3)
        if COLLECTORS[collector - 1][2] == NEW_COLLECTORS_ON:
            kept *= 0.3
        paid = day + dt.timedelta(days=rng.randint(1, (due - day).days)) if rng.random() < kept else None
        contact.promise = (due, amount, paid)
        return contact.promise


# -- tables ------------------------------------------------------------------------------


def generate(end: dt.date, seed: int = SEED) -> dict[str, list[tuple]]:
    """Every table as it is at the end of the day `end`."""
    if end < START:
        raise ValueError(f"The data starts on {START}.")
    rows: dict[str, list[tuple]] = {table: [] for table in TABLES}
    rows["branches"] = [branch[:4] for branch in BRANCHES]
    rows["collectors"] = [(n, code, team, hired, left if left and left <= end else None)
                          for n, (code, team, hired, left) in enumerate(COLLECTORS, start=1) if hired <= end]
    rows["loaded"] = [(end,)]
    customers: dict[int, Customer] = {}
    payments: list[tuple[dt.datetime, int, Payment]] = []
    contacts: list[tuple[dt.datetime, int, Contact]] = []
    days = month_ends(START, end)
    for loan in make_loans(end, seed):
        life = _Simulation(loan, seed, end + dt.timedelta(days=7)).run()
        if not _add_loan(rows, life, end, days):
            continue
        customers[loan.customer.customer_id] = loan.customer
        payments += [(p.at, loan.loan_id, p) for p in life.payments if START <= p.at.date() <= end]
        contacts += [(c.at, loan.loan_id, c) for c in life.contacts if START <= c.at.date() <= end]

    rows["customers"] = [(c.customer_id, c.segment, c.birth_year, c.region, c.income_band if c.income_known else None,
                          c.since) for _, c in sorted(customers.items())]
    rows["month_ends"].sort()
    # Keys in the order of time, so that they stay the same when later days are added.
    number = 0
    for at, loan_id, p in sorted(payments, key=lambda item: item[:2]):
        for _ in range(2 if p.twice else 1):
            number += 1
            rows["payments"].append((number, loan_id, at, money(p.amount), p.channel, money(p.overdue_part), p.dpd))
    for number, (at, loan_id, c) in enumerate(sorted(contacts, key=lambda item: item[:2]), start=1):
        rows["contacts"].append((number, loan_id, c.collector, at, c.channel, c.result, c.dpd, money(c.overdue)))
        if c.promise:
            due, amount, paid = c.promise
            kept = paid is not None and paid <= end
            status = "kept" if kept else "broken" if due <= end else "open"
            rows["promises"].append((len(rows["promises"]) + 1, number, loan_id, due, money(amount), status,
                                     paid if kept else None))
    return rows


def _add_loan(rows: dict[str, list[tuple]], life: Life, end: dt.date, days: list[dt.date]) -> bool:
    """The loan, its installments and its month ends. False: it was over before the data starts."""
    loan = life.loan
    written_off = life.written_off_on if life.written_off_on and life.written_off_on <= end else None
    paid = [0] * loan.term
    paid_on: list[dt.date | None] = [None] * loan.term
    events = iter([p for p in life.payments if p.at.date() <= end])
    pending = next(events, None)
    snapshots = []
    for day in days:
        while pending and pending.at.date() <= day:
            for index, part in pending.parts:
                paid[index] += part
                if paid[index] == loan.schedule[index][1] + loan.schedule[index][2]:
                    paid_on[index] = pending.at.date()
            pending = next(events, None)
        if loan.disbursed_on > day or paid_on[-1] or (life.written_off_on and life.written_off_on <= day):
            continue
        outstanding, overdue, oldest = _balance(loan, paid, day)
        snapshots.append((day, loan.loan_id, money(outstanding), money(overdue), (day - oldest).days if oldest else 0))
    closed = paid_on[-1]
    if (closed and closed < START) or (written_off and written_off < START):
        return False
    rows["month_ends"] += snapshots
    lost = money(_balance(loan, paid, written_off)[0]) if written_off else None
    rows["loans"].append((loan.loan_id, loan.customer.customer_id, loan.branch_id, loan.product, loan.sales_channel,
                          money(loan.amount), f"{loan.rate:.2f}", loan.term, loan.disbursed_on, loan.due_day,
                          loan.auto_debit, closed, written_off, lost))
    last_due = min(end, written_off or end)
    for number, (due, principal, interest) in enumerate(loan.schedule, start=1):
        if START <= due <= last_due or (due > last_due and paid[number - 1]):
            rows["installments"].append((loan.loan_id, number, due, money(principal), money(interest),
                                         money(paid[number - 1]), paid_on[number - 1]))
    return True


def _balance(loan: Loan, paid: list[int], day: dt.date) -> tuple[int, int, dt.date | None]:
    """Unpaid principal, overdue amount and the due date of the oldest unpaid installment, after this day."""
    outstanding, overdue, oldest = 0, 0, None
    for (due, principal, interest), amount in zip(loan.schedule, paid):
        missing = principal + interest - amount
        if missing:
            outstanding += min(principal, missing)  # a part payment covers the interest first
            if due < day:
                overdue += missing
                oldest = oldest or due
    return outstanding, overdue, oldest
