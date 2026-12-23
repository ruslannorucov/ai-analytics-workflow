# Logins and roles (M2)

Everybody who opens the platform logs in with an e-mail address and a password. What they may do
depends on their role:

| | Viewer | Member | Owner |
|---|---|---|---|
| Open analyses and dashboards, filter, export reports | yes | yes | yes |
| Ask, approve plans and SQL, upload files, build and change dashboards | | yes | yes |
| Invite people, change roles, switch people off | | | yes |

The logins are part of the platform (table `app.users`), not an outside service, because it must also
run on a company's own server.

## How a login works

```
Browser                         FastAPI                               PostgreSQL (schema app)
  | POST /auth/login              |                                      |
  |  e-mail, password  ---------> | scrypt(password) = stored hash? ---- | users
  | <--- cookie: random token --- | keep SHA-256(token) ---------------> | sessions
  | GET /analyses + cookie -----> | SHA-256(token) -> user -> role? ---- | sessions, users
  | <--- 200, 401 or 403 -------- |                                      |
```

- **Passwords** are stored as scrypt hashes with a salt of their own (`app/auth/passwords.py`). scrypt
  needs 16 MB of memory for each try, which makes guessing from a stolen database slow and expensive.
  A password has at least 10 characters.
- **Sessions** are rows, not signed tokens (JWT): the owner can end one at once by switching a person
  off, and a new password ends all others. A login lasts 30 days.
- **The cookie** is `HttpOnly` (JavaScript cannot read it), `Secure` on https and `SameSite=Lax`. The
  database holds only a hash of its token, so a copy of the database opens no session.
- **Wrong passwords**: after 5 for one e-mail address, that address waits 15 minutes. This is kept in
  memory, so a restart forgets it, and anybody who knows an address can make it wait.
- **Other websites** cannot make a logged-in browser change something (`forbid_cross_site`).

## Where a permission is decided

In one place, `app/api/deps.py`. `main.py` puts `require_viewer` in front of every router except
`/health` and `/auth`; a route that changes something adds `require_member`. `tests/test_auth_api.py`
walks through all routes of the API, so a new one that is open by mistake fails the tests. The
interface hides what a role cannot do (`frontend/src/state/session.js`), but only the server protects it.

## The first owner

1. Set `SETUP_CODE` on the server (a long random text) and start it. A server that had
   `DEMO_ACCESS_CODE` needs no change: the old name still works for this.
2. Open the site. While there is no owner it shows "Create the owner account" and asks for the code.
3. Afterwards the code opens nothing. Do this right after the first start.

## Everybody else

Account menu (top right) > **Users** > Invite a person. The platform sends no e-mail: it shows a link
once, and the owner sends it. The link works once, for 7 days, and the invited person chooses a
password that the owner never sees. "New link" does the same for a forgotten password.

People are switched off, not deleted. The last owner cannot be switched off or lose the role.

**The only owner forgot the password:** as the database admin (in Supabase: SQL Editor) run

```sql
UPDATE app.users SET password_hash = NULL WHERE lower(email) = lower('owner@example.com');
```

The site then asks for the setup code again; use the same e-mail address.

## Who may look: `ACCESS_MODE`

| Value | Meaning |
|---|---|
| `private` (default) | Without a login there is only the login page. |
| `public_view` | Anybody can look like a viewer, for a public demo. Working needs a login. |
| `open` | No logins, everybody may do everything. Only for development on your own machine. |

## Not built yet

Which data sources a person may use, a record of who did what, and logging in with a company account
(SSO).
