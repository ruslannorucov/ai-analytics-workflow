"""Synthetic POS data for the restaurant demo (M1): a fictional group of three
restaurants in Baku, "Demo Bistro Group". No real company, person or record.

The numbers are invented, but the data behaves like a real restaurant's:
lunch and dinner peaks, busier weekends, seasons (soups in winter, lemonade on
the summer terrace), holidays (New Year, Novruz), loyalty members who come back,
split bills, tips, voided lines and no-shows. Five stories are built in, so an
analysis has something real to find (see STORIES), and a few data quality
problems, so the Data Quality Agent has something to catch (see QUALITY_ISSUES).

Deterministic: every random choice comes from a generator seeded with the seed,
the date and the branch. The same seed and date always give the same day, so
one day can be generated again on its own (load_restaurant.py --day) and match
a full load exactly.

Only the standard library is used. Money is handled in whole qepik (1/100 AZN)
and written as decimal strings, so no rounding error enters the data.
"""

from __future__ import annotations

import datetime as dt
import itertools
import math
import random
from dataclasses import dataclass, field

SEED = 2026
START = dt.date(2025, 12, 1)
END = dt.date(2026, 11, 30)  # default end of a full load; later days are added one by one

STORIES = [
    "Khatai: dinner dine-in traffic falls by about 30% from October 2026, and tables stay occupied "
    "about 18 minutes longer from mid-September, after three experienced waiters left.",
    "Beef got more expensive on 2026-09-01: the food cost of beef dishes rises by 25% while menu prices "
    "stay the same, so the food cost share of Kebabs and Starters goes up.",
    "Delivery grows from about 10% to about 22% of checks over the year, and delivery checks are "
    "cancelled far more often than dine-in checks.",
    "Friday evening reservations end as no-shows about 2.5 times as often as on other days.",
    "Normal patterns: lunch and dinner peaks, busier weekends, New Year's Eve and Novruz peaks, "
    "a quiet 1 January, a summer terrace season and tourists in Sabail in summer.",
]

QUALITY_ISSUES = [
    "POS outage: Yasamal recorded no checks on 2026-07-14 (shifts and reservations exist).",
    "Some completed dine-in checks have no closed_at.",
    "A few payments were recorded twice (same check, amount and time).",
    "A few order lines have a negative quantity but are not marked as voided.",
    "Two items launched on 2026-10-15 have no unit_cost (recipes not costed).",
]

OUTAGES = {(dt.date(2026, 7, 14), 2)}  # (date, branch_id): no checks recorded

# -- master data ----------------------------------------------------------------


@dataclass(frozen=True)
class Branch:
    branch_id: int
    name: str
    opened_on: dt.date
    seats: int
    has_terrace: bool
    base_orders: int  # checks on an ordinary day before multipliers
    code: str


BRANCHES = [
    Branch(1, "Sabail", dt.date(2019, 4, 15), 96, True, 92, "SAB"),
    Branch(2, "Yasamal", dt.date(2021, 9, 1), 72, True, 68, "YAS"),
    Branch(3, "Khatai", dt.date(2023, 3, 10), 80, False, 76, "KHT"),
]

CATEGORIES = [
    (1, "Soups", "food"),
    (2, "Salads", "food"),
    (3, "Starters", "food"),
    (4, "Kebabs", "food"),
    (5, "Mains", "food"),
    (6, "Desserts", "food"),
    (7, "Hot drinks", "drink"),
    (8, "Cold drinks", "drink"),
]

MENU_START = dt.date(2025, 1, 1)
BEEF_PRICE_RISE = dt.date(2026, 9, 1)
NEW_ITEMS_DAY = dt.date(2026, 10, 15)


@dataclass(frozen=True)
class MenuItem:
    item_id: int
    name: str
    category_id: int
    price: int  # qepik
    cost_share: float  # ingredient cost / price before any change
    popularity: float
    beef: bool = False
    launched_on: dt.date = MENU_START
    costed: bool = True


