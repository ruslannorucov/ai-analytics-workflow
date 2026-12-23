-- 026: Logins and roles (M2). They replace the shared access code of the demo.
--
--     app.users 1 --- n app.sessions      one row per browser that is logged in
--     app.users 1 --- 0..1 app.user_links the open invitation or "new password" link of a person
--
-- Nothing in these tables can be used to log in by whoever reads them: a password is stored
-- as a salted scrypt hash, and the secrets of sessions and links as SHA-256 hashes.

CREATE TABLE app.users (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email          text NOT NULL UNIQUE CHECK (email = lower(email) AND char_length(email) BETWEEN 3 AND 254),
    name           text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    role           text NOT NULL CHECK (role IN ('owner', 'member', 'viewer')),
    password_hash  text,
    active         boolean NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_login_at  timestamptz
);

COMMENT ON TABLE app.users IS 'People who can log in.';
COMMENT ON COLUMN app.users.role IS 'owner: everything, and the users; member: works with the data; viewer: looks and exports.';
COMMENT ON COLUMN app.users.password_hash IS 'app/auth/passwords.py. NULL: invited, no password chosen yet.';
COMMENT ON COLUMN app.users.active IS 'false: cannot log in. People are switched off, not erased.';

CREATE TABLE app.sessions (
    token_hash    text PRIMARY KEY,
    user_id       uuid NOT NULL REFERENCES app.users (id) ON DELETE CASCADE,
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_used_at  timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL
);
CREATE INDEX ix_sessions_user_id ON app.sessions (user_id);

COMMENT ON TABLE app.sessions IS 'Logged-in browsers. Deleting a row logs that browser out.';
COMMENT ON COLUMN app.sessions.token_hash IS 'SHA-256 of the secret in the session cookie.';

CREATE TABLE app.user_links (
    user_id     uuid PRIMARY KEY REFERENCES app.users (id) ON DELETE CASCADE,
    token_hash  text NOT NULL UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    expires_at  timestamptz NOT NULL
);

COMMENT ON COLUMN app.sessions.last_used_at IS 'To the nearest 5 minutes. A session that is not used ends before expires_at.';

COMMENT ON TABLE app.user_links IS
    'One-time links to choose a password. At most one per person: a new link ends the earlier one.';
COMMENT ON COLUMN app.user_links.token_hash IS 'SHA-256 of the secret in the link.';

GRANT SELECT, INSERT, UPDATE ON app.users TO app_writer;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.sessions TO app_writer;
GRANT SELECT, INSERT, UPDATE, DELETE ON app.user_links TO app_writer;
