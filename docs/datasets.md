# Datasets and templates (M1)

A run analyses one **dataset**. A dataset is a schema of approved views in the
analytics database plus a **template**: a TOML file with the business knowledge
the agents need about that data. The module `demos` brings two datasets, the module
`trial_bank` one ([packages.md](packages.md)):

| Id | Name | Schema | Template |
|---|---|---|---|
| `restaurant` (default) | Restaurant demo | `restaurant_analytics` | [restaurant.toml](../backend/modules/demos/datasets/restaurant.toml) |
| `ecommerce` | Olist e-commerce | `analytics` | [ecommerce.toml](../backend/modules/demos/datasets/ecommerce.toml) |
| `bank` ([trial-bank.md](trial-bank.md)) | Trial bank | `trial_bank_views` | [bank.toml](../backend/modules/trial_bank/datasets/bank.toml) |

The user picks the dataset under **Data sources** in the sidebar. The run
records it (`app.runs.dataset`, migration 009), and every agent of the run works
on that dataset only.

## Why templates

The views and their comments tell the agents what columns exist. They do not
tell them what the business means: that sales count only completed checks, that
service charge is not revenue, how food cost % is computed. Without that, two
runs can compute "revenue" in two different ways.

Analytics platforms solve this with a semantic layer, and we follow the same
idea in a small form:

| Our template | Snowflake Cortex Analyst | Databricks Genie | OSI (Open Semantic Interchange) |
|---|---|---|---|
| `instructions` | custom instructions | instructions | AI context |
| `metrics` | metrics | measures / SQL expressions | metrics |
| `dimensions` (values, synonyms) | dimensions with synonyms, sample values | column synonyms, value sampling | dimensions |
| `relationships` | relationships | join relationships | relationships |
| `verified_queries` | verified query repository | example SQL queries / trusted assets | - |
| `sample_questions` | - | sample questions | - |

Because the concepts match, a template can later be exported to or imported
from those formats.

## What a template holds

```toml
id = "restaurant"                 # must match the file name
name = "Restaurant demo"
description = "..."
domain = "restaurant"
schema = "restaurant_analytics"   # the views the agents may read
currency = "AZN"
# connection = "collections"      # optional: another database or user (CONNECTIONS__COLLECTIONS)
# allowed_views = ["orders", ...] # optional: narrow the allowlist (default: every readable view)
# personal_columns = ["customers.full_name", "customers.phone"]   # hidden from everything, see below
# not_personal_columns = ["orders.customer_state"]                # looks personal and is not: no warning
instructions = ["Sales count only completed checks ...", ...]
sample_questions = ["Why did Khatai branch sales drop in October 2026?", ...]
freshness_days = 2                # optional: warn when the latest data is older (Data Quality Agent)

[coverage]                        # where the data period is read: min/max of one date column
view = "orders"
column = "order_date"

[[dates]]                         # when a row happened: what the date filter of a dashboard uses
view = "orders"
column = "order_date"
also = { opened_at = "day", closed_at = "day" }   # optional: columns with the same date, and how exact they are

[[metrics]]
name = "net_sales"
description = "Revenue after discounts, from completed checks."
view = "orders"
expression = "sum(net_sales)"
filter = "status = 'completed'"
unit = "AZN"
synonyms = ["revenue", "sales", "satış"]

[[dimensions]]  # name, view, column, description, values, synonyms
[[relationships]]  # from_view, from_column, to_view, to_column, cardinality, description
[[verified_queries]]  # question, sql

[[quality_checks]]    # known problems of this data, checked by the Data Quality Agent
name = "duplicate_payments"
description = "payments recorded twice for the same check"
dimension = "uniqueness"          # completeness, uniqueness, validity, consistency, timeliness
views = ["payments"]              # the check runs only when a run read one of these views
sql = "SELECT count(*) AS failing_rows FROM ..."   # one number: rows with the problem (0 = pass)
severity = "warning"              # info, warning (default) or fail
recommendation = "Remove the second payment before summing payments."
```

