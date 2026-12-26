# Database (Phase 1)

## Three schemas, three purposes

| Schema | Contents | Who can read | Who can write |
|---|---|---|---|
| `olist` | Raw tables, one per source CSV, same column names as the files | admin only | admin (loader) |
| `analytics` | Approved, documented views over `olist` | `analytics_reader` (AI agents) | nobody |
| `app` | Workflow history: `analyses` (M1), `analysis_messages` (the chat of an analysis or a dashboard, M1), `runs`, `run_steps`, `run_events`, `capability_gaps`, `uploads` (uploaded files as compressed DuckDB databases, M1 PR 6), `dashboards`, `dashboard_cards` ([dashboards.md](dashboards.md)), `users`, `sessions`, `user_links` ([logins.md](logins.md)), `audit_log` ([activity-log.md](activity-log.md)), `teams` ([teams.md](teams.md)) | `app_writer` (backend) | `app_writer` (insert/update, only rows of the [team](teams.md) it works for; delete only where rows are meant to go, such as sessions; `audit_log`: insert only) |
| `restaurant` | Raw restaurant demo tables (M1, synthetic POS data) | admin only | admin (loader) |
| `restaurant_analytics` | Approved, documented views over `restaurant` | `analytics_reader` (AI agents) | nobody |

Only `app` belongs to the platform. The other four are demo data: a package without the module
`demos` does not create them ([packages.md](packages.md)).

The restaurant demo has its own page: [restaurant-demo.md](restaurant-demo.md).

AI agents never see the raw tables. They query the `analytics` views, which:

- rename unclear columns and fix source typos (`product_name_lenght` becomes `name_length`),
- translate product categories to English,
- add ready-made business metrics (`analytics.order_delivery`: delivery days, delay days, `is_late`, `purchase_month`),
- carry a `COMMENT` on every view and column. Phase 2 sends these descriptions to the LLM as schema documentation.

If a company connects its own database later, the same pattern applies: its raw
tables stay private and only a curated set of views is exposed to the agents.

## Relationships

```
customers 1--* orders 1--* order_items *--1 products *..1 product_category_name_translation (no FK, see below)
                  |              |
                  |              *--1 sellers
                  +--* order_payments
                  +--* order_reviews
geolocation (zip code prefix, ~1M rows, no FK: not every customer/seller zip exists in it)
```

Data notes found while building the schema:

- `order_reviews.review_id` is not unique (814 duplicates); the primary key is `(review_id, order_id)`.
- Two product categories have no English translation, so `products` has no FK to the translation table; the view falls back to the Portuguese name.
- `customer_id` is unique per order. Use `customer_unique_id` to count real customers.
- Timestamps are Brazil local time; data covers 2016-09 to 2018-10 with incomplete months at both ends.

## Access control: defense in depth

`analytics_reader` is protected by independent layers, so a mistake in one is caught by another:

1. **Privileges** (the real wall): `USAGE` on `analytics` and `SELECT` on its views only. No access to `olist` or `app`, no `CREATE` anywhere. Views run with their owner's rights, so reading a view does not require access to the raw tables.
2. **Session defaults**: `default_transaction_read_only = on`, `statement_timeout = 30s`, `idle_in_transaction_session_timeout = 60s`, `search_path = analytics`. A session can change these, which is why layer 1 matters most.
3. **SQL guard** (Phase 2): only single `SELECT` statements on allowlisted views, forced `LIMIT`, per-query timeout.
4. **Human approval** (Phase 4 to 6): generated SQL is shown to the user before it runs.

`scripts/verify_database.py` and the `verify_*.py` scripts of the demo data prove layers 1 and 2 by actually trying forbidden operations.

## Setup

Run from the `backend/` folder with the virtual environment active. Set
`DATABASE_ADMIN_URL`, `ANALYTICS_DATABASE_URL` and `APP_DATABASE_URL` in
`backend/.env` first (see `.env.example`). Use letters and digits for the role
passwords, or URL-encode special characters.

```
python modules/demos/scripts/download_olist.py     # 9 CSV files into data/raw, SHA-256 verified (~126 MB)
python scripts/setup_database.py     # roles + migrations (safe to re-run)
python modules/demos/scripts/load_olist.py         # COPY all files in one transaction (~15 s locally)
python scripts/verify_database.py    # run history, users, permissions
python modules/demos/scripts/verify_olist.py   # row counts, FKs, permissions of the demo
```

`python scripts/check_database_urls.py` checks the shape of the three URLs first
(placeholders left in, Supabase's IPv6-only direct connection, pooler port, role
names, project refs, weak or reused role passwords) without connecting.

### Setup without a computer: GitHub Actions (Phase 7)

`.github/workflows/setup-database.yml` runs the same scripts on a GitHub runner.

1. In Supabase: **Connect > Session pooler**. Copy the URI (port 5432, user
   `postgres.<project-ref>`). Put the database password in place of `[YOUR-PASSWORD]`.
2. In GitHub: **Settings > Secrets and variables > Actions > New repository secret**:
   - `DATABASE_ADMIN_URL`: the URI from step 1.
   - `ANALYTICS_DATABASE_URL`: the same URI with the user `analytics_reader.<project-ref>`
     and a new password (16+ letters and digits).
   - `APP_DATABASE_URL`: the same URI with the user `app_writer.<project-ref>`
     and another new password.
3. **Actions > Set up database > Run workflow** (mode `full`). The last step must
   say that all checks passed. Mode `verify` runs only the checks.

The role passwords are set by the workflow itself: the database roles get the
passwords written in the URLs. A password that already works is not set again: Supabase's
pooler remembers the login, and a changed one (even to the same password) can cut the running
app off from the database. Use the session pooler, not the direct connection:
GitHub's runners have no IPv6. The loaded database takes about 260 MB of
Supabase's 500 MB free quota.

The migrations of the core live in `backend/db/migrations/`, those of a module (the demo data) in
`backend/modules/<name>/migrations/`. Their numbers run through both, and `setup_database.py` applies what is
installed in that order ([packages.md](packages.md#migrations)). A push to `main` that adds a migration
runs the setup workflow by itself (migrations and checks only). An
applied migration is never edited: changes go into a new numbered file.

## Dataset

Olist Brazilian E-Commerce Public Dataset (Kaggle), license CC BY-NC-SA 4.0
(non-commercial). It is demo data for this portfolio project; a commercial
version would connect each company's own database instead.
