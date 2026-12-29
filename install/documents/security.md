# Security overview

For the information security team that decides whether the platform may run in your network. It says what the
platform stores, what leaves the server, who can do what, and what it does not have.

## In short

- It runs on one server of yours, in Docker. Nothing is stored anywhere else, and we have no access to it.
- It reads your databases with a user that you create, through views that you choose. It cannot write to them.
- A person approves every SQL query of a new analysis before it runs.
- The only thing that leaves the server is the text for the AI model. With a model of your own, that stays in
  your network too.
- It sends us nothing: no usage statistics, no error reports, no license check.

## Connections

```
people --HTTPS--> your proxy --> app :8080 ---> your databases       (read only, a user you create)
                                  |    \-----> the AI model          (your own, or Google Gemini)
                                  v
                                 db    PostgreSQL with the platform's own data; no open port, no way out
```

| From | To | Port | Needed |
|---|---|---|---|
| browsers | your HTTPS proxy, which forwards to `127.0.0.1:8080` | 443 | yes |
| the server | your databases | 5432 (PostgreSQL), 1521 or 2484 (Oracle) | for each database you connect |
| the server | your AI model, or `generativelanguage.googleapis.com` | that of your model, or 443 | yes, one of them |

Nothing else has to be open, and no download happens during installation, start or update.

## What the AI model gets

| It gets | It does not get |
|---|---|
| the question and the chat, as people typed them | passwords and addresses of databases |
| names and descriptions of the approved views and columns | columns listed in `personal_columns`, and everything outside the approved views |
| the SQL and rows of its result: up to 50 for each query of an analysis; for a dashboard, the rows its charts draw | the full tables |
| for an uploaded file: the names of its sheets and columns, and rows of results like above | the values that were masked at the upload |

- **Your own model:** all of this stays in your network.
- **Google Gemini:** it goes to Google. Use a paid account: by [Google's terms](https://ai.google.dev/gemini-api/terms)
  (effective 23 March 2026) prompts of paid services are not used to improve its products and are logged for a limited
  time against abuse, while those of the free service are used and may be read by people. Your legal team should read the
  terms that are valid when you decide.

The rows of a result are your data even without names. Decide first which views may be asked about.

## Personal data

1. **Your views** leave out names, phone numbers and identity codes. This is the strongest protection.
2. **`personal_columns`** hides a column that a view has to keep. The value never leaves the database: not to the model, the
   screen, a dashboard or an export. Filtering by it is refused too.
3. **The platform looks for forgotten ones** and warns the owner. It finds the usual cases, not all: a person has to go through
   the list of columns once.
4. **Uploaded Excel and CSV files** are masked before they are stored. Names are found by the title of the column, and e-mail
   addresses, phone and card numbers also inside other text. A name in a free text can stay.

A question can contain a name because somebody typed it. It is stored and goes to the model as it was written.

## Five layers around the SQL of the AI

| Layer | What it does |
|---|---|
| Your database user | can only `SELECT`, only on the views you granted. `./analytics.sh check-data` reports rights it should not have |
| Transaction | read only, with a time limit, always rolled back |
| SQL guard | reads every query before it runs: one `SELECT`, only approved views and columns, no dangerous functions, a limit of rows |
| A person | sees the SQL and approves or rejects it |
| Activity log | keeps the SQL, who approved it and when |

Dashboards run the SQL of their cards again without asking: every night with new dates, and with the filters people set. A person
approved that SQL when the analysis was made; the guard and the database check it each time.

## Accounts

| Role | May |
|---|---|
| Viewer | open analyses and dashboards, filter, export |
| Member | also ask, approve SQL, upload files, build dashboards |
| Owner | also manage people and teams, and read the activity log |

- People belong to a team and see only its analyses, dashboards and files. PostgreSQL enforces it (row-level security).
- Passwords: at least 15 characters, no well-known ones, stored as scrypt hashes. Repeated wrong passwords have to wait.
- Sessions can be ended on the server at once. For a bank, set `SESSION_IDLE_HOURS=1` and `SESSION_MAX_HOURS=8`; the defaults
  are 7 and 30 days.
- **Not there yet:** single sign-on, LDAP and a second factor. Until then people have a password of their own here, and somebody
  has to switch off those who leave.

## Database accounts of the platform itself

| Account | Used by | May |
|---|---|---|
| `postgres` | setup and backup only | everything in the platform's own database |
| `app_writer` | the application | write the history; cannot change or delete the activity log |
| `analytics_reader` | the application | read approved views, if there are any in this database |

`./analytics.sh start` checks these rights every time and does not start the platform when one is wrong.

## What is stored, and where

| What | Where | For how long |
|---|---|---|
| people, analyses with their results, dashboards, uploaded files, activity log | the volume `analytics_data` | until somebody deletes it; the log for ever, or `AUDIT_KEEP_MONTHS` |
| backups of all that | `backups/`, readable by the installing user only | 14 days (`BACKUP_KEEP_DAYS`) |
| passwords and keys | `settings.env`, `connections.env`, readable by the installing user only | |
| messages of the services | Docker, 50 MB for each service; no passwords. An error message of a database can quote a value | the oldest go first |

**Encryption.** The platform does not encrypt the volume or the backups: use an encrypted disk, and encrypt the copies
of the backups. HTTPS comes from your proxy. TLS to your databases is part of their address in `connections.env`.

## The containers

No root in the application, a read-only file system, no Linux capabilities, no new privileges, no Docker socket. The database
has no port on the server and its network has no way out. There is no package installer in the running application. The
pages that describe the API are off.

## Known vulnerabilities

Every package is checked before it is handed over, and the check runs again every week. You get, beside the package:

- `...vulnerabilities.csv`: every known vulnerability of both images, also those without a fix,
- `...app.cdx.json` and `...db.cdx.json`: what is in the images (SBOM, CycloneDX), for your own scanner.

The rule: **no package leaves with a serious vulnerability (HIGH, CRITICAL) that an update would fix.** What stays in the list:

| Finding | Why it stays |
|---|---|
| Packages of Debian (`util-linux`, `sqlite`, `glibc`, ...) without a fix | Debian has not published one. The next package takes it. |
| `stdlib` in `gosu`, part of the official PostgreSQL image | It starts PostgreSQL as an unprivileged user and ends. Its authors [publish which findings are real](https://github.com/tianon/gosu/security). |
| `pillow`, CVE-2026-137940 (medium) | An error in `ImageMath`, which the platform does not use. No fix yet. |

## What we have not done

- No penetration test by an independent company, and no certificate (ISO 27001, SOC 2). We compared the logins with OWASP ASVS 5.0
  and NIST SP 800-63B-4 ourselves. Test it before real customer data is connected.
- One server, no automatic failover. A new server is ready after a restore of the newest backup.
- The administrator of the server can read and change everything, as with any software. Export the activity log
  regularly if that matters.

## If something happens

`./analytics.sh stop` stops everything at once and keeps the data. An owner can switch off one person under **Users**. To
cut the platform off from a database, lock its user there. The activity log and `./analytics.sh logs app` show what happened.
