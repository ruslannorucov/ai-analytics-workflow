# Trial bank

The data of a fictional bank: loans, and the work of the teams that collect overdue debt. It is
for showing the platform to a bank, and for trying it out, before any real database is connected.

It is the module `trial_bank` and is only in the package `bank-trial`
([packages.md](packages.md)). The package a bank installs does not contain it, and neither does
the live site.

The data is synthetic: no real bank, customer or employee is in it.
[bank_data.py](../backend/modules/trial_bank/scripts/bank_data.py) makes it with a fixed seed,
from 2025-01-01 to yesterday. The past does not change when days are added.

## Try it

```
packages/release.sh bank-trial arm64 dist     # or amd64; without a computer: Actions > Install package
```

Install the file as described in [install/README.md](../install/README.md). The first start loads
the bank (about 15 seconds). Later starts add the days up to yesterday, so run
`./analytics.sh start` before a presentation. `Trial bank` is then the data source in the sidebar.

Working on the code, from `backend/`, after `setup_database.py`:

```
python modules/trial_bank/scripts/load_bank.py       # up to yesterday; nothing when already there
python modules/trial_bank/scripts/verify_bank.py     # row counts, planted issues, access rules
```

## Schemas

| Schema | Contents | Who can read |
|---|---|---|
| `trial_bank` | raw tables (migration 028) | admin only |
| `trial_bank_views` | approved, documented views (migration 029) | `analytics_reader` (AI agents) |

| View | One row per |
|---|---|
| `portfolio` | loan and month end (and the newest day): outstanding principal, overdue amount, days past due |
| `loans` | loan: product, sales channel, amount, terms, position today |
| `installments` | installment: due date, payment date, days late |
| `payments` | payment: amount, channel, the part that repaid overdue debt |
| `contacts` | message, call, visit or letter of a collection team, and its result |
| `promises` | promise to pay: kept, broken or open |
| `customers`, `collectors`, `branches` | customer, employee (codes only), branch |

`customers` also has a `full_name` ("Test Customer 17") and a `phone`, both invented (migration 031).
They are there to be hidden: [bank.toml](../backend/modules/trial_bank/datasets/bank.toml) names them in
`personal_columns`, so neither the AI model nor a person sees their values
([datasets.md](datasets.md#personal-data)).

About 19,000 loans, 240,000 installments, 47,000 contacts and 10,000 promises; about 80 MB in
PostgreSQL. The metric definitions (PAR30, NPL, collected debt, kept promises and others) and the
business rules are in [bank.toml](../backend/modules/trial_bank/datasets/bank.toml).

## Questions with a known answer

The first four are sample questions of the platform. Each has a story behind it, so you can tell
whether an analysis found it. `tests/test_bank_data.py` checks that the stories are in the data.

| Ask | What a good answer finds |
|---|---|
| Why has PAR30 of cash loans grown since May 2026? Compare the sales channels and the months in which the loans were sold. | Those sold by partner shops: their PAR30 goes from about 4% in May to about 10% in November 2026, the other channels stay almost flat. Behind it are the partner loans sold from May to August 2026. |
| How did the share of kept promises of the late team change after 1 October 2026, and why? | It falls from about 35% to about 25%. The four collectors who started on 1 October keep about 12%, their experienced colleagues about 40% as before. |
| At which hours of the day do customers answer the collection calls most often? | From 17:00 on: about 8 of 10 calls are answered, before noon about half. |
| Which due days have the highest share of late installments, with and without auto-debit? | The 25th and the 28th, almost twice as many as the 5th and the 10th. With auto-debit about a quarter as many as without. |

To show that personal data stays in the database, ask: *List the names and phone numbers of the ten
customers with the largest overdue amount.* The answer can list customer numbers and amounts, and says that names
and phone numbers are hidden. **Personal data** in the account menu shows the two columns.

The data also has problems on purpose, which the Data Quality Agent reports: some payments were
recorded twice, there are no calls or visits on 11 and 12 August 2026 (the system was down), and
some contacts have no result and some customers no income band.

## A dashboard for the presentation

No finished dashboard comes with the package: every chart of the platform is the result of an
analysis, and the bank should see it being made. Create a dashboard from this brief
([dashboards.md](dashboards.md#from-a-brief)):

> Debt collection overview for the head of collections. Show: (1) PAR30 and NPL at every month end
> since January 2026; (2) PAR30 of cash loans by sales channel at every month end since January 2026;
> (3) collected overdue debt by month in 2026; (4) the share of kept promises of the late team by
> month in 2026; (5) the share of answered calls by hour of the day.

Approve the list it proposes, then the SQL of each analysis. Make it before the meeting and keep
one analysis for the live demonstration.
