import { useCallback, useEffect, useState } from 'react';

import { createTeam, listTeams, updateTeam } from '../api/client';
import { dataLabel, FIRST_TEAM, peopleLabel, toggled } from '../state/teams';
import { Field, useForm } from './AccessPages';
import Dialog from './Dialog';
import { PlusIcon } from './icons';

/**
 * The teams (owners only). Each has its own analyses, dashboards and files, and may use the data
 * sources ticked here. Who is in a team is chosen under Users.
 */
export default function TeamsDialog({ onClose }) {
  const [page, setPage] = useState(null); // { items, datasets } from GET /teams
  const [edited, setEdited] = useState(null); // the id of a team, or 'new'
  const [error, setError] = useState(null);
  const load = useCallback(() => listTeams().then(setPage).catch((err) => setError(err.message)), []);
  useEffect(() => {
    load();
  }, [load]);
  const saved = async () => {
    setEdited(null);
    await load();
  };

  return (
    <Dialog wide title="Teams" subtitle="A team sees only its own analyses, dashboards and files" onClose={onClose}>
      {error && <p className="error-text small" role="alert">{error}</p>}
      {!page && !error && <p className="muted small" role="status">Loading…</p>}
      {page && (edited === 'new' ? (
        <TeamForm datasets={page.datasets} onSaved={saved} onCancel={() => setEdited(null)} />
      ) : (
        <button type="button" className="pick pick-new" onClick={() => setEdited('new')}>
          <span className="row-gap"><PlusIcon size={16} /> New team</span>
        </button>
      ))}
      <ul className="user-list">
        {page?.items.map((team) => (
          <li key={team.id}>
            {edited === team.id ? (
              <TeamForm team={team} datasets={page.datasets} onSaved={saved} onCancel={() => setEdited(null)} />
            ) : (
              <>
                <div className="user-who">
                  <b>{team.name}</b>
                  <span className="muted small">{peopleLabel(team.people)}</span>
                  <span className="muted small">{dataLabel(team, page.datasets)}</span>
                </div>
                <div className="user-tools">
                  <button type="button" className="btn btn-small" aria-label={`Change ${team.name}`} onClick={() => setEdited(team.id)}>
                    Change
                  </button>
                </div>
              </>
            )}
          </li>
        ))}
      </ul>
      <p className="muted small">Choose the team of a person under Users. New people start in {page?.items.find((t) => t.id === FIRST_TEAM)?.name ?? 'the first team'}.</p>
    </Dialog>
  );
}

function TeamForm({ team = null, datasets, onSaved, onCancel }) {
  const [name, setName] = useState(team?.name ?? '');
  const [all, setAll] = useState(team ? team.datasets === null : false);
  const [chosen, setChosen] = useState(team?.datasets ?? []);
  const [submit, sending, error] = useForm(async () => {
    const body = { name, datasets: all ? null : chosen };
    await (team ? updateTeam(team.id, body) : createTeam(body));
    await onSaved();
  });
  return (
    <form className="access-form user-invite" onSubmit={submit}>
      <Field label="Name of the team" autoFocus maxLength={80} value={name} onChange={(event) => setName(event.target.value)} />
      <fieldset className="role-choice">
        <legend className="field-label">Data sources it may use</legend>
        <label>
          <input type="checkbox" checked={all} onChange={(event) => setAll(event.target.checked)} />
          <span><b>All</b> <span className="muted small">also the ones that are added later</span></span>
        </label>
        {!all && datasets.map((dataset) => (
          <label key={dataset.id}>
            <input type="checkbox" checked={chosen.includes(dataset.id)} onChange={() => setChosen(toggled(chosen, dataset.id))} />
            <span>{dataset.name}</span>
          </label>
        ))}
      </fieldset>
      {error && <p className="error-text small" role="alert">{error}</p>}
      <div className="actions">
        <button type="submit" className="btn btn-small btn-primary" disabled={sending}>{sending ? 'Saving…' : 'Save'}</button>
        <button type="button" className="btn btn-small" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
