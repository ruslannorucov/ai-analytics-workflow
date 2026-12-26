# Activity log

Who did what, and when. An owner opens it from the account menu ("Activity log"). It answers
questions like "who approved this SQL?", "who exported this report?" and "who looked at this data?".

It is one table, `app.audit_log`, in the platform's own database. Nothing is written into the
databases that are analysed.

## What an entry says

| Column | Example |
|---|---|
| `at` | the moment, set by the database |
| `user_id`, `user_name`, `user_email`, `user_role` | copies: the entry stays true when the person gets another role |
| `action`, `outcome` | `sql.approved`; `done`, `refused` (not allowed, or a wrong password) or `failed` (an error of the server) |
| `target_type`, `target_id`, `target_name` | the analysis, dashboard, file or person it was about |
| `details` | the question, the full SQL, the format of an export, the old and the new role, the data sources |
| `address` | the network address of the browser (behind a proxy: set `CLIENT_IP_HEADER`) |

Recorded: logins and wrong passwords, people and roles, questions, approvals of a plan and of SQL with
the SQL itself, files, exports, every change of an analysis or dashboard, opening one of them, and
opening or exporting this log. The nightly refresh writes one entry as "The platform".

Good to know:

- **Opening something** is one entry per person and object in 30 minutes, because an open page asks
  the server again and again. Other filters on a dashboard are another look.
- **What did not happen** is not recorded: not found, not valid, not possible now.
- **Passwords, links and codes** are never in it. After a wrong login the typed address is only there
  when the account exists, because people type a password into the wrong field.
- **Questions and SQL are in it as they were written.** A name or an ID number that somebody typed into a
  question is there too. That is why only owners can read it.

## How it is written

```
request -> record_activity (app/api/deps.py) -> check of the role -> route -> answer
              ^ opens an Entry                                          |
              +-- done, or refused, or failed: INSERT <-----------------+  adds its details
```

- `app/audit/actions.py` gives every route its action. `tests/test_audit_api.py` walks through all
  routes of the API and fails for one that is neither there nor in `NOT_RECORDED` with a reason, so a
  new feature cannot be forgotten.
- The entry is written before the answer is sent, but after the action. When it cannot be written, the
  action stays done, and the server log has an `ERROR` line "The activity log could not be written".

## Nobody rewrites it

The application's database user (`app_writer`) may add and read entries. It has no right to change,
delete or backdate one (migration 030; `scripts/verify_database.py` tries it). There is no button and
no API route for it either.

The administrator of the database server can change everything in it, as in every database. Where
that matters, export the log regularly, or let the database server's own auditing watch the table.

## How long it is kept

For ever, unless `AUDIT_KEEP_MONTHS` is set. Then the nightly job removes older entries through one
function of the database, `app.prune_audit_log`. It refuses less than 12 months, and writes an
entry with how many it removed. The backups contain the log too.

## Export to Excel

The button exports the entries of the filters on the page, at most the newest 20,000. The second sheet says
which filters were used, who made the file, and whether something was cut.
