/** A one-line message in the page: tone is bad, wait, muted or ok. */
export function Notice({ tone, children }) {
  return (
    <div className={`notice tone-${tone}`} role={tone === 'bad' ? 'alert' : 'status'}>
      {children}
    </div>
  );
}