MENU = [
    MenuItem(101, "Lentil soup", 1, 450, 0.22, 1.0),
    MenuItem(102, "Dushbara", 1, 650, 0.28, 0.8, beef=True),
    MenuItem(103, "Piti", 1, 900, 0.34, 0.6),
    MenuItem(201, "Shepherd salad", 2, 550, 0.25, 1.2),
    MenuItem(202, "Caesar salad with chicken", 2, 950, 0.30, 0.9),
    MenuItem(203, "Mangal salad", 2, 600, 0.24, 0.8),
    MenuItem(301, "Qutab with greens", 3, 350, 0.20, 1.1),
    MenuItem(302, "Qutab with meat", 3, 450, 0.30, 1.0, beef=True),
    MenuItem(303, "Vine leaf dolma", 3, 850, 0.32, 0.9, beef=True),
    MenuItem(304, "Cheese plate", 3, 1200, 0.38, 0.4),
    MenuItem(305, "Pumpkin qutab", 3, 400, 0.22, 0.9, launched_on=NEW_ITEMS_DAY, costed=False),
    MenuItem(401, "Lamb lula kebab", 4, 1100, 0.34, 1.4),
    MenuItem(402, "Beef lula kebab", 4, 1000, 0.32, 1.3, beef=True),
    MenuItem(403, "Lamb tikka kebab", 4, 1400, 0.36, 0.9),
    MenuItem(404, "Beef tikka kebab", 4, 1300, 0.35, 0.8, beef=True),
    MenuItem(405, "Chicken tikka kebab", 4, 900, 0.30, 1.1),
    MenuItem(406, "Vegetable kebab", 4, 600, 0.22, 0.5),
    MenuItem(501, "Shah plov", 5, 1600, 0.30, 0.8),
    MenuItem(502, "Chicken plov", 5, 1200, 0.28, 0.7),
    MenuItem(503, "Lamb saj", 5, 1800, 0.35, 0.6),
    MenuItem(504, "Grilled sea bass", 5, 1900, 0.40, 0.5),
    MenuItem(601, "Pakhlava", 6, 400, 0.25, 1.0),
    MenuItem(602, "Shekerbura", 6, 350, 0.22, 0.8),
    MenuItem(603, "Cheesecake", 6, 600, 0.28, 0.7),
    MenuItem(701, "Black tea pot", 7, 500, 0.08, 1.6),
    MenuItem(702, "Tea set with jam", 7, 800, 0.15, 0.6),
    MenuItem(703, "Espresso", 7, 300, 0.12, 0.6),
    MenuItem(704, "Cappuccino", 7, 450, 0.15, 0.7),
    MenuItem(801, "Ayran", 8, 250, 0.18, 1.2),
    MenuItem(802, "Homemade lemonade", 8, 450, 0.15, 1.1),
    MenuItem(803, "Mineral water", 8, 200, 0.25, 1.0),
    MenuItem(804, "Cola", 8, 250, 0.35, 0.8),
    MenuItem(805, "Fresh orange juice", 8, 600, 0.35, 0.5),
    MenuItem(806, "Pomegranate lemonade", 8, 550, 0.18, 0.8, launched_on=NEW_ITEMS_DAY, costed=False),
]
MENU_BY_ID = {item.item_id: item for item in MENU}

# Menu price changes: (date, item ids, new price in qepik).
PRICE_CHANGES = [
    (dt.date(2026, 3, 1), {701: 550, 703: 350, 704: 500, 802: 500}),
    (dt.date(2026, 6, 1), {501: 1700}),
]