A view can have several `[[dates]]`; the usual one comes first. A date that only describes
something is left out on purpose: `menu_items.launched_on` says when a dish was added, and a
filter on the last 30 days must not hide the older dishes. A view without a date is not
filtered by date, and the card says so ([dashboards.md](dashboards.md#filters)).

A quality check is a fixed query of the template, like a dbt test or a Soda check.
It runs through the SQL guard as `analytics_reader`, and only when the run read one
of its views, so a question about menu items does not pay for a payments check.
`test_every_template_query_runs` runs every check against the database.

The model is in [app/datasets/model.py](../backend/app/datasets/model.py). A
template holds no code and no credentials. Unknown keys are refused, so a typo
fails loudly at startup instead of being ignored.

## Personal data

Names, phone numbers, identity codes and card numbers are not needed for an analysis, and the
question, the schema and up to 50 result rows of every query go to the AI model. There are two
layers against that:

1. **The views of the database.** The best place: the agents read only approved views, so a view
   without the name and the phone number cannot give them away. The owner of the data decides which
   columns are personal, in writing, and builds the views without them.
2. **`personal_columns` of the template**, for a view that has to keep such a column, or for one
   that somebody adds to the view later. A column in this list does not exist for the platform:
   - the agents see only its name, with the note that it is hidden, so they can say why they cannot answer;
   - the SQL guard replaces the view by a subquery of its other columns
     ([data-source-layer.md](data-source-layer.md#sql-guard-rules)). Its values therefore never leave the
     database, and nothing after it (model, screen, dashboard, chat, export) can show them. A filter,
     a join or a count on the column is refused too: a count with a filter on a phone number also
     tells something about a person;
   - a name that is not in the database (a typing mistake, a renamed column) stops the data source
     with an error. It is never ignored.

**The warning.** The platform looks through the data sources for columns that look personal and are in
neither list (`app/personal_data.py`): by name (`phone`, `email`, `full_name`, `fin`, `iban` ...) and by
the text of 200 rows of each view (e-mail addresses, international phone numbers, card numbers). An owner
sees them on the new analysis page and in the account menu under **Personal data**, with the line for the
template; the server log has them too. `not_personal_columns` ends the warning for a column that is fine.

What this does not do:

- The search finds the usual cases, not all. A column `x7` with first names, or a name inside a free
  text comment, stays unnoticed. A person has to go through the list of columns once.
- It works from now on. Results that were stored before a column was marked keep their values: mark
  the columns before the first analysis, or delete the older analyses.
- It hides columns, not people. A customer number stays visible, because joins need it.

Uploaded files are different: nobody has prepared them, so their personal data is masked when they
arrive ([below](#uploaded-files-m1-pr-6)).

## How the agents use it

| Agent | Gets |
|---|---|
| Orchestrator | approved views, business rules, metric definitions, dimensions, joins, and the **data period** read from the database at the start of the run |
| SQL & Data Analysis | the same plus the verified example queries |
| Insight | the dataset's name, description and currency |

The data period comes from code, not from the LLM: the Orchestrator runs the
template's coverage query (through the SQL guard) and gets a sentence such as
"The data covers 2025-12-01 to 2026-12-19. December 2026 is incomplete: it has
data only up to day 19." That matters for the restaurant demo, which grows every
day: "the last three months" always means the last three complete months of the
data.

Everything else stays as before: the SQL is still checked by the guard and
approved by a person, and the numbers are still computed by code.

## Isolation

Each dataset has its own `DataSource`: its schema, read with the read-only role of `ANALYTICS_DATABASE_URL` or of
the connection its template names. An owner decides which [team](teams.md) may use it. The
SQL guard of a restaurant run refuses `analytics.*` views and the guard of an
e-commerce run refuses `restaurant_analytics.*`.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `DATASETS` | every template | Comma-separated dataset ids this server offers, in this order. |
| `DATASETS_DIR` | none | A folder with more templates, the data sources of this installation. |
| `CONNECTIONS__<NAME>` | none | The address of a database that templates name with `connection = "<name>"`. |
| `DEFAULT_DATASET` | the module's (`restaurant`) | Dataset of a run that names none (`POST /runs` without `dataset`). |

A package without any template starts too: `GET /datasets` is empty, its `default` is `null`, and
people analyse the files they upload. A run that names no dataset is then refused (422).

`ANALYTICS_SCHEMA` and `ANALYTICS_ALLOWED_TABLES` are gone: the schema and the
optional allowlist are now part of each template.

## Adding a dataset

To an installation, without touching the code: [install/README.md](../install/README.md#connect-your-database).
`scripts/check_data_sources.py` (`app/datasets/check.py`) then checks the template against the database.

To a module of this repository:

1. Create the schema with approved views and grant `SELECT` to `analytics_reader`
   (as in migrations 002 and 008).
2. Write `backend/modules/<module>/datasets/<id>.toml`, and put the migration in
   `backend/modules/<module>/migrations/`.
3. Go through its columns and put the personal ones in `personal_columns`, or better, leave them out
   of the views.
4. Run `python -m pytest tests/test_datasets.py tests/test_personal_data.py`. The tests check that every view
   and column the template names exists, that every dimension's `values` are the
   values in the data, and that every metric, coverage and verified query passes
   the SQL guard and returns data.

## Uploaded files (M1 PR 6)

An uploaded Excel or CSV file is a dataset too: `POST /uploads` returns its id
(`file_...`), and `POST /analyses` takes it as `dataset`. Its template is built
from the file by code (`app/uploads/template.py`, `kind = "file"`): the sheets as
tables, the original headers as column comments, the first date column as the
coverage, every date column as one that can be filtered, and instructions about masked personal data. It has no business rules or
verified queries; the agents learn the data from the schema and the Excel Agent's
profile. The data is read with DuckDB, not PostgreSQL; see
[agents.md](agents.md#excel-agent-m1-pr-6). Uploaded files are not in
`GET /datasets`; `GET /uploads` lists them.

## API

- `GET /datasets`: the datasets with name, description, currency and sample
  questions, and the default. Read from the templates only, no database call.
- `GET /datasets/personal-data` (owners): the hidden columns of each dataset, and those that look
  personal and are in neither list. Checked at most once an hour.
- `POST /runs` takes an optional `dataset`; an unknown one is a 422.
- Runs carry `dataset` in `GET /runs` and `GET /runs/{id}`.
- `GET /health` checks each dataset (`dataset_<id>`) and the run history.
