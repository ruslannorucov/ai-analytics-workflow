import { useCallback, useEffect, useMemo, useState } from 'react';

import { getSession, logOut, onAccessChanged } from './api/client';
import App from './App';
import { LinkPage, LoginPage, SetupPage } from './components/AccessPages';
import { Notice } from './components/Notice';
import { linkToken, pageFor, SessionContext } from './state/session';

/**
 * In front of the app: who is this? Without a login (and unless the server lets visitors
 * look) only the login page is shown, and the app behind it is not even started.
 */
export default function Root() {
  const [session, setSession] = useState(null);
  const [error, setError] = useState(null);
  const [token, setToken] = useState(() => linkToken(window.location.hash)); // of a one-time link
  const [loggingIn, setLoggingIn] = useState(false); // a visitor of a public site pressed "Log in"

  const reload = useCallback(async () => {
    setError(null);
    try {
      setSession(await getSession());
    } catch (err) {
      setError(err.message);
    }
  }, []);
  useEffect(() => {
    reload();
    onAccessChanged(reload); // the login ended, or the owner changed the role
  }, [reload]);
  useEffect(() => {
    const read = () => setToken(linkToken(window.location.hash));
    window.addEventListener('hashchange', read);
    return () => window.removeEventListener('hashchange', read);
  }, []);

  const entered = useCallback(async () => {
    if (linkToken(window.location.hash)) window.history.replaceState(null, '', window.location.pathname);
    setToken(null);
    setLoggingIn(false);
    await reload();
  }, [reload]);
  const leave = useCallback(async () => {
    await logOut();
    window.history.replaceState(null, '', window.location.pathname); // the next person starts at the beginning
    await reload();
  }, [reload]);
  const value = useMemo(
    () => session && { ...session, reload, logOut: leave, openLogin: session.login && !session.user ? () => setLoggingIn(true) : null },
    [session, reload, leave],
  );

  if (!session) {
    return (
      <main className="access">
        {error ? (
          <Notice tone="bad">
            {error} <button type="button" className="link-btn" onClick={reload}>Try again</button>
          </Notice>
        ) : (
          <p className="muted" role="status">Loading…</p>
        )}
      </main>
    );
  }
  const page = pageFor(session, token, loggingIn);
  if (page === 'link') return <LinkPage key={token} token={token} onEntered={entered} onLeave={entered} />;
  if (page === 'setup') return <SetupPage possible={session.setup === 'needed'} onEntered={entered} />;
  if (page === 'login') return <LoginPage onEntered={entered} onBack={session.can_view ? () => setLoggingIn(false) : null} />;
  return (
    <SessionContext.Provider value={value}>
      <App key={session.user?.id ?? 'visitor'} />
    </SessionContext.Provider>
  );
}
