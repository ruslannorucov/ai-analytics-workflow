import { useState } from 'react';

import { maskedByKind, tablePeriod } from '../state/uploads';
import { formatNumber } from './format';
import { LockIcon, SheetIcon } from './icons';

/**
 * What an uploaded file holds, as the server read it: its sheets (rows, columns, period)
 * and the personal data that was masked before it was stored. Shown under the data
 * picker when a file is the data of the next analysis.
 */
export default function FilePreview({ dataset, onRemove }) {
  const [confirm, setConfirm] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState(null);
  const profile = dataset.profile ?? {};
  const masked = maskedByKind(profile);

  const remove = async () => {
    setRemoving(true);
    setError(null);
    try {
      await onRemove(dataset.id);
    } catch (err) {
      setError(err.status === 401 ? 'Removing a file needs the access code.' : err.message);
      setRemoving(false);
    }
  };

  return (
    <section className="file-preview" aria-label={`File ${dataset.name}`}>
      <div className="row-between wrap">
        <div className="small muted">{dataset.filename}</div>
        {confirm ? (
          <div className="row-gap" role="group" aria-label="Remove this file?">
            <span className="small">Remove this file?</span>
            <button type="button" className="btn btn-small btn-danger" disabled={removing} onClick={remove}>
              Remove
            </button>
            <button type="button" className="btn btn-small" disabled={removing} onClick={() => setConfirm(false)}>
              Cancel
            </button>
          </div>
        ) : (
          <button type="button" className="btn btn-small" onClick={() => setConfirm(true)}>
            Remove file
          </button>
        )}
      </div>
      {error && (
        <p className="small tone-text-bad" role="alert">
          {error}
        </p>
      )}

      <ul className="file-sheets">
        {(profile.tables ?? []).map((table) => {
          const period = tablePeriod(table);
          return (
            <li key={table.name}>
              <span className="mini-tile" aria-hidden="true">
                <SheetIcon size={14} />
              </span>
              <span className="file-sheet-name">
                <b>{table.sheet}</b>
                <span className="small muted">
                  {[
                    `${formatNumber(table.rows)} rows`,
                    `${table.columns.length} columns`,
                    period,
                    table.sheet.toLowerCase() !== table.name ? `table ${table.name}` : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
            </li>
          );
        })}
      </ul>

      <div className={`file-privacy ${masked.length ? 'is-masked' : ''}`}>
        <LockIcon size={16} />
        {masked.length ? (
          <span>
            Personal data was masked before the file was stored: the agents and the AI model see tokens such as
            email_3f2a9c1d, never the values. {masked.map((m) => `${m.label} (${m.columns.join(', ')})`).join('; ')}.
          </span>
        ) : (
          <span>No personal data was found by name or pattern (e-mails, phone and card numbers, names).</span>
        )}
      </div>
    </section>
  );
}