ROLE_LETTER = {"manager": "M", "waiter": "W", "cook": "C", "cashier": "K", "courier": "D"}
WAGES = {"manager": 900, "waiter": 450, "cook": 600, "cashier": 450, "courier": 400}  # qepik per hour
TEAM = {"manager": 1, "waiter": 8, "cook": 5, "cashier": 2, "courier": 2}
# Staff changes: (branch, role, number, left_on) for leavers; hires get the next number.
LEAVERS = [
    (3, "waiter", 1, dt.date(2026, 9, 10)),
    (3, "waiter", 2, dt.date(2026, 9, 14)),
    (3, "waiter", 3, dt.date(2026, 9, 18)),
    (1, "waiter", 5, dt.date(2026, 4, 30)),
    (2, "cook", 2, dt.date(2026, 6, 15)),
]
HIRES = [
    (3, "waiter", dt.date(2026, 9, 15)),
    (3, "waiter", dt.date(2026, 9, 19)),
    (3, "waiter", dt.date(2026, 9, 24)),
    (1, "waiter", dt.date(2026, 5, 4)),
    (2, "cook", dt.date(2026, 6, 20)),
]

CUSTOMER_COUNT = 6000


@dataclass
class Staff:
    staff_id: int
    code: str
    branch_id: int
    role: str
    hired_on: dt.date
    left_on: dt.date | None
    wage: int

    def works_on(self, day: dt.date) -> bool:
        return self.hired_on <= day and (self.left_on is None or day <= self.left_on)


@dataclass
class Master:
    tables: list[tuple]  # (table_id, branch_id, number, seats, area)
    staff: list[Staff]
    customers: list[tuple]  # (customer_id, joined_on, segment, birth_year)
    customer_weights: list[float]
    price_history: list[tuple]  # (item_id, valid_from, valid_to, price, unit_cost)
    prices_by_item: dict[int, list[tuple]] = field(default_factory=dict)

    def __post_init__(self):
        for item_id, start, end, price, cost in self.price_history:
            self.prices_by_item.setdefault(item_id, []).append((start, end, price, cost))


def _rng(seed: int, *parts) -> random.Random:
    # Seeding with a string is deterministic across Python runs (it is hashed with SHA-512).
    return random.Random("-".join(str(p) for p in (seed, *parts)))


def build_master(seed: int = SEED) -> Master:
    rng = _rng(seed, "master")
    tables = []
    for branch in BRANCHES:
        hall_seats = [2, 2, 4, 4, 4, 4, 6, 2, 4, 6, 4, 2, 4, 4, 8, 4, 2, 4, 4, 6]
        number, total = 0, 0
        target_hall = branch.seats - (24 if branch.has_terrace else 0)
        for seats in hall_seats:
            if total + seats > target_hall:
                break
            number += 1
            total += seats
            tables.append((branch.branch_id * 100 + number, branch.branch_id, number, seats, "hall"))
        if branch.has_terrace:
            for seats in (4, 4, 4, 4, 4, 4):
                number += 1
                tables.append((branch.branch_id * 100 + number, branch.branch_id, number, seats, "terrace"))

    staff: list[Staff] = []
    next_id = 1
    for branch in BRANCHES:
        for role, count in TEAM.items():
            if branch.branch_id == 1 and role == "waiter":
                count += 1
            if branch.branch_id == 3 and role == "courier":
                count += 1
            for number in range(1, count + 1):
                hired = branch.opened_on + dt.timedelta(days=rng.randint(0, 600))
                hired = min(hired, dt.date(2025, 6, 1))
                left = next((d for b, r, n, d in LEAVERS if (b, r, n) == (branch.branch_id, role, number)), None)
                wage = WAGES[role] + rng.choice([0, 0, 25, 50, 50, 100])
                code = f"{branch.code}-{ROLE_LETTER[role]}{number:02d}"
                staff.append(Staff(next_id, code, branch.branch_id, role, hired, left, wage))
                next_id += 1
            hires = [d for b, r, d in HIRES if (b, r) == (branch.branch_id, role)]
            for offset, hired in enumerate(hires):
                number = count + offset + 1
                code = f"{branch.code}-{ROLE_LETTER[role]}{number:02d}"
                staff.append(Staff(next_id, code, branch.branch_id, role, hired, None, WAGES[role]))
                next_id += 1

    customers, weights = [], []
    first, last = dt.date(2023, 1, 1), END
    span = (last - first).days
    for customer_id in range(1, CUSTOMER_COUNT + 1):
        # More members joined recently: the programme grows.
        joined = first + dt.timedelta(days=int(span * math.sqrt(rng.random())))
        segment = rng.choices(["regular", "family", "business", "student"], [0.5, 0.22, 0.18, 0.1])[0]
        birth_year = None if rng.random() < 0.15 else rng.randint(1958, 2007)
        if segment == "student" and birth_year is not None:
            birth_year = rng.randint(2001, 2007)
        customers.append((customer_id, joined, segment, birth_year))
        weights.append(rng.paretovariate(1.6))  # a few members come very often

    price_history = []
    for item in MENU:
        changes = [(d, p[item.item_id]) for d, p in PRICE_CHANGES if item.item_id in p]
        cuts = sorted({item.launched_on, *(d for d, _ in changes), *([BEEF_PRICE_RISE] if item.beef else [])})
        price = item.price
        base_cost = round(item.price * item.cost_share)
        for i, start in enumerate(cuts):
            price = next((p for d, p in changes if d == start), price)
            cost = round(base_cost * 1.25) if item.beef and start >= BEEF_PRICE_RISE else base_cost
            end = cuts[i + 1] if i + 1 < len(cuts) else None
            price_history.append((item.item_id, start, end, price, cost if item.costed else None))

    return Master(tables, staff, customers, weights, price_history)


