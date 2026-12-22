import { useEffect, useRef, useState } from 'react';

import { DownloadIcon } from './icons';

export const EXPORT_FORMATS = [
  { format: 'pdf', label: 'PDF', hint: 'The report to read, share and print' },
  { format: 'pptx', label: 'PowerPoint', hint: 'Slides with charts you can edit' },
  { format: 'xlsx', label: 'Excel', hint: 'The data, metrics and SQL, with charts' },
];

/**
 * "Export": the report as it is now (with edited charts) as a PDF, PowerPoint or Excel
 * file. url(format) is the download address. A plain list of links in a popover: it
 * closes on Escape, on a click outside and after a choice.
 */
export default function ExportMenu({ url, what = 'this report' }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  const button = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const outside = (event) => {
      if (!box.current?.contains(event.target)) setOpen(false);
    };
    const escape = (event) => {
      if (event.key === 'Escape') {
        setOpen(false);
        button.current?.focus();
      }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [open]);

  return (
    <div className="export-menu" ref={box}>
      <button
        ref={button}
        type="button"
        className="btn btn-small"
        aria-expanded={open}
        aria-haspopup="true"
        title={`Download ${what} as a file`}
        onClick={() => setOpen((now) => !now)}
      >
        <DownloadIcon size={15} />
        Export
      </button>
      {open && (
        <ul className="export-list" aria-label={`Export ${what}`}>
          {EXPORT_FORMATS.map((item) => (
            <li key={item.format}>
              <a href={url(item.format)} download onClick={() => setOpen(false)}>
                <b>{item.label}</b>
                <span className="muted small">{item.hint}</span>
              </a>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
