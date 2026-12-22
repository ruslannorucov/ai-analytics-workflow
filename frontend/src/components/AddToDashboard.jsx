import { createContext, useContext, useEffect, useState } from 'react';

import { addDashboardCard, createDashboard, deleteDashboard, getCardPeriod, removeDashboardCard } from '../api/client';
import Dialog from './Dialog';
import { NEEDS_CODE } from './format';
import { CheckIcon, PlusIcon } from './icons';
import PeriodChoice from './PeriodChoice';

/** open(card, label): asks which dashboard a result goes to. App provides it for every report. */
export const AddToDashboardContext = createContext(null);

/** The button of one result. card: chartCard() or numberCard(); label: its name; small: only the icon. */
export function AddToDashboardButton({ card, label, small = false }) {
  const open = useContext(AddToDashboardContext);
  if (!open) return null;
  if (small) {
    return (
      <button type="button" className="icon-btn icon-btn-small" title="Add to dashboard"
        aria-label={`Add "${label}" to a dashboard`} onClick={() => open(card, label)}>
        <PlusIcon size={16} />
      </button>
    );
  }
  return (
    <button type="button" className="btn btn-small btn-soft" onClick={() => open(card, label)}>
      <PlusIcon size={15} /> Add to dashboard
    </button>
  );
}

/**
 * "Add to dashboard": the list of all dashboards, whatever data they show, and a new one.
 * Choosing one adds the result at once; the server copies it from the run and code places
 * it. Whether it is kept up to date is decided too; the choice is shown and can be changed
 * before. Undo takes it off again.
 */
export function AddToDashboardDialog({ card, label, dashboards, onChanged, onOpen, onClose }) {
  const [naming, setNaming] = useState(dashboards.length === 0); // the name of a new dashboard is asked
  const [title, setTitle] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState(null);
  const [added, setAdded] = useState(null); // { id, title, cardId }; cardId null: the dashboard was created for it
  const [period, setPeriod] = useState(null); // CardPeriod; null: not known (yet), then the server's choice counts

  useEffect(() => {
    let current = true;
    getCardPeriod(card)
      .then((found) => current && setPeriod(found))
      .catch(() => {}); // adding works without it
    return () => {
      current = false;
    };
  }, [card]);
  const chosen = period?.can_roll ? { ...card, period: period.mode } : card;

  const act = async (call) => {
    setSending(true);
    setError(null);
    try {
      setAdded(await call());
      onChanged();
    } catch (err) {
      setError(err.status === 401 ? NEEDS_CODE : err.message);
    } finally {
      setSending(false);
    }
  };
  const addTo = (item) => act(async () => ({ ...item, cardId: (await addDashboardCard(item.id, chosen)).id }));
  const create = (event) => {
    event.preventDefault();
    act(async () => {
      const made = await createDashboard(title.trim(), chosen);
      return { id: made.id, title: made.title, cardId: null };
    });
  };
  const undo = () => act(async () => {
    await (added.cardId ? removeDashboardCard(added.id, added.cardId) : deleteDashboard(added.id));
    return null;
  });

  return (
    <Dialog title="Add to dashboard" subtitle={label} onClose={onClose}>
      {added ? (
        <>
          <p className="row-gap" role="status">
            <CheckIcon size={18} className="tone-text-ok" /> <span>Added to <b>{added.title}</b>.</span>
          </p>
          <div className="actions">
            <button type="button" className="btn btn-small btn-primary" onClick={() => onOpen(added.id)}>Open dashboard</button>
            <button type="button" className="btn btn-small" disabled={sending} onClick={undo}>Undo</button>
          </div>
        </>
      ) : (
        <>
          {period && <PeriodChoice period={period} name="new-card-period" onChange={(mode) => setPeriod({ ...period, mode })} />}
          {dashboards.length > 0 && (
            <ul className="pick-list" aria-label="Your dashboards">
              {dashboards.map((item) => (
                <li key={item.id}>
                  <button type="button" className="pick" disabled={sending} onClick={() => addTo(item)}>
                    <span>{item.title}</span>
                    <span className="muted small">{item.card_count === 0 ? 'Empty' : `${item.card_count} ${item.card_count === 1 ? 'result' : 'results'}`}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {naming ? (
            <form className="stack" onSubmit={create}>
              <label className="label" htmlFor="new-dashboard-name">New dashboard</label>
              <input id="new-dashboard-name" className="field" value={title} maxLength={120} autoFocus
                placeholder="e.g. Branch sales" onChange={(event) => setTitle(event.target.value)} />
              <div className="actions">
                <button type="submit" className="btn btn-small btn-primary" disabled={sending || !title.trim()}>
                  Create and add
                </button>
              </div>
            </form>
          ) : (
            <button type="button" className="pick pick-new" disabled={sending} onClick={() => setNaming(true)}>
              <span className="row-gap"><PlusIcon size={16} /> New dashboard</span>
            </button>
          )}
        </>
      )}
      {error && <p className="error-text small" role="alert">{error}</p>}
    </Dialog>
  );
}