# -- one day --------------------------------------------------------------------

TABLE_COLUMNS = {
    "branches": ["branch_id", "name", "district", "opened_on", "seats", "has_terrace"],
    "dining_tables": ["table_id", "branch_id", "table_number", "seats", "area"],
    "staff": ["staff_id", "staff_code", "branch_id", "role", "hired_on", "left_on", "hourly_wage"],
    "menu_categories": ["category_id", "name", "course"],
    "menu_items": ["item_id", "category_id", "name", "launched_on", "is_active"],
    "menu_price_history": ["item_id", "valid_from", "valid_to", "price", "unit_cost"],
    "customers": ["customer_id", "joined_on", "segment", "birth_year"],
    "shifts": ["shift_id", "staff_id", "branch_id", "shift_date", "started_at", "ended_at"],
    "orders": ["order_id", "branch_id", "table_id", "waiter_id", "customer_id", "channel", "status",
               "opened_at", "closed_at", "guests", "discount_amount", "discount_reason", "service_charge"],
    "order_items": ["order_id", "line_no", "item_id", "quantity", "unit_price", "voided", "void_reason"],
    "payments": ["payment_id", "order_id", "method", "amount", "tip", "paid_at"],
    "reservations": ["reservation_id", "branch_id", "customer_id", "created_at", "reserved_for",
                     "party_size", "source", "status"],
}
MASTER_TABLES = ["branches", "dining_tables", "staff", "menu_categories", "menu_items",
                 "menu_price_history", "customers"]
DAILY_TABLES = ["shifts", "orders", "order_items", "payments", "reservations"]

WEEKDAY_FACTOR = [0.86, 0.88, 0.92, 0.97, 1.18, 1.30, 1.14]  # Monday .. Sunday
MONTH_FACTOR = {1: 0.86, 2: 0.9, 3: 1.0, 4: 1.0, 5: 1.04, 6: 1.06, 7: 1.08, 8: 1.06, 9: 1.02, 10: 1.02,
                11: 1.0, 12: 1.05}
SPECIAL_DAYS = {(12, 31): 1.6, (1, 1): 0.4, (1, 2): 0.8, (3, 19): 1.2, (3, 20): 1.35, (3, 21): 1.35,
                (3, 22): 1.3, (3, 23): 1.2, (3, 8): 1.3, (2, 14): 1.25}
