import { useState } from 'react';

import { EditIcon, MenuIcon, MoonIcon, SunIcon } from './icons';

/** onRename(title): saves another name for the open analysis (null: there is nothing to rename). */
export default function Header({ title, theme, onTheme, onMenu, onRename }) {
  return (
    <header className="main-head">
      <button type="button" className="icon-btn only-drawer" onClick={onMenu} aria-label="Open menu">
        <MenuIcon />
      </button>
      <Title key={title} title={title} onRename={onRename} />
      <div className="seg-group" role="group" aria-label="Theme">
        <button
          type="button"
          className={`seg ${theme === 'light' ? 'is-on' : ''}`}
          onClick={() => onTheme('light')}
          aria-pressed={theme === 'light'}
          aria-label="Light theme"
        >
          <SunIcon size={16} />
        </button>
        <button
          type="button"
          className={`seg ${theme === 'dark' ? 'is-on' : ''}`}
          onClick={() => onTheme('dark')}
          aria-pressed={theme === 'dark'}
          aria-label="Dark theme"
        >
          <MoonIcon size={16} />
        </button>
      </div>
    </header>
  );
}

function Title({ title, onRename }) {
  const [draft, setDraft] = useState(null); // null: not editing
  const [error, setError] = useState(null);

  if (draft === null) {
    return (
      <div className="main-title-box">
        <h1 className="main-title" title={title}>{title}</h1>
        {onRename && (
          <button type="button" className="icon-btn icon-btn-small" title="Rename" aria-label="Rename this analysis"
            onClick={() => setDraft(title)}>
            <EditIcon size={15} />
          </button>
        )}
      </div>
    );
  }
  const save = async (event) => {
    event.preventDefault();
    const name = draft.trim();
    if (!name || name === title) return setDraft(null);
    try {
      await onRename(name);
      return setDraft(null);
    } catch (err) {
      return setError(err.message);
    }
  };
  return (
    <form className="main-title-box" onSubmit={save}>
      <input className="field title-field" value={draft} maxLength={120} autoFocus aria-label="Name of the analysis"
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => event.key === 'Escape' && setDraft(null)} />
      <button type="submit" className="btn btn-small btn-primary">Save</button>
      <button type="button" className="btn btn-small title-cancel" onClick={() => setDraft(null)}>Cancel</button>
      {error && <span className="error-text small" role="alert">{error}</span>}
    </form>
  );
}
