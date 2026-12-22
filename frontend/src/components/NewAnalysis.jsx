import { useState } from 'react';

import { UPLOAD_ACCEPT } from '../state/uploads';
import FilePreview from './FilePreview';
import { CloseIcon, DatabaseIcon, SheetIcon, SparkIcon, UploadIcon } from './icons';
import { Notice } from './Notice';

/**
 * The new analysis screen: the brief (a question, or a few sentences of requirements),
 * the dataset it is about (a database, or an Excel/CSV file uploaded here) and sample
 * briefs. Start sends POST /analyses; the plan then comes back for approval before any
 * data is read. forDashboard: the dashboard it is started for ("Add chart"), if any.
 */
export default function NewAnalysis({
  forDashboard, onNoDashboard, value, onChange, onSubmit, sending, error, needsCode, onUnlock, datasets, dataset, onPickDataset, loadError,
  uploading, uploadError, onUpload, onRemoveUpload,
}) {
  const [code, setCode] = useState('');

  const submit = (event) => {
    event.preventDefault();
    onSubmit();
  };

  return (
    <div className="main-scroll">
      <form className="main-col new-analysis" onSubmit={submit}>
        <div className="welcome-icon" aria-hidden="true">
          <SparkIcon size={26} />
        </div>
        <h2>Start a new analysis</h2>
        <p className="muted">
          Describe what you want to know in your own words, in any language: the question, the period, what to compare.
          The agents plan the analysis, you approve the plan, then they query the data and explain the result.
        </p>
        {forDashboard && (
          <div className="for-dashboard">
            <span>For the dashboard <b>{forDashboard.title}</b>. When the analysis finishes, you choose which results go there.</span>
            <button type="button" className="icon-btn icon-btn-small" title="Not for a dashboard"
              aria-label="Not for a dashboard" onClick={onNoDashboard}>
              <CloseIcon size={16} />
            </button>
          </div>
        )}
        {loadError && <Notice tone="bad">{loadError}</Notice>}

        <div className="stack">
          <div className="label" id="dataset-label">
            Data
          </div>
          <div className="dataset-cards" role="radiogroup" aria-labelledby="dataset-label">
            {datasets.map((item) => (
              <button
                key={item.id}
                type="button"
                role="radio"
                aria-checked={item.id === dataset?.id}
                className={`dataset-card ${item.id === dataset?.id ? 'is-selected' : ''}`}
                onClick={() => onPickDataset(item.id)}
              >
                <span className="mini-tile" aria-hidden="true">
                  {item.kind === 'file' ? <SheetIcon size={14} /> : <DatabaseIcon size={14} />}
                </span>
                <span>
                  <b>{item.name}</b>
                  <span className="small muted dataset-card-text">{item.description}</span>
                </span>
              </button>
            ))}
            <div className={`dataset-card is-upload ${uploading ? 'is-busy' : ''}`}>
              <span className="mini-tile is-muted" aria-hidden="true">
                <UploadIcon size={14} />
              </span>
              <span>
                <b>{uploading ? 'Uploading…' : 'Upload Excel / CSV'}</b>
                <span className="small muted dataset-card-text">
                  {uploading
                    ? `Reading ${uploading}, masking personal data, storing its sheets`
                    : '.xlsx or .csv, up to 10 MB. Personal data is masked before it is stored.'}
                </span>
              </span>
              <input
                type="file"
                className="file-input"
                accept={UPLOAD_ACCEPT}
                aria-label="Upload an Excel or CSV file"
                disabled={Boolean(uploading)}
                onChange={(event) => {
                  const [file] = event.target.files;
                  event.target.value = ''; // the same file can be chosen again after an error
                  if (file) onUpload(file);
                }}
              />
            </div>
          </div>
          {uploadError && <Notice tone="bad">{uploadError}</Notice>}
          {dataset?.kind === 'file' && <FilePreview key={dataset.id} dataset={dataset} onRemove={onRemoveUpload} />}
        </div>

        <div className="stack">
          <label className="label" htmlFor="brief">
            Brief
          </label>
          <textarea
            id="brief"
            className="field brief-field"
            rows={6}
            value={value}
            placeholder={`e.g. Why did sales drop last month? Compare the branches and say what to check first.`}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) submit(event);
            }}
          />
        </div>

        {(dataset?.sample_questions ?? []).length > 0 && (
          <div className="stack">
            <div className="muted small">Or start from an example</div>
            <div className="chips">
              {dataset.sample_questions.map((text) => (
                <button type="button" key={text} className="chip" onClick={() => onChange(text)}>
                  {text}
                </button>
              ))}
            </div>
          </div>
        )}

        {error && (
          <div className="composer-error" role="alert">
            {error}
          </div>
        )}
        {needsCode && (
          <div className="access-code">
            <label htmlFor="access-code">Access code</label>
            <input
              id="access-code"
              type="password"
              autoComplete="current-password"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault(); // not the brief form's submit
                  if (code.trim()) onUnlock(code.trim());
                }
              }}
            />
            <button type="button" className="btn btn-primary" disabled={!code.trim()} onClick={() => onUnlock(code.trim())}>
              Unlock
            </button>
          </div>
        )}

        <div className="row-gap wrap">
          <button type="submit" className="btn btn-primary" disabled={value.trim().length < 3 || sending}>
            {sending ? 'Starting…' : 'Start analysis'}
          </button>
          <span className="muted small">You see the plan before any data is read. Ctrl + Enter also starts.</span>
        </div>
      </form>
    </div>
  );
}
