import { useEffect, useState } from 'react';

import { CheckIcon, CopyIcon } from './icons';

/** Copies text to the clipboard. With children it is a labelled button, else a small icon. */
export default function CopyButton({ text, what, children }) {
  const [state, setState] = useState('idle'); // idle | copied | failed
  useEffect(() => {
    if (state === 'idle') return undefined;
    const timer = setTimeout(() => setState('idle'), 2000);
    return () => clearTimeout(timer);
  }, [state]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState('copied');
    } catch {
      setState('failed'); // no permission, or a page without https
    }
  };
  const said = { copied: 'Copied', failed: 'Could not copy' }[state];
  return (
    <button
      type="button"
      className={children ? 'btn btn-small' : 'icon-btn icon-btn-small'}
      onClick={copy}
      title={said ?? `Copy ${what}`}
      aria-label={said ?? `Copy ${what}`}
    >
      {state === 'copied' ? <CheckIcon size={15} /> : <CopyIcon size={15} />}
      {children && (said ?? children)}
    </button>
  );
}
