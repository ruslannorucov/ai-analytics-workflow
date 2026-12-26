# Teams

One installation, several teams that must not see each other's work: debt collection and card
risk in a bank, or two customers of a hosted service. A team has its own

- analyses, with their chats and reports,
- dashboards,
- uploaded files,
- list of data sources, each read with a database user of its own when that is wanted.

Everybody is in exactly one team. An installation starts with one team, **General**, which may use every
data source, so whoever needs no teams never notices them.

## For the owner

Account menu (top right):

- **Teams**: make a team, tick its data sources. A new team has none until you tick one; its people
  can still analyse files they upload.
- **Users**: the team of each person. A person who moves sees the work of the new team, and no longer
  that of the earlier one. What they made stays with the team.

The roles (Viewer, Member, Owner) are the same as before and apply inside the team. **An owner is in a team
too** and does not see the work of the others in the lists. An owner can move to another team, though, and that is
in the [activity log](activity-log.md), like every change of a team. The log itself shows the questions and the SQL
of all teams, because it is there to control everybody.

A team that loses a data source keeps its results. New questions about it are refused, and its cards on
dashboards are no longer refreshed.

## A database user for each team

The list of data sources is a rule of the platform. The stronger one is in the database: a user for each team, who can read
only the views of that team. A template names its connection, and the address with the password is a setting:

```toml
# data-sources/collections.toml
schema = "collections_views"
connection = "collections"
```
```
CONNECTIONS__COLLECTIONS=postgresql://collections_reader:...@db.example.internal:5432/warehouse
```

A connection that is named and not set stops the start of the server. It never falls back to
`ANALYTICS_DATABASE_URL`, whose user reads other data. How to add a data source to an installation:
[install/README.md](../install/README.md#connect-your-database).

## How it works

```
request -> cookie -> user -> team
                              |
              enter_team (app/api/deps.py) puts it in a context variable (app/teams/scope.py)
                              |
        +---------------------+----------------------+
        | RunRepository                              | DatasetCatalog
        | set_config('app.team_id', <team>, true)    | offers only the data sources of the team
        v                                            v
  row-level security of PostgreSQL             "Unknown dataset"
  shows only rows of the team
```

- **Row-level security (RLS)** is a rule on a table that PostgreSQL adds to every query by itself. With it, whose rows are
  visible is written once, in [migration 032](../backend/db/migrations/032_teams.sql), and not in the `WHERE` of
  about a hundred queries, where one can be forgotten. An object of another team answers like one that does not
  exist: 404.
- `app.analyses`, `app.dashboards` and `app.uploads` have a `team_id`, filled in by the database from the
  transaction. Runs, steps, events, messages, reports and cards follow the analysis or dashboard they belong to.
- **Background work** goes on for the team of the request that started it (`in_this_scope`).
- **Work of the platform itself** (recovery after a restart, the daily limit of tokens) says `every_team()`. It
  can read everything and add nothing.
- The nightly refresh takes one team after the other.
- Without a login (`ACCESS_MODE=public_view` or `open`) a request works for the first team.

What it does not protect against: somebody who has the password of `app_writer` can set any team. The rule is there for
mistakes in the application.

## Tests

[tests/test_teams.py](../backend/tests/test_teams.py) calls **every** route that names an analysis, a run, a
dashboard or a file as a person of another team and expects 404, checks that every route with data enters
the team, and that a new table of the schema `app` has the rule or a reason not to.
[tests/test_connections.py](../backend/tests/test_connections.py) covers the connections.

## Not built yet

A person in several teams at once; an owner for one team only, which a hosted service with several customers
needs (step 10 of the plan); the team from the group of a company login (SSO).
