import { useState } from 'react';

import { createDashboard } from '../api/client';
import { NEEDS_CODE } from './format';
import { ChartIcon } from './icons';

/** The new dashboard screen: only its name. What it shows comes from analyses. */
export default function NewDashboard({ onCreated }) {
  const [title, setTitle] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);

  const submit = async (event) => {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      onCreated((await createDashboard(title.trim())).id);
    } catch (err) {
      setError(err.status === 401 ? NEEDS_CODE : err.message);
      setSending(false);
    }
  };

  return (
    <div className="main-scroll">
      <form className="main-col new-analysis" onSubmit={submit}>
        <div className="welcome-icon" aria-hidden="true">
          <ChartIcon size={26} />
        </div>
        <h2>Create a new dashboard</h2>
        <p className="muted">
          A dashboard shows the results of your analyses side by side. They can come from different data sources.
        </p>
        <div className="stack">
          <label className="label" htmlFor="dashboard-name">Name</label>
          <input id="dashboard-name" className="field" value={title} maxLength={120} autoFocus
            placeholder="e.g. Branch sales" onChange={(event) => setTitle(event.target.value)} />
        </div>
        {error && <div className="composer-error" role="alert">{error}</div>}
        <div className="row-gap wrap">
          <button type="submit" className="btn btn-primary" disabled={sending || !title.trim()}>
            {sending ? 'Creating…' : 'Create dashboard'}
          </button>
          <span className="muted small">You add its charts from your analyses next.</span>
        </div>
      </form>
    </div>
  );
}
