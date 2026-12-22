import { useState } from 'react';

import { SparkIcon } from './icons';

/** What a dashboard should show, in the user's words. children: more buttons beside the first one. */
export default function BriefForm({ initial = '', busy, error, label = 'What should it show?', onSubmit, children }) {
  const [brief, setBrief] = useState(initial);
  const ready = brief.trim().length >= 3 && !busy;
  const submit = (event) => {
    event.preventDefault();
    if (ready) onSubmit(brief.trim());
  };
  return (
    <form className="stack brief-form" onSubmit={submit}>
      <label className="label" htmlFor="dashboard-brief">{label}</label>
      <textarea id="dashboard-brief" className="field" rows={4} maxLength={2000} value={brief} disabled={busy}
        placeholder="e.g. Sales of the branches by month, the best selling dishes and the average check"
        onChange={(event) => setBrief(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) submit(event);
        }} />
      <p className="muted small">
        The Dashboard Agent finds the charts you already have and says which ones need a new analysis. You decide before
        anything starts.
      </p>
      {error && <p className="error-text small" role="alert">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn btn-primary" disabled={!ready}>
          <SparkIcon size={16} /> {busy ? 'Reading your brief…' : 'Plan the dashboard'}
        </button>
        {children}
      </div>
    </form>
  );
}
