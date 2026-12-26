# Logins and roles (M2)

Everybody who opens the platform logs in with an e-mail address and a password. What they may do
depends on their role:

| | Viewer | Member | Owner |
|---|---|---|---|
| Open analyses and dashboards, filter, export reports | yes | yes | yes |
| Ask, approve plans and SQL, upload files, build and change dashboards | | yes | yes |
| Invite people, change roles, switch people off, make [teams](teams.md) | | | yes |
| Read the [activity log](activity-log.md) | | | yes |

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

- **Passwords** are stored as scrypt hashes with a salt of their own (`app/auth/passwords.py`), never
  encrypted: what is encrypted can be decrypted by whoever has the key. scrypt needs 16 MB of memory for
  each try, which makes guessing from a stolen database slow and expensive.
- **A new password** (`app/auth/password_rules.py`) has at least 15 characters and is not a well-known one
  (5,329 of them in `common_passwords.txt`), a repetition, or almost the person's name. There are no rules
  about digits or symbols and no change every few months, as the standards ask.
- **Sessions** are rows, not signed tokens (JWT): the owner can end one at once by switching a person
  off, and a new password ends all others. A browser that is not used for 7 days is logged out, and
  every browser after 30 days (`SESSION_IDLE_HOURS`, `SESSION_MAX_HOURS`; use hours in a bank).
- **The cookie** is `HttpOnly` (JavaScript cannot read it), `Secure` on https and `SameSite=Lax`. On https
  its name starts with `__Host-`, so no neighbouring site can plant one. The database holds only a hash
  of its token, so a copy of the database opens no session.
- **Wrong passwords** within 15 minutes: 5 for one account from one address, 20 for one account from
  anywhere, 50 from one address. So a guesser is stopped, and does not easily lock the real person out.
  This is kept in memory; a restart forgets it.
- **Other websites** cannot make a logged-in browser change something (`forbid_cross_site`), show the
  platform in a frame, or run a script in it (`SecurityHeadersMiddleware` in `app/web.py`).
- **The server's log** has every login and every wrong password, with the user's id and the address, never the password.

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

## Compared with the standards

Checked on 2026-12-23 by the authors against [OWASP ASVS 5.0](https://github.com/OWASP/ASVS/tree/v5.0.0/5.0/en)
(chapters V6 and V7, parts of V3), [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b/authenticators)
and the [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).
This is not a certificate; an independent test belongs before the first real customer data.

| Requirement | Here |
|---|---|
| Salted, slow password hash | scrypt N=2^14, r=8, p=5, one of the settings of the cheat sheet. The appendix of ASVS names a larger one (N=2^17, 128 MB for each login), which a 512 MB server cannot carry. |
| At least 15 characters without a second factor (NIST) | yes |
| No well-known passwords (ASVS 6.2.4) | yes |
| No rules about symbols, no forced change (6.2.5, 6.2.10) | yes |
| Limits against guessing, without locking people out (6.1.1, 6.3.1) | yes. NIST also wants an account disabled after 100 wrong tries in a row; here it only waits. |
| Same answer for an unknown address and a wrong password (6.3.8) | yes |
| Links are random, work once and end; the owner never knows a password (6.4.1, 6.4.6) | yes |
| Sessions end on the server: logout, switched off, idle, maximum (7.3, 7.4) | yes |
| Cookie flags, HSTS, CSP, no frames (3.3, 3.4) | yes |
| Second factor (6.3.3, level 2) | **no** |
| Passwords from known data leaks (6.2.12, level 2) | **no**: it would ask an outside service |
| A person sees their own open sessions (7.5.2, level 2) | **no** |

## Not built yet

A second factor; logging in with a company account (LDAP, Active Directory or SSO), which a bank will want
in place of passwords here. Which data sources a person may use depends on the [team](teams.md); who did what is
in the [activity log](activity-log.md).
