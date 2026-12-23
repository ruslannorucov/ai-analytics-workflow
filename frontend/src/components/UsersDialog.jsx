import { useCallback, useEffect, useState } from 'react';

import { inviteUser, listUsers, newUserLink, updateUser } from '../api/client';
import { linkAddress, roleName, ROLES, userState, useSession } from '../state/session';
import { Field, useForm } from './AccessPages';
import CopyButton from './CopyButton';
import Dialog from './Dialog';
import { formatDay } from './format';
import { PlusIcon } from './icons';

/**
 * Who has access (owners only). The platform sends no e-mail: a new person, a lost invitation
 * and a forgotten password all end in a one-time link that the owner copies and sends. It is
 * shown once; the server keeps only its hash.
 */
export default function UsersDialog({ onClose }) {
  const { user: me, reload: reloadSession } = useSession();
  const [users, setUsers] = useState(null);
  const [adding, setAdding] = useState(false);
  const [link, setLink] = useState(null); // { user, token } to send now
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(() => listUsers().then((page) => setUsers(page.items)).catch((err) => setError(err.message)), []);
  useEffect(() => {
    load();
  }, [load]);

  const act = async (call) => {
    setBusy(true);
    setError(null);
    try {
      await call();
      await load();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const change = (user, changes) => act(async () => {
    await updateUser(user.id, changes);
    if (user.id === me.id) await reloadSession(); // no longer an owner: this window closes with the menu
  });

  return (
    <Dialog wide title="Users" subtitle="Who can open this workspace" onClose={onClose}>
      {link && <LinkToSend link={link} />}
      {adding ? (
        <Invite onCancel={() => setAdding(false)} onInvited={async (invitation) => {
          setLink(invitation);
          setAdding(false);
          await load();
        }} />
      ) : (
        <button type="button" className="pick pick-new" onClick={() => {
          setAdding(true);
          setLink(null);
        }}>
          <span className="row-gap"><PlusIcon size={16} /> Invite a person</span>
        </button>
      )}
      {error && <p className="error-text small" role="alert">{error}</p>}
      {!users && !error && <p className="muted small" role="status">Loading…</p>}
      <ul className="user-list">
        {users?.map((user) => (
          <li key={user.id} className={user.active ? '' : 'is-off'}>
            <div className="user-who">
              <b>{user.name}{user.id === me.id && <span className="muted"> (you)</span>}</b>
              <span className="muted small">{user.email}</span>
              <span className="muted small">
                {userState(user) ?? (user.last_login_at ? `Last login ${formatDay(user.last_login_at)}` : 'Never logged in')}
              </span>
            </div>
            <div className="user-tools">
              <select className="field" aria-label={`Role of ${user.name}`} value={user.role} disabled={busy || !user.active}
                onChange={(event) => change(user, { role: event.target.value })}>
                {ROLES.map((role) => <option key={role.id} value={role.id}>{role.name}</option>)}
              </select>
              {user.active && user.id !== me.id && (
                <button type="button" className="btn btn-small" disabled={busy}
                  title={user.has_password ? 'For a forgotten password' : 'The earlier link stops working'}
                  onClick={() => act(async () => setLink(await newUserLink(user.id)))}>
                  New link
                </button>
              )}
              {user.id !== me.id && (
                <button type="button" className="btn btn-small" disabled={busy}
                  title={user.active ? 'Logged out at once, and cannot log in' : undefined}
                  onClick={() => change(user, { active: !user.active })}>
                  {user.active ? 'Switch off' : 'Switch on'}
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </Dialog>
  );
}

function LinkToSend({ link }) {
  const address = linkAddress(link.token);
  return (
    <section className="user-link" aria-label="Link to send">
      <p>
        Send this link to <b>{link.user.name}</b>. It works once, until {formatDay(link.user.link_expires_at)}, and is
        shown only now.
      </p>
      <div className="row-gap">
        <input className="field" readOnly value={address} aria-label="Link" onFocus={(event) => event.target.select()} />
        <CopyButton text={address} what="the link" />
      </div>
    </section>
  );
}

function Invite({ onInvited, onCancel }) {
  const [person, setPerson] = useState({ name: '', email: '', role: 'member' });
  const set = (name) => (event) => setPerson({ ...person, [name]: event.target.value });
  const [submit, sending, error] = useForm(async () => onInvited(await inviteUser(person)));
  return (
    <form className="access-form user-invite" onSubmit={submit}>
      <Field label="Name" autoFocus maxLength={80} value={person.name} onChange={set('name')} />
      <Field label="E-mail" type="email" autoComplete="off" value={person.email} onChange={set('email')} />
      <fieldset className="role-choice">
        <legend className="field-label">Role</legend>
        {ROLES.map((role) => (
          <label key={role.id}>
            <input type="radio" name="role" value={role.id} checked={person.role === role.id} onChange={set('role')} />
            <span><b>{roleName(role.id)}</b> <span className="muted small">{role.can}</span></span>
          </label>
        ))}
      </fieldset>
      {error && <p className="error-text small" role="alert">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn btn-small btn-primary" disabled={sending}>{sending ? 'Creating…' : 'Create link'}</button>
        <button type="button" className="btn btn-small" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
