import { describe, expect, it } from 'vitest';

import { initials, linkAddress, linkToken, pageFor, passwordProblem, userState } from './session';

const visitor = { can_view: false, setup: 'done' };

describe('pageFor', () => {
  it('shows only the login page before a login', () => {
    expect(pageFor(visitor, null)).toBe('login');
    expect(pageFor({ can_view: true, setup: 'done' }, null)).toBe('app');
  });
  it('asks for the first owner on a new installation', () => {
    expect(pageFor({ ...visitor, setup: 'needed' }, null)).toBe('setup');
    expect(pageFor({ ...visitor, setup: 'no_code' }, null)).toBe('setup');
  });
  it('opens a one-time link first, also for somebody who is logged in', () => {
    expect(pageFor({ can_view: true, setup: 'done' }, 'abc')).toBe('link');
  });
  it('lets a visitor of a public site go to the login', () => {
    expect(pageFor({ can_view: true, setup: 'done' }, null, true)).toBe('login');
  });
});

describe('one-time links', () => {
  it('reads the token it wrote', () => {
    const address = linkAddress('a-B_9', 'https://example.com');
    expect(address).toBe('https://example.com/#invite=a-B_9');
    expect(linkToken(new URL(address).hash)).toBe('a-B_9');
  });
  it('finds no token in the other addresses of the app', () => {
    expect(linkToken('')).toBeNull();
    expect(linkToken('#analysis=1')).toBeNull();
  });
});

describe('people', () => {
  it('checks a new password', () => {
    expect(passwordProblem('short', 'short')).toMatch('at least 15');
    expect(passwordProblem('long enough now 1', 'long enough now 2')).toMatch('not the same');
    expect(passwordProblem('long enough now 1', 'long enough now 1')).toBeNull();
  });
  it('makes initials', () => {
    expect(initials('Ruslan')).toBe('R');
    expect(initials('  aysel  de la Cruz ')).toBe('AD');
  });
  it('says how far an invitation is', () => {
    const now = new Date('2026-12-23T10:00:00Z');
    const user = { active: true, has_password: false, link_expires_at: '2026-12-24T10:00:00Z' };
    expect(userState(user, now)).toBe('Invited');
    expect(userState({ ...user, link_expires_at: null }, now)).toBe('Invitation ended');
    expect(userState({ ...user, has_password: true }, now)).toBeNull();
    expect(userState({ ...user, active: false }, now)).toBe('Switched off');
  });
});
