import { useEffect, useRef, useState } from 'react';

import { changePassword } from '../api/client';
import { ACTIVITY_HASH } from '../state/location';
import { initials, passwordProblem, roleName, useSession } from '../state/session';
import { teamLabel } from '../state/teams';
import { Field, NewPassword, useForm } from './AccessPages';
import Dialog from './Dialog';
import { PersonalDataDialog } from './PersonalData';
import TeamsDialog from './TeamsDialog';
import UsersDialog from './UsersDialog';

/**
 * The person who is logged in, at the top right: their role, "Change password", "Log out" and,
 * for an owner, "Users", "Teams", "Activity log" and "Personal data". A visitor of a public site sees "Log in" instead.
 */
export default function AccountMenu() {
  const { user, can_manage: canManage, logOut, openLogin } = useSession();
  const [open, setOpen] = useState(false);
  const [dialog, setDialog] = useState(null); // 'users' | 'teams' | 'personal' | 'password'
  const [error, setError] = useState(null);
  const box = useRef(null);
  const button = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event) => {
      if (!box.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event) => {
      if (event.key !== 'Escape') return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  if (openLogin) return <button type="button" className="btn btn-small" onClick={openLogin}>Log in</button>;
  if (!user) return null; // a server without logins
  const show = (name) => {
    setOpen(false);
    setDialog(name);
  };
  return (
    <div className="account" ref={box}>
      <button ref={button} type="button" className="account-btn" aria-expanded={open} aria-haspopup="true"
        aria-label={`Your account: ${user.name}`} title={user.name} onClick={() => setOpen((now) => !now)}>
        {initials(user.name)}
      </button>
      {open && (
        <div className="account-menu">
          <div className="account-who">
            <b>{user.name}</b>
            <span className="muted small">{user.email}</span>
            <span className="muted small">{[roleName(user.role), teamLabel(user)].filter(Boolean).join(' · ')}</span>
          </div>
          {canManage && <button type="button" className="pick" onClick={() => show('users')}>Users</button>}
          {canManage && <button type="button" className="pick" onClick={() => show('teams')}>Teams</button>}
          {canManage && <a className="pick" href={ACTIVITY_HASH} onClick={() => setOpen(false)}>Activity log</a>}
          {canManage && <button type="button" className="pick" onClick={() => show('personal')}>Personal data</button>}
          <button type="button" className="pick" onClick={() => show('password')}>Change password</button>
          <button type="button" className="pick" onClick={() => logOut().catch((err) => setError(err.message))}>Log out</button>
          {error && <p className="error-text small" role="alert">{error}</p>}
        </div>
      )}
      {dialog === 'users' && canManage && <UsersDialog onClose={() => setDialog(null)} />}
      {dialog === 'teams' && canManage && <TeamsDialog onClose={() => setDialog(null)} />}
      {dialog === 'personal' && canManage && <PersonalDataDialog onClose={() => setDialog(null)} />}
      {dialog === 'password' && <PasswordDialog email={user.email} onClose={() => setDialog(null)} />}
    </div>
  );
}

function PasswordDialog({ email, onClose }) {
  const [current, setCurrent] = useState('');
  const [password, setPassword] = useState('');
  const [repeated, setRepeated] = useState('');
  const [done, setDone] = useState(false);
  const [submit, sending, error] = useForm(async () => {
    await changePassword(current, password);
    setDone(true);
  }, () => passwordProblem(password, repeated));
  return (
    <Dialog title="Change password" onClose={onClose}>
      {done ? (
        <p role="status">Your password is changed. Your other browsers are logged out.</p>
      ) : (
        <form className="access-form" onSubmit={submit}>
          <input type="email" autoComplete="username" value={email} readOnly hidden />
          <Field label="Current password" type="password" autoComplete="current-password" autoFocus value={current}
            onChange={(event) => setCurrent(event.target.value)} />
          <NewPassword password={password} repeated={repeated} onPassword={setPassword} onRepeated={setRepeated} />
          {error && <p className="error-text small" role="alert">{error}</p>}
          <div className="actions">
            <button type="submit" className="btn btn-primary" disabled={sending}>{sending ? 'Saving…' : 'Save'}</button>
          </div>
        </form>
      )}
    </Dialog>
  );
}
