# Restaurant demo (M1)

A second data set next to Olist: the POS (point of sale) data of a fictional
group of three restaurants in Baku, "Demo Bistro Group". It is the first
category template of the commercial plan: a demo to show restaurant owners.

The data is synthetic. No real company, person or record is in it. It is made
by `backend/modules/demos/scripts/restaurant_demo.py` with a fixed seed, so every load gives
the same numbers, and one day generated on its own equals the same day in a full
load. That is what lets the demo receive "yesterday's sales" every morning.

## Schemas

| Schema | Contents | Who can read |
|---|---|---|
| `restaurant` | Raw POS tables (migration 007) | admin only |
| `restaurant_analytics` | Approved, documented views (migration 008) | `analytics_reader` (AI agents) |

The same rules as for Olist apply: the agents read only the views, every view
and column has a `COMMENT` that the agents read as documentation, and the
read-only role cannot write anything (`modules/demos/scripts/verify_restaurant.py` proves it).

## Raw tables

```
branches 1--* dining_tables
    |  1--* staff 1--* shifts
    |  1--* orders *--1 customers (loyalty members, optional)
    |          |  1--* order_items *--1 menu_items *--1 menu_categories
    |          |  1--* payments            1--* menu_price_history
    |  1--* reservations *--1 customers (optional)
```

| Table | One row per | Notes |
|---|---|---|
| `branches` | branch | Sabail, Yasamal, Khatai |
| `dining_tables` | table | hall or terrace; terraces are used April to October |
| `staff` | employee | a code such as `KHT-W07`, never a name; `left_on` for leavers |
| `shifts` | shift | start and end time, for labor cost |
| `menu_categories` | category | food or drink |
| `menu_items` | menu item | 34 items, two launched on 2026-10-15 |
| `menu_price_history` | item and period | price and ingredient cost (`unit_cost`) over time |
| `customers` | loyalty member | join date, segment, birth year; no name or phone |
| `orders` | check | channel (`dine_in`, `takeaway`, `delivery`), status, opened/closed time, guests, discount, service charge |
| `order_items` | check line | item, quantity, price on the check, voided lines with a reason |
| `payments` | payment | cash, card or online; split bills have several; tips |
| `reservations` | reservation | booked time, party size, source, `honored` / `no_show` / `cancelled` |

Keys are built from the date, so days can be added and replaced on their own:
`order_id = yyyymmdd * 10000 + branch * 1000 + sequence of the day`.
Timestamps are Baku local time, as a POS records them. Money is in AZN.

## Analytical views

| View | What it gives the agents |
|---|---|
| `orders` | One row per check with day part, weekday, duration, gross and net sales, food cost, payments and tips |
| `order_lines` | One row per line with line sales and the food cost at the order date |
| `daily_branch_sales` | Sales, checks, average check, channel split, food cost % and cancellations per day and branch |
| `menu_items`, `menu_price_history` | Current and past prices and food cost |
| `reservations` | Bookings with weekday, hour, lead time and no-shows |
| `labor_daily`, `staff` | Hours and labor cost per day, branch and role; employees by code |
| `payments`, `customers`, `branches` | Payments, loyalty members by segment and age band, branches |

Business definitions are written once, in the views: net sales are line sales of
non-voided lines minus the discount (service charge and tips are not sales), and
sales totals count completed checks only.

## Stories in the data

So that an analysis has something real to find:

1. **Khatai:** dinner dine-in traffic falls by about 30% from October 2026, and tables stay
   occupied about 18 minutes longer from mid-September, after three experienced waiters left.
2. **Beef cost:** from 2026-09-01 the ingredient cost of beef dishes is 25% higher, menu prices
   stay the same, so the food cost share of Kebabs, Starters and Soups rises.
3. **Delivery:** grows from about 10% to about 22% of checks over the year, and delivery checks
   are cancelled about seven times as often as dine-in checks.
4. **No-shows:** Friday evening reservations end as no-shows about 2.5 times as often as others.
5. **Normal patterns:** lunch and dinner peaks, busier weekends, New Year's Eve and Novruz,
   a quiet 1 January, the terrace season and summer tourists in Sabail.

## Planted data quality issues

For the Data Quality Agent (M1, PR 3) to find:

- Yasamal recorded no checks on 2026-07-14 (a POS outage); its shifts and reservations exist.
- Some completed dine-in checks have no `closed_at`.
- A few payments were recorded twice (same check, method, amount and time).
- A few lines have a negative quantity without being marked as voided.
- Two items launched on 2026-10-15 have no `unit_cost`.

`tests/test_restaurant_demo.py` checks that every story and issue is in the data.

## Load it

From `backend/`, after `setup_database.py` (which applies migrations 007 and 008):

```
python modules/demos/scripts/load_restaurant.py                    # full load, 2025-12-01 to 2026-11-30 (~10 s)
python modules/demos/scripts/verify_restaurant.py                  # row counts, planted issues, size, access rules
python modules/demos/scripts/load_restaurant.py --until 2026-12-19 # add every missing day up to this one
python modules/demos/scripts/load_restaurant.py --day 2026-12-20   # add or replace one day
```

`.github/workflows/daily-refresh.yml` runs the `--until` command every night with yesterday's
date (Baku), so the demo keeps growing by about 9 MB a month.

The full year is about 92,000 checks and 534,000 check lines, about 110 MB in
PostgreSQL. With Olist (about 260 MB) it fits Supabase's 500 MB free quota.

Without a computer: **Actions > Set up database > Run workflow**, mode
`restaurant`. It applies the migrations, loads the demo and runs both checks.
