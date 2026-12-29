# Packages: one code base, two products

The platform is delivered in two packages built from the same code, and a trial version of the first:

| Package | For | Contents | List |
|---|---|---|---|
| `bank` | a bank's own server and network | the core | [bank.toml](../packages/bank.toml) |
| `bank-trial` | showing the bank package and trying it out | the core + `trial_bank` ([trial-bank.md](trial-bank.md)) | [bank-trial.toml](../packages/bank-trial.toml) |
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
    trial_bank/         a fictional bank: loans and debt collection
packages/
  bank.toml             modules = ["oracle"]
  bank-trial.toml       modules = ["oracle", "trial_bank"]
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

A module can also add a database that data sources read: `data_sources` in its `module.toml` names a file with
`DATA_SOURCE_TYPES` ([Oracle](oracle.md) is one). Python packages that only the module needs are in its own
`requirements.txt`; [build.py](../packages/build.py) adds them to those of the package.

Working on the code, everything in `modules/` is installed. The live database must not get
everything, so the workflows that change it (`setup-database.yml`, `daily-refresh.yml`) build the
commercial package first and run from it.

A module that brings its own data names a `setup` script in its `module.toml`. An installation runs
it at every start ([setup_modules.py](../backend/scripts/setup_modules.py)), after the migrations.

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
([settings.env.example](../install/settings.env.example)); ours are never part of a package.

## Hand it over: the install package

A customer gets one file. It holds the images, so the server needs Docker but no internet to
install, and nothing is published in an image registry.

```
packages/release.sh bank amd64 dist        # dist/analytics-bank-<version>-amd64.tar.gz + .sha256
packages/test_install.sh dist/analytics-bank-*.tar.gz
```

Without a computer: **Actions > Install package > Run workflow** builds it for a usual server
(`amd64`) and for a Mac with an Apple chip (`arm64`), installs each on an empty machine, and keeps
the files for 14 days. The same runs, without keeping the files, on a pull request that touches
the installation.

What is in the file comes from [install/](../install/): `compose.yml` (the services),
`analytics.sh` (the one command: install, update, back up, restore), `backup.sh`,
`settings.env.example`, `connections.env.example`, an example of a data source, the [README](../install/README.md) for the
customer's IT, and three documents: [security](../install/documents/security.md), a
[user guide](../install/documents/user-guide.md) and the [acceptance list](../install/documents/acceptance.md).

### Known vulnerabilities

```
python packages/scan.py dist/analytics-bank-*.tar.gz
```

[scan.py](../packages/scan.py) looks through both images with [Trivy](https://trivy.dev), an open-source scanner, and writes
three files beside the package that go to the customer with it: a list of the known vulnerabilities, and the parts list
(SBOM) of each image. A bank's security team asks for both. It fails when an update would fix a serious one.

**Actions > Install package** runs it for every package, and every Monday, because new vulnerabilities become known
without a change here. When the run on Monday fails: update, and hand over a new package.

So that there is less to find, the image has neither the test tools ([requirements-dev.txt](../backend/requirements-dev.txt))
nor `pip`.

Decisions behind it:

- **Its own PostgreSQL**, on a network without a way out. The history and the accounts stay on the
  customer's server.
- **Only the setup and the backup know the database owner.** The application does not get that
  password, as on the live site.
- **The nightly jobs are containers that wait for their time**, so IT has no scheduler to set up:
  [run_daily.py](../backend/scripts/run_daily.py) refreshes the dashboards, `backup.sh` makes the
  backup. The live site keeps its GitHub workflow.
- **A restore reads the backup into a second database first** and then lets the two change places,
  so a broken file never costs the current data.
- **An update starts with a backup** and does not go on without one.

## Migrations

The numbers of the migrations run through the core and all modules, because a view may need a
table that came before it. `setup_database.py` applies what is installed, in that order, and
refuses two files with one number. The database remembers a migration by its file name and
content, so moving a file into a module changes nothing where it was applied.

Migration 027 gives the two roles their access rules without the demos; until then they came
with migration 004, which also grants the Olist views and is therefore part of `demos`.

A new bank database has the schema `app` and nothing else. The bank's IT adds its data sources in two files
([install/README.md](../install/README.md#connect-your-database)). Until the first one is connected, people can log in and analyse the Excel and CSV files they upload.

## Tests

[tests/test_packages.py](../backend/tests/test_packages.py) builds the packages and

- fails when a file or a word of the demos gets into the bank package (two migrations that were
  applied long ago keep a word in a comment or an old default, which 027 removes),
- installs the bank package on an empty database, starts its server from its own files only,
  creates the owner, uploads a file and starts an analysis.

CI builds every image and checks which modules are in them.

## Not built yet

Each comes as a module of one package: the bank's single sign-on (`bank`), the customer
panel, limits and billing (`commercial`).