HOUR_WEIGHTS = {11: 0.05, 12: 0.12, 13: 0.13, 14: 0.08, 15: 0.04, 16: 0.04, 17: 0.06, 18: 0.10,
                19: 0.14, 20: 0.13, 21: 0.08, 22: 0.03}


def money(qepik: int | None) -> str | None:
    if qepik is None:
        return None
    sign = "-" if qepik < 0 else ""
    qepik = abs(qepik)
    return f"{sign}{qepik // 100}.{qepik % 100:02d}"


def _price_on(master: Master, item_id: int, day: dt.date) -> tuple[int, int | None]:
    for start, end, price, cost in master.prices_by_item[item_id]:
        if start <= day and (end is None or day < end):
            return price, cost
    raise ValueError(f"item {item_id} has no price on {day}")


def _season(day: dt.date) -> str:
    if day.month in (12, 1, 2):
        return "winter"
    if day.month in (6, 7, 8):
        return "summer"
    return "mild"


def _category_weights(day: dt.date) -> dict[int, float]:
    season = _season(day)
    return {
        1: {"winter": 1.4, "summer": 0.5, "mild": 1.0}[season],
        2: {"winter": 0.9, "summer": 1.25, "mild": 1.0}[season],
        7: {"winter": 1.35, "summer": 0.65, "mild": 1.0}[season],
        8: {"winter": 0.6, "summer": 1.6, "mild": 1.0}[season],
    }


def _day_volume(branch: Branch, day: dt.date) -> float:
    volume = branch.base_orders * WEEKDAY_FACTOR[day.weekday()] * MONTH_FACTOR[day.month]
    volume *= SPECIAL_DAYS.get((day.month, day.day), 1.0)
    volume *= 1 + 0.004 * ((day - START).days / 30)  # slow growth, about 5% a year
    if branch.branch_id == 1 and day.month in (6, 7, 8):
        volume *= 1.06  # tourists in the old city
    return volume


def _delivery_share(day: dt.date) -> float:
    progress = min(max((day - START).days / 365, 0), 1.3)
    return 0.10 + 0.12 * progress


def _khatai_dinner_factor(branch: Branch, day: dt.date) -> float:
    if branch.branch_id != 3:
        return 1.0
    if day >= dt.date(2026, 10, 1):
        return 0.7
    if day >= dt.date(2026, 9, 20):
        return 0.9
    return 1.0


def _poisson(rng: random.Random, mean: float) -> int:
    return max(0, round(rng.gauss(mean, math.sqrt(mean))))


@dataclass
class DayData:
    rows: dict[str, list[tuple]] = field(default_factory=lambda: {t: [] for t in DAILY_TABLES})


def _shifts(rng: random.Random, master: Master, branch: Branch, day: dt.date, out: DayData):
    """Who works today and when. Returns the waiters on shift with their hours."""
    on_shift: dict[str, list[tuple[Staff, dt.datetime, dt.datetime]]] = {}
    stamp = int(day.strftime("%Y%m%d")) * 10000
    for person in master.staff:
        if person.branch_id != branch.branch_id or not person.works_on(day):
            continue
        works = rng.random() < (6 / 7 if person.role == "manager" else 5 / 7)
        if not works:
            continue
        kind = rng.choices(["day", "evening", "full"], [0.35, 0.45, 0.2])[0]
        start_h, end_h = {"day": (10.5, 17.5), "evening": (16.5, 23.5), "full": (10.5, 23.5)}[kind]
        if person.role == "cook":
            start_h -= 1
        start = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=start_h, minutes=rng.choice([0, 0, 15, -15]))
        end = dt.datetime.combine(day, dt.time()) + dt.timedelta(hours=end_h, minutes=rng.choice([0, 10, 20, 30]))
        out.rows["shifts"].append((stamp + person.staff_id, person.staff_id, branch.branch_id, day, start, end))
        on_shift.setdefault(person.role, []).append((person, start, end))
    return on_shift.get("waiter", [])


