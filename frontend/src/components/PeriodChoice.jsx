import { periodHints } from '../state/dashboard';

const CHOICES = [
  ['rolling', 'Keep up to date'],
  ['fixed', 'Keep as it is'],
];

/**
 * Whether a card moves with the data. The server has chosen already (period.mode) and gives
 * the dates of both choices; what cannot move says why and offers no choice.
 */
export default function PeriodChoice({ period, name, onChange }) {
  if (!period.can_roll) {
    return <p className="muted small">Its numbers stay as they are. {period.why}</p>;
  }
  const hints = periodHints(period);
  return (
    <fieldset className="period-choice">
      <legend className="label">Period</legend>
      {CHOICES.map(([mode, label]) => (
        <label key={mode}>
          <input type="radio" name={name} checked={period.mode === mode} onChange={() => onChange(mode)} />
          <span>
            {label}
            <span className="muted small">{hints[mode]}</span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}
