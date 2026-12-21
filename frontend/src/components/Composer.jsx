import { useEffect, useRef, useState } from 'react';

import { FileIcon, PlusIcon, SendIcon, SheetIcon } from './icons';

/** The message box at the bottom. Enter sends, Shift+Enter starts a new line. */
export default function Composer({ value, onChange, onSubmit, sending, error, needsCode, onUnlock, dataset }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [code, setCode] = useState('');
  const input = useRef(null);

  // Grow with the text, up to a limit; a suggestion put into the box gets the focus.
  useEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [value]);

  const submit = (event) => {
    event.preventDefault();
    onSubmit();
  };

  return (
    <form className="composer" onSubmit={submit}>
      <div className="composer-inner">
        {menuOpen && (
          <div className="add-menu" role="menu">
            <div className="add-menu-title">Add data to your question</div>
            <button type="button" role="menuitem" className="add-item" disabled>
              <SheetIcon size={18} />
              <span>Excel file (.xlsx)</span>
              <span className="soon">soon</span>
            </button>
            <button type="button" role="menuitem" className="add-item" disabled>
              <FileIcon size={18} />
              <span>CSV file (.csv)</span>
              <span className="soon">soon</span>
            </button>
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
                  event.preventDefault(); // not the question form's submit
                  if (code.trim()) onUnlock(code.trim());
                }
              }}
            />
            <button type="button" className="btn btn-primary" disabled={!code.trim()} onClick={() => onUnlock(code.trim())}>
              Unlock
            </button>
          </div>
        )}
        <div className="composer-box">
          <button
            type="button"
            className="icon-btn"
            onClick={() => setMenuOpen((open) => !open)}
            aria-label="Add data: Excel or CSV"
            aria-expanded={menuOpen}
          >
            <PlusIcon size={22} />
          </button>
          <label htmlFor="question" className="sr-only">
            Your question
          </label>
          <textarea
            id="question"
            ref={input}
            rows={1}
            value={value}
            placeholder={`Ask a question about ${dataset?.name ?? 'your data'}…`}
            onChange={(event) => onChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) submit(event);
            }}
          />
          <button type="submit" className="icon-btn send-btn" disabled={!value.trim() || sending} aria-label="Send">
            <SendIcon />
          </button>
        </div>
        <p className="composer-hint">Answers come from the connected data. You approve the plan and every SQL query before they run.</p>
      </div>
    </form>
  );
}
