import { statusInfo } from './format';

export default function StatusPill({ status, label }) {
  const info = statusInfo(status);
  return (
    <span className={`pill tone-${info.tone} ${status === 'running' ? 'is-live' : ''}`}>
      <i aria-hidden="true" />
      {label ?? info.label}
    </span>
  );
}
