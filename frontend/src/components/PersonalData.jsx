import { useEffect, useState } from 'react';

import { getPersonalData } from '../api/client';
import { reasonFor, settingFor, undecidedText } from '../state/personalData';
import { useSession } from '../state/session';
import CopyButton from './CopyButton';
import Dialog from './Dialog';
import { Notice } from './Notice';

/**
 * Personal data in the databases (owners): which columns are hidden, and which look personal
 * while nobody has decided about them. The decision itself is made in the template of the data
 * source, by the people who run the server, so this window only shows.
 */
export function PersonalDataDialog({ onClose }) {
  const [items, error] = usePersonalData();
  return (
    <Dialog wide title="Personal data" subtitle="Columns of the databases that hold data about people" onClose={onClose}>
      {error && <Notice tone="bad">{error}</Notice>}
      {!items && !error && <p className="muted">Looking through the data sources…</p>}
      {items?.map((item) => <DataSource key={item.id} item={item} />)}
      <p className="muted small">
        The search knows common names and formats, so it can miss a column. Uploaded files are not listed: they are
        masked when they arrive.
      </p>
    </Dialog>
  );
}

function DataSource({ item }) {
  const { name, hidden, suspicious, error } = item;
  return (
    <section className="personal-source">
      <h3>{name}</h3>
      {error && <Notice tone="bad">{error}</Notice>}
      {suspicious.length > 0 && (
        <div className="notice tone-wait">
          <b>Not decided yet. The AI model can read these columns now:</b>
          <ul>
            {suspicious.map((found) => (
              <li key={found.column}><code>{found.column}</code> {reasonFor(found)}</li>
            ))}
          </ul>
          <p className="small">
            To hide them, put this line in the template of the data source and restart the server. A column that is
            not about a person goes to <code>not_personal_columns</code> instead.
          </p>
          <div className="personal-setting">
            <code>{settingFor([...hidden, ...suspicious.map((found) => found.column)])}</code>
            <CopyButton what="setting" text={settingFor([...hidden, ...suspicious.map((found) => found.column)])} />
          </div>
        </div>
      )}
      {hidden.length > 0 && (
        <p>
          Hidden from the AI model, the screen and exports:{' '}
          {hidden.map((column, i) => <span key={column}>{i > 0 && ', '}<code>{column}</code></span>)}
        </p>
      )}
      {!error && !hidden.length && !suspicious.length && <p className="muted">Nothing found that looks personal.</p>}
    </section>
  );
}

/** For an owner, on the new analysis page: this data source has columns to decide about. */
export function PersonalDataWarning({ datasetId }) {
  const { can_manage: canManage } = useSession();
  return canManage ? <Warning datasetId={datasetId} /> : null;
}

function Warning({ datasetId }) {
  const [items] = usePersonalData();
  const [open, setOpen] = useState(false);
  const text = undecidedText(items, datasetId);
  if (!text) return null;
  return (
    <>
      <Notice tone="wait">
        {text}{' '}
        <button type="button" className="link-btn" onClick={() => setOpen(true)}>What to do</button>
      </Notice>
      {open && <PersonalDataDialog onClose={() => setOpen(false)} />}
    </>
  );
}

function usePersonalData() {
  const [items, setItems] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    getPersonalData().then((page) => setItems(page.items)).catch((err) => setError(err.message));
  }, []);
  return [items, error];
}
