import { useEffect, useRef } from 'react';

import { CloseIcon } from './icons';

/** A modal window with a title: closes with its button, Escape or a click beside it (onClose). */
export default function Dialog({ title, subtitle, wide = false, onClose, children }) {
  const dialog = useRef(null);
  useEffect(() => {
    dialog.current.showModal(); // keeps the focus inside and closes on Escape
  }, []);
  return (
    <dialog ref={dialog} className={`dialog ${wide ? 'is-wide' : ''}`} aria-labelledby="dialog-title" onClose={onClose}
      onClick={(event) => event.target === dialog.current && dialog.current.close()}>
      <div className="dialog-body">
        <div className="dialog-head">
          <div>
            <h2 id="dialog-title">{title}</h2>
            {subtitle && <p className="muted small">{subtitle}</p>}
          </div>
          <button type="button" className="icon-btn icon-btn-small" aria-label="Close" onClick={() => dialog.current.close()}>
            <CloseIcon size={16} />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}
