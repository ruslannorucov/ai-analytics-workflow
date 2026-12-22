import { useRef, useState } from 'react';

import { createDashboard, planDashboard } from '../api/client';
import { nameFromBrief } from '../state/plan';
import BriefForm from './BriefForm';
import { NEEDS_CODE } from './format';
import { ChartIcon } from './icons';

/**
 * The new dashboard screen: a brief that says what it should show, from which the Dashboard Agent
 * makes a plan (shown on the page of the dashboard), or only a name for an empty one.
 */
export default function NewDashboard({ onCreated }) {
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(null); // 'plan' | 'empty'
  const [error, setError] = useState(null);
  const made = useRef(null); // created, but its plan did not come: the next try uses the same one

  const create = async (what, call) => {
    setBusy(what);
    setError(null);
    try {
      onCreated(await call());
    } catch (err) {
      setError(err.status === 401 ? NEEDS_CODE : err.message);
      setBusy(null);
    }
  };
  const name = title.trim();
  const plan = (brief) => create('plan', async () => {
    made.current ??= (await createDashboard(name || nameFromBrief(brief))).id;
    await planDashboard(made.current, brief, !name);
    return made.current;
  });
  const empty = () => create('empty', async () => (await createDashboard(name)).id);

  return (
    <div className="main-scroll">
      <div className="main-col new-analysis">
        <div className="welcome-icon" aria-hidden="true">
          <ChartIcon size={26} />
        </div>
        <h2>Create a new dashboard</h2>
        <p className="muted">
          A dashboard shows the results of your analyses side by side. They can come from different data sources.
        </p>
        <div className="stack">
          <label className="label" htmlFor="dashboard-name">
            Name <span className="muted">(optional with a brief)</span>
          </label>
          <input id="dashboard-name" className="field" value={title} maxLength={120} disabled={Boolean(busy)}
            placeholder="e.g. Branch sales" onChange={(event) => setTitle(event.target.value)} />
        </div>
        <BriefForm busy={busy === 'plan'} error={error} onSubmit={plan}>
          <button type="button" className="btn" disabled={Boolean(busy) || !name} onClick={empty}
            title={name ? 'You add its charts from your analyses' : 'An empty dashboard needs a name'}>
            {busy === 'empty' ? 'Creating…' : 'Create it empty'}
          </button>
        </BriefForm>
      </div>
    </div>
  );
}
