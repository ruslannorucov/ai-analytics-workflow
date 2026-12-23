import { createContext, useContext } from 'react';

/**
 * Who is logged in, for every component: GET /auth/session plus reload(), logOut() and
 * openLogin() (null when nobody has to log in). The server checks every request again; this only
 * decides which buttons are shown.
 */
export const SessionContext = createContext({ user: null, can_view: true, can_work: true, can_manage: false, login: false });

export const useSession = () => useContext(SessionContext);
/** May this person ask, approve, upload and build? A viewer looks, filters and exports. */
export const useCanWork = () => useSession().can_work;

export const MIN_PASSWORD_LENGTH = 15; // app/auth/password_rules.py, which also refuses well-known passwords

export const ROLES = [
  { id: 'owner', name: 'Owner', can: 'Everything, and decides who has access' },
  { id: 'member', name: 'Member', can: 'Asks, approves SQL, uploads files, builds dashboards' },
  { id: 'viewer', name: 'Viewer', can: 'Looks at analyses and dashboards, exports reports' },
];
export const roleName = (id) => ROLES.find((role) => role.id === id)?.name ?? id;

/** Which page a person sees: 'link' | 'setup' | 'login' | 'app'. token: of a one-time link in the address. */
export function pageFor(session, token, loggingIn = false) {
  if (token) return 'link';
  if (session.can_view && !loggingIn) return 'app';
  return session.setup === 'done' ? 'login' : 'setup';
}

// The token is behind the #, which browsers do not send to a server: it stays out of its logs.
export const linkAddress = (token, origin = window.location.origin) => `${origin}/#invite=${token}`;
export const linkToken = (hash) => new URLSearchParams(hash.replace(/^#/, '')).get('invite');

/** What is wrong with a new password, or null. */
export function passwordProblem(password, repeated) {
  if (password.length < MIN_PASSWORD_LENGTH) return `Use at least ${MIN_PASSWORD_LENGTH} characters.`;
  if (password !== repeated) return 'The two passwords are not the same.';
  return null;
}

/** "Ruslan Norucov" -> "RN" */
export const initials = (name) =>
  name.split(/\s+/).filter(Boolean).slice(0, 2).map((word) => word[0].toUpperCase()).join('');

/** What the list of users says about somebody, apart from the role. */
export function userState(user, now = new Date()) {
  if (!user.active) return 'Switched off';
  if (!user.has_password) return user.link_expires_at && new Date(user.link_expires_at) > now ? 'Invited' : 'Invitation ended';
  return null;
}
