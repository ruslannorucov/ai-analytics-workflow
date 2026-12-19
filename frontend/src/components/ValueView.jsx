import { humanize } from './format';

/** Shows a JSON value (an agent's input) as readable labels and lists instead of raw JSON. */
export default function ValueView({ value }) {
  if (value == null || value === '') return <span className="muted">none</span>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="muted">none</span>;
    return (
      <ul className="value-list">
        {value.map((item, index) => (
          <li key={index}>{typeof item === 'object' ? <ValueView value={item} /> : String(item)}</li>
        ))}
      </ul>
    );
  }
  if (typeof value === 'object') {
    return (
      <dl className="value-map">
        {Object.entries(value).map(([key, item]) => (
          <div key={key}>
            <dt>{humanize(key)}</dt>
            <dd>
              <ValueView value={item} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return <span>{String(value)}</span>;
}
