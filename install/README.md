# Installation

For the person who runs the server. The platform is one application with its own PostgreSQL,
both in containers. Everything it stores stays on this machine.

Also in this package, in `documents/`: [security.md](documents/security.md) for your security team,
[user-guide.md](documents/user-guide.md) for the analysts, and [acceptance.md](documents/acceptance.md) with what to prepare
and what to check at the end.

## What you need

| | |
|---|---|
| Machine | Linux server (or a Mac with Docker Desktop), 2 processors, 4 GB memory, 20 GB disk |
| Software | Docker 25 or newer with Docker Compose 2.24 or newer |
| Internet | not needed to install; the application must reach the AI model to analyse: Google Gemini, or your own model inside your network |
| Package | `...-amd64.tar.gz` for Intel and AMD, `...-arm64.tar.gz` for a Mac with an Apple chip |

## Install

```
sha256sum -c analytics-*.sha256          # on a Mac: shasum -a 256 -c analytics-*.sha256
tar -xzf analytics-*.tar.gz
cd analytics-bank                         # the folder it made
./analytics.sh init                       # makes settings.env with new passwords
```

Open `settings.env` and fill in its first part (the model, the time zone, the
address). Then:

```
./analytics.sh start
```

Open the address it prints. The first page asks for the setup code (`SETUP_CODE` in
`settings.env`) and creates the first owner, who invites the others.

Keep a copy of `settings.env`, `connections.env`, `data-sources/` and `certificates/` in a safe place, apart from the backups. They are not
in a backup, and the first two hold passwords.

## Use your own AI model

Any server that speaks the OpenAI format works (vLLM, Ollama, a gateway of your organisation). In `settings.env`:

```
LLM_PROVIDER=openai_format
LLM_BASE_URL=https://models.example.internal/v1
LLM_MODEL=name-of-the-model
LLM_API_KEY=...
```

`./analytics.sh check-model` asks it one made-up question and says what works; `./analytics.sh start` applies it. With
it, nothing goes to Google. The model needs a context of at least 16,000 tokens. When your own authority signed the
certificate of the server, put the public certificate of that authority in `certificates/` and name it in `LLM_CA_FILE`.

## Connect your database

Without a data source people can analyse the Excel and CSV files they upload. For a database (PostgreSQL here; the
same steps for Oracle are below):

1. **In the database**, make a schema with views of what may be analysed. Leave out names, phone numbers
   and other personal data. Describe the views and their columns with `COMMENT ON`: the agents read that. Then
   a user who can only read them:

   ```sql
   CREATE ROLE collections_reader LOGIN PASSWORD '...' CONNECTION LIMIT 10;
   ALTER ROLE collections_reader SET default_transaction_read_only = on;
   GRANT USAGE ON SCHEMA collections_views TO collections_reader;
   GRANT SELECT ON ALL TABLES IN SCHEMA collections_views TO collections_reader;
   ```
2. **`connections.env`**: one line with its address. If the file is not there yet, copy `connections.env.example`.
3. **`data-sources/<id>.toml`**: what the data means. Copy `data-sources/example.toml.txt` and change it.
4. `./analytics.sh check-data` says what does not fit yet: the connection, rights the user should not have, names
   that do not exist, columns that look like personal data. It changes nothing.
5. `./analytics.sh start`

**Oracle** (12.1 or newer): the address is `oracle://collections_reader:...@db.example.internal:1521/SERVICE_NAME`. The
user gets `CREATE SESSION` and `SELECT` on the views, nothing else:

```sql
CREATE USER collections_reader IDENTIFIED BY "...";
GRANT CREATE SESSION TO collections_reader;
GRANT SELECT ON collections_views.loans TO collections_reader;
```

SQL in the file of the data source is Oracle SQL. TLS: `?protocol=tcps` at the end of the address. A server that
requires Oracle's native network encryption cannot be used; `check-data` says so.

The server connects from inside a container: the database has to accept connections from this machine, and
`localhost` means the container. For a database on this same machine use its name on the network, or
`host.docker.internal` with Docker Desktop.

