import { useEffect, useState } from 'react';

import { acceptLink, checkLink, logIn, setUp } from '../api/client';
import { MIN_PASSWORD_LENGTH, passwordProblem } from '../state/session';
import { LogoIcon } from './icons';
import { Notice } from './Notice';

/** The pages in front of the app: log in, create the first owner, choose a password with a one-time link. */

function AccessPage({ title, children }) {
  return (
    <main className="access">
      <section className="access-card">
        <div className="row-gap">
          <div className="logo" aria-hidden="true"><LogoIcon size={19} /></div>
          <div className="side-title">AI Analytics</div>
        </div>
        <h1>{title}</h1>
        {children}
      </section>
    </main>
  );
}

/** Sends a form once at a time: [submit, sending, error]. problem(): what is wrong before it is sent, or null. */
export function useForm(send, problem = () => null) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const submit = async (event) => {
    event.preventDefault();
    const found = problem();
    setError(found);
    if (found) return;
    setSending(true);
    try {
      await send();
    } catch (err) {
      setError(err.message);
    } finally {
      setSending(false);
    }
  };
  return [submit, sending, error];
}

export function Field({ label, hint, ...input }) {
  return (
    <label className="access-field">
      <span className="field-label">{label}</span>
      <input className="field" required {...input} />
      {hint && <span className="muted small">{hint}</span>}
    </label>
  );
}

/** A new password, typed twice. */
export function NewPassword({ password, repeated, onPassword, onRepeated }) {
  return (
    <>
      <Field label="New password" type="password" autoComplete="new-password" value={password} maxLength={200}
        hint={`At least ${MIN_PASSWORD_LENGTH} characters. A sentence of a few words is strong and easy to remember.`}
        onChange={(event) => onPassword(event.target.value)} />
      <Field label="The same password again" type="password" autoComplete="new-password" value={repeated} maxLength={200}
        onChange={(event) => onRepeated(event.target.value)} />
    </>
  );
}

export function LoginPage({ onEntered, onBack }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [submit, sending, error] = useForm(async () => {
    await logIn(email, password);
    await onEntered();
  });
  return (
    <AccessPage title="Log in">
      <form className="access-form" onSubmit={submit}>
        <Field label="E-mail" type="email" autoComplete="username" autoFocus value={email}
          onChange={(event) => setEmail(event.target.value)} />
        <Field label="Password" type="password" autoComplete="current-password" value={password}
          onChange={(event) => setPassword(event.target.value)} />
        {error && <p className="error-text small" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" className="btn btn-primary" disabled={sending}>{sending ? 'Logging in…' : 'Log in'}</button>
          {onBack && <button type="button" className="btn" onClick={onBack}>Back</button>}
        </div>
      </form>
      <p className="muted small">No account, or forgot the password? Ask the owner of this workspace for a link.</p>
    </AccessPage>
  );
}

/** possible: the server has a setup code, so the first owner can be created. */
export function SetupPage({ possible, onEntered }) {
  const [person, setPerson] = useState({ code: '', name: '', email: '', password: '' });
  const [repeated, setRepeated] = useState('');
  const set = (name) => (event) => setPerson({ ...person, [name]: event.target.value });
  const [submit, sending, error] = useForm(async () => {
    await setUp(person);
    await onEntered();
  }, () => passwordProblem(person.password, repeated));
  if (!possible) {
    return (
      <AccessPage title="Not set up yet">
        <p>Nobody can log in here yet. Set <code>SETUP_CODE</code> on the server, restart it, and open this page again.</p>
      </AccessPage>
    );
  }
  return (
    <AccessPage title="Create the owner account">
      <p className="muted small">This is the first account. The owner invites everybody else.</p>
      <form className="access-form" onSubmit={submit}>
        <Field label="Setup code" type="password" autoComplete="off" autoFocus value={person.code} onChange={set('code')}
          hint="From the settings of the server (SETUP_CODE)." />
        <Field label="Your name" autoComplete="name" maxLength={80} value={person.name} onChange={set('name')} />
        <Field label="E-mail" type="email" autoComplete="username" value={person.email} onChange={set('email')} />
        <NewPassword password={person.password} repeated={repeated} onRepeated={setRepeated}
          onPassword={(password) => setPerson({ ...person, password })} />
        {error && <p className="error-text small" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" className="btn btn-primary" disabled={sending}>{sending ? 'Creating…' : 'Create account'}</button>
        </div>
      </form>
    </AccessPage>
  );
}

/** An invitation, or a link for a new password. onLeave: go to the app or the login without using it. */
export function LinkPage({ token, onEntered, onLeave }) {
  const [person, setPerson] = useState(null); // { name, email, invited }
  const [broken, setBroken] = useState(null);
  const [password, setPassword] = useState('');
  const [repeated, setRepeated] = useState('');
  useEffect(() => {
    let current = true;
    checkLink(token)
      .then((found) => current && setPerson(found))
      .catch((err) => current && setBroken(err.message));
    return () => {
      current = false;
    };
  }, [token]);
  const [submit, sending, error] = useForm(async () => {
    await acceptLink(token, password);
    await onEntered();
  }, () => passwordProblem(password, repeated));

  if (broken) {
    return (
      <AccessPage title="This link does not work">
        <Notice tone="bad">{broken}</Notice>
        <div className="actions"><button type="button" className="btn" onClick={onLeave}>Go to the login</button></div>
      </AccessPage>
    );
  }
  if (!person) return <AccessPage title="One moment"><p className="muted" role="status">Checking the link…</p></AccessPage>;
  return (
    <AccessPage title={person.invited ? `Welcome, ${person.name}` : 'Choose a new password'}>
      <p className="muted small">
        {person.invited ? 'Choose a password. You log in with it and ' : 'For '}<b>{person.email}</b>.
      </p>
      <form className="access-form" onSubmit={submit}>
        <input type="email" autoComplete="username" value={person.email} readOnly hidden />
        <NewPassword password={password} repeated={repeated} onPassword={setPassword} onRepeated={setRepeated} />
        {error && <p className="error-text small" role="alert">{error}</p>}
        <div className="actions">
          <button type="submit" className="btn btn-primary" disabled={sending}>{sending ? 'Saving…' : 'Save and log in'}</button>
        </div>
      </form>
    </AccessPage>
  );
}