def _choose_items(rng: random.Random, master: Master, day: dt.date, category: int, count: int) -> list[int]:
    items = [i for i in MENU if i.category_id == category and i.launched_on <= day]
    return [rng.choices(items, [i.popularity for i in items])[0].item_id for _ in range(count)]


def _order_lines(rng: random.Random, master: Master, day: dt.date, channel: str, guests: int) -> list[int]:
    w = _category_weights(day)
    picks: list[int] = []

    def maybe(category: int, probability: float, count: int = 1):
        if rng.random() < min(probability * w.get(category, 1.0), 0.97):
            picks.extend(_choose_items(rng, master, day, category, count))

    if channel == "dine_in":
        for _ in range(guests):
            maybe(rng.choices([4, 5], [0.62, 0.38])[0], 0.86)
            maybe(1, 0.2)
            maybe(6, 0.2)
            maybe(8, 0.45)
        maybe(2, 0.62, max(1, guests // 2))
        maybe(3, 0.5, 1 + (guests >= 4))
        if guests >= 2:
            maybe(7, 0.55, max(1, guests // 3))
        else:
            maybe(7, 0.35)
    elif channel == "takeaway":
        picks.extend(_choose_items(rng, master, day, rng.choice([3, 4, 4, 5]), rng.randint(1, 2)))
        maybe(8, 0.4)
        maybe(6, 0.15)
    else:  # delivery
        picks.extend(_choose_items(rng, master, day, rng.choice([4, 4, 5]), rng.randint(1, 3)))
        maybe(2, 0.4)
        maybe(3, 0.35)
        maybe(8, 0.5, rng.randint(1, 2))
        maybe(6, 0.15)
    if not picks:
        picks = _choose_items(rng, master, day, 4, 1)
    return picks


def generate_day(master: Master, day: dt.date, seed: int = SEED) -> DayData:
    out = DayData()
    eligible = [(c, w) for c, w in zip(master.customers, master.customer_weights) if c[1] <= day]
    members = [c[0] for c, _ in eligible]
    member_weights = list(itertools.accumulate(w for _, w in eligible))  # cumulative: fast weighted choice
    tables_by_branch = {b.branch_id: [t for t in master.tables if t[1] == b.branch_id] for b in BRANCHES}
    stamp = int(day.strftime("%Y%m%d"))

    for branch in BRANCHES:
        rng = _rng(seed, day.isoformat(), branch.branch_id)
        waiters = _shifts(rng, master, branch, day, out)
        _reservations(rng, branch, day, members, member_weights, out, stamp)
        if (day, branch.branch_id) in OUTAGES:
            continue

        volume = _day_volume(branch, day)
        delivery = _delivery_share(day)
        terrace_open = branch.has_terrace and 4 <= day.month <= 10
        hours = list(HOUR_WEIGHTS)
        opened_times = []
        for _ in range(_poisson(rng, volume)):
            channel = rng.choices(["dine_in", "takeaway", "delivery"], [0.92 - delivery, 0.08, delivery])[0]
            hour = rng.choices(hours, [HOUR_WEIGHTS[h] for h in hours])[0]
            if channel == "dine_in" and hour >= 18 and rng.random() > _khatai_dinner_factor(branch, day):
                continue  # the Khatai story: fewer dinner guests
            opened = dt.datetime.combine(day, dt.time(hour)) + dt.timedelta(minutes=rng.randint(0, 59),
                                                                            seconds=rng.randint(0, 59))
            opened_times.append((opened, channel))
        opened_times.sort()

        for seq, (opened, channel) in enumerate(opened_times, start=1):
            order_id = stamp * 10000 + branch.branch_id * 1000 + seq
            _order(rng, master, branch, day, order_id, opened, channel, waiters, terrace_open,
                   tables_by_branch[branch.branch_id], members, member_weights, out)
    return out


def _order(rng, master, branch, day, order_id, opened, channel, waiters, terrace_open, tables,
           members, member_weights, out: DayData):
    weekend = day.weekday() >= 5
    if channel == "dine_in":
        guests = rng.choices([1, 2, 3, 4, 5, 6], [0.1, 0.38, 0.18, 0.22, 0.06, 0.06] if not weekend
                             else [0.06, 0.32, 0.18, 0.27, 0.08, 0.09])[0]
        want_terrace = terrace_open and rng.random() < (0.4 if day.month in (6, 7, 8) else 0.2)
        area = "terrace" if want_terrace else "hall"
        fitting = [t for t in tables if t[4] == area and t[3] >= guests] or [t for t in tables if t[3] >= guests]
        table_id = rng.choice(fitting)[0] if fitting else rng.choice(tables)[0]
        covering = [w for w, start, end in waiters if start <= opened <= end] or [w for w, _, _ in waiters]
        waiter_id = rng.choice(covering).staff_id if covering else None
        minutes = rng.lognormvariate(math.log(52 + 7 * guests + (14 if opened.hour >= 18 else 0)), 0.25)
        if branch.branch_id == 3 and day >= dt.date(2026, 9, 15):
            minutes += 18  # the Khatai story: slower service with new waiters
    elif channel == "takeaway":
        guests, table_id, waiter_id = 1, None, None
        minutes = rng.uniform(8, 22)
    else:
        guests, table_id, waiter_id = 1, None, None
        minutes = rng.uniform(28, 55)
    closed = opened + dt.timedelta(minutes=round(minutes))

    member_rate = {"dine_in": 0.22, "takeaway": 0.15, "delivery": 0.1}[channel]
    customer_id = rng.choices(members, cum_weights=member_weights)[0] if members and rng.random() < member_rate else None

    cancel_rate = {"dine_in": 0.008, "takeaway": 0.015, "delivery": 0.055}[channel]
    refund_rate = 0.01 if channel == "delivery" else 0.003
    roll = rng.random()
    status = "cancelled" if roll < cancel_rate else "refunded" if roll < cancel_rate + refund_rate else "completed"

    picks = _order_lines(rng, master, day, channel, guests)
    quantities: dict[int, int] = {}
    for item_id in picks:
        quantities[item_id] = quantities.get(item_id, 0) + 1
    gross = 0
    for line_no, (item_id, quantity) in enumerate(quantities.items(), start=1):
        price, _ = _price_on(master, item_id, day)
        voided, reason = False, None
        if rng.random() < 0.012:
            voided, reason = True, rng.choice(["guest_changed_mind", "kitchen_error", "wrong_item", "out_of_stock"])
        if not voided and rng.random() < 0.00006:
            quantity = -quantity  # quality issue: a return entered as a negative line, not as a void
        out.rows["order_items"].append((order_id, line_no, item_id, quantity, money(price), voided, reason))
        if not voided:
            gross += quantity * price

    if gross <= 0:
        status = "cancelled"  # every line was voided: nothing was sold
    discount, discount_reason = 0, None
    if customer_id is not None:
        discount, discount_reason = round(gross * 0.05), "loyalty"
    elif rng.random() < 0.03:
        discount, discount_reason = round(gross * 0.10), "promo"
    elif rng.random() < 0.005:
        discount, discount_reason = round(gross * rng.choice([0.15, 0.2, 0.3])), "manager"
    net = gross - discount
    service = round(net * 0.10) if channel == "dine_in" else 0

    closed_at = closed if status != "cancelled" else None
    if status == "completed" and channel == "dine_in" and rng.random() < 0.0005:
        closed_at = None  # quality issue: the POS did not record the closing
    out.rows["orders"].append((order_id, branch.branch_id, table_id, waiter_id, customer_id, channel, status,
                               opened, closed_at, guests, money(discount), discount_reason, money(service)))

    if status == "cancelled":
        return
    total = net + service
    if channel == "delivery":
        methods = ["online" if rng.random() < 0.85 else "cash"]
    elif guests >= 4 and rng.random() < 0.25:
        methods = [rng.choice(["card", "cash"]), "card"]
    else:
        methods = ["card" if rng.random() < 0.62 else "cash"]
    remaining = total
    for n, method in enumerate(methods, start=1):
        paid_at = closed + dt.timedelta(minutes=n - 1)  # a split bill is paid one after the other
        amount = remaining if n == len(methods) else round(total / len(methods))
        remaining -= amount
        tip = round(net * rng.choice([0.05, 0.1])) if method == "card" and channel == "dine_in" and rng.random() < 0.3 else 0
        payment = (order_id * 10 + n, order_id, method, money(amount), money(tip), paid_at)
        out.rows["payments"].append(payment)
        if rng.random() < 0.0003:  # quality issue: the payment was recorded twice
            out.rows["payments"].append((order_id * 10 + len(methods) + n, *payment[1:]))


def _reservations(rng, branch, day, members, member_weights, out: DayData, stamp: int):
    weekday = day.weekday()
    mean = (6 + 4 * (weekday >= 4)) * (branch.seats / 80) * SPECIAL_DAYS.get((day.month, day.day), 1.0)
    for seq in range(1, _poisson(rng, mean) + 1):
        hour = rng.choices([13, 14, 18, 19, 20, 21], [0.08, 0.05, 0.17, 0.32, 0.28, 0.1])[0]
        reserved_for = dt.datetime.combine(day, dt.time(hour, rng.choice([0, 0, 30])))
        created_at = reserved_for - dt.timedelta(hours=rng.uniform(1, 96))
        party = rng.choices([2, 3, 4, 5, 6, 8, 10], [0.25, 0.12, 0.28, 0.1, 0.13, 0.08, 0.04])[0]
        source = rng.choices(["phone", "website", "walk_in", "app"], [0.5, 0.2, 0.05, 0.25])[0]
        no_show = 0.18 if weekday == 4 and hour >= 18 else 0.07
        roll = rng.random()
        status = "no_show" if roll < no_show else "cancelled" if roll < no_show + 0.09 else "honored"
        customer_id = rng.choices(members, cum_weights=member_weights)[0] if members and rng.random() < 0.3 else None
        out.rows["reservations"].append((stamp * 10000 + branch.branch_id * 1000 + seq, branch.branch_id,
                                         customer_id, created_at.replace(microsecond=0), reserved_for,
                                         party, source, status))


# -- whole data set -------------------------------------------------------------


def master_rows(master: Master, as_of: dt.date = END) -> dict[str, list[tuple]]:
    return {
        "branches": [(b.branch_id, b.name, b.name, b.opened_on, b.seats, b.has_terrace) for b in BRANCHES],
        "dining_tables": list(master.tables),
        "staff": [(s.staff_id, s.code, s.branch_id, s.role, s.hired_on, s.left_on, money(s.wage))
                  for s in master.staff],
        "menu_categories": list(CATEGORIES),
        "menu_items": [(i.item_id, i.category_id, i.name, i.launched_on, True) for i in MENU],
        "menu_price_history": [(item, start, end, money(price), money(cost))
                               for item, start, end, price, cost in master.price_history],
        "customers": list(master.customers),
    }


def days(start: dt.date, end: dt.date):
    day = start
    while day <= end:
        yield day
        day += dt.timedelta(days=1)


def generate(start: dt.date = START, end: dt.date = END, seed: int = SEED) -> dict[str, list[tuple]]:
    """Every table, master data and each day from start to end inclusive."""
    master = build_master(seed)
    rows = master_rows(master)
    for table in DAILY_TABLES:
        rows[table] = []
    for day in days(start, end):
        for table, day_rows in generate_day(master, day, seed).rows.items():
            rows[table].extend(day_rows)
    return rows
