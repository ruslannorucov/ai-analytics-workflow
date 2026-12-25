# Packages: one code base, two products

The platform is delivered in two packages built from the same code:

| Package | For | Contents | List |
|---|---|---|---|
| `bank` | a bank's own server and network | the core | [bank.toml](../packages/bank.toml) |
| `commercial` | our own service, the live site included | the core + `demos` | [commercial.toml](../packages/commercial.toml) |

A fix in the core reaches both. What a customer does not need is not switched off in its
package: it is not there, neither the code, nor the migrations, nor the data.

## Core and modules

```
backend/
  app/                  core: agents, workflow, dashboards, reports, logins, SQL guard, uploads
  db/migrations/        core: the schema app (run history, users) and the two database roles
  scripts/              core: set up and check the database, daily refresh (and developer scripts)
  modules/
    demos/              Olist e-commerce and the restaurant demo
      module.toml       what it is, and its default dataset
      datasets/         the dataset templates
      migrations/       its tables, views and grants
      scripts/          download, load and check the data
packages/
  bank.toml             modules = []
  commercial.toml       modules = ["demos"]
  build.py              puts one package together
```

Two rules keep them apart:

1. **The core never imports or names a module.** At startup it looks which folders are in
   `modules/` ([app/modules.py](../backend/app/modules.py)). There is no setting that turns a
   module on, so a bank's server cannot be configured into the commercial product.
2. **A package is a list of what goes in**, not of what stays out. A new file outside `app/` and
   `db/` is in no package until somebody adds it to `CORE` in
   [build.py](../packages/build.py), or puts it in a module.

Working on the code, everything in `modules/` is installed, as in the commercial package.

## Build a package

```
docker build -t ai-analytics-workflow .                       # commercial (Render builds this)
docker build --build-arg PACKAGE=bank -t analytics-bank .     # bank
```

Without Docker, for a look at what is inside:

```
python packages/build.py bank /tmp/bank
```

The image contains no settings. A bank's IT fills in its own from an empty template
([.env.example](../backend/.env.example) for now); ours are never part of a package.

## Migrations

The numbers of the migrations run through the core and all modules, because a view may need a
table that came before it. `setup_database.py` applies what is installed, in that order, and
refuses two files with one number. The database remembers a migration by its file name and
content, so moving a file into a module changes nothing where it was applied.

Migration 027 gives the two roles their access rules without the demos; until then they came
with migration 004, which also grants the Olist views and is therefore part of `demos`.

A new bank database has the schema `app` and nothing else. Until its first data source is
connected, people can log in and analyse the Excel and CSV files they upload.

## Tests

[tests/test_packages.py](../backend/tests/test_packages.py) builds both packages and

- fails when a file or a word of the demos gets into the bank package (two migrations that were
  applied long ago keep a word in a comment or an old default, which 027 removes),
- installs the bank package on an empty database, starts its server from its own files only,
  creates the owner, uploads a file and starts an analysis.

CI builds both images and checks which modules are in them.

## Not built yet

Each comes as a module of one package: Oracle and the bank's single sign-on (`bank`), the customer
panel, limits and billing (`commercial`).