**Several teams:** one database user, one line in `connections.env` and one file in `data-sources/` for each. The
owner makes the teams in the menu at the top right (**Teams**), ticks their data sources, and chooses the team of
each person under **Users**. A team sees only its own analyses, dashboards and files. Take the tick
"All" away from the team General when it should not see every data source.

## Other people on the network

As delivered, only the machine itself can open the platform. For others, put the HTTPS proxy of
your organisation (nginx, for example) in front of `127.0.0.1:8080`:

```
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;               # the live steps of an analysis arrive one by one
    proxy_read_timeout 1h;
    client_max_body_size 11m;          # uploaded files, up to 10 MB
}
```

and set `CLIENT_IP_HEADER=X-Real-IP` in `settings.env`. `BIND_ADDRESS=0.0.0.0` opens the port to
the network without HTTPS: passwords then travel unencrypted, so use it only for a short test.

After every change of a setting or a data source: `./analytics.sh start`.

## Every day

Nothing. At night (03:00 and 04:00, in your time zone) it refreshes the dashboards and writes a
backup to `backups/`. Backups older than 14 days are removed. The times and the days are in
`settings.env`.

**Copy `backups/` to another machine**, with your usual backup software: a backup on the same disk
does not survive that disk. The files hold users, analyses and uploaded data, so protect them.

```
./analytics.sh status       # what runs, and the newest backup
./analytics.sh logs app     # messages; also: setup, refresh, backup, db
./analytics.sh stop         # the data stays
```

## Who did what

Owners find the activity log in the menu at the top right: logins, questions, approved SQL, exports,
changes of roles. It is part of the platform's own database and of its backups, and nobody can change it in the
platform. It is kept for ever; `AUDIT_KEEP_MONTHS` in `settings.env` sets a limit (12 at least).

## Update

Unpack the new package over the same folder. Your `settings.env`, `connections.env`, `backups/` and the files you
made in `data-sources/` are not in it, so they stay.

```
tar -xzf analytics-bank-<new version>.tar.gz
cd analytics-bank
./analytics.sh update       # makes a backup, then changes over
```

To go back: unpack the older package again and restore the backup that the update made.

## Restore, or move to another machine

```
./analytics.sh restore analytics-2026-01-31_040000.dump
```

It replaces all data with that of the backup. The current data is kept until the backup is read
completely. Use the package version that made the backup, or a newer one.

On a new machine: unpack the package, put your `settings.env`, `connections.env`, `data-sources/` and the backup (in
`backups/`) into its folder, and run the same command.

## What runs

| Service | What | Network |
|---|---|---|
| `app` | the interface and the API | port 8080; reaches the AI model and your databases |
| `db` | PostgreSQL 16, in the volume `analytics_data` | only the other services |
| `setup` | creates and updates the tables at every start, then ends | only `db` |
| `refresh` | the dashboards, every night | reaches the AI model and your databases |
| `backup` | the backup, every night | only `db` |

The application runs without root rights and never gets the owner password of the database. Docker
starts everything again after the machine restarts. `docker volume rm analytics_data` deletes all
data for good.

## When something is wrong

| You see | Do |
|---|---|
| "It did not start" | read the lines above it, then `./analytics.sh logs` |
| it stops after a change in `data-sources/` or `connections.env` | `./analytics.sh check-data` |
| "address already in use" | another program uses 8080: change `PORT` |
| "the database refused the password" | `DB_ADMIN_PASSWORD` was changed: put back the one that `init` made |
| analyses fail, the rest works | the key or the way to the model: `./analytics.sh logs app` |
| "This machine already has the data of an installation" | use the `settings.env` of that installation |
| somebody forgot the password | an owner makes a new link under Users |
| the only owner forgot the password | `./analytics.sh reset-owner <e-mail>`, then the setup code again |
| analyses fail | `./analytics.sh check-model` |
| analyses fail behind a company proxy | set `HTTPS_PROXY`; for a model inside the network also `NO_PROXY` |
