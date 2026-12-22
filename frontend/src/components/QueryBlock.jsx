import CopyButton from './CopyButton';

/** One SQL query: what it is for, the SQL with a copy button, and what follows (children). */
export default function QueryBlock({ number, purpose, sql, children }) {
  return (
    <div className="query">
      <div className="query-purpose">
        {number && <span className="query-no">{number}</span>}
        <span className="query-title">{purpose}</span>
        <CopyButton text={sql} what="the SQL" />
      </div>
      <pre className="code">{sql}</pre>
      {children}
    </div>
  );
}
