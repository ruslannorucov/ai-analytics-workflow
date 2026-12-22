import { useState } from 'react';

import { ReplayIcon, StopIcon } from './icons';

/** Runs an action once at a time and shows its error. */
function ActionButton({ action, label, busyLabel, busy = false, icon: Icon, className = 'btn btn-small' }) {
  const [sent, setSent] = useState(false);
  const [error, setError] = useState(null);
  const press = async () => {
    setSent(true);
    setError(null);
    try {
      await action(); // stays "sent": the run's next event takes this button off the screen
    } catch (err) {
      setError(err.message);
      setSent(false);
    }
  };
  const working = busy || sent;
  return (
    <>
      <button type="button" className={className} disabled={working} onClick={press}>
        <Icon size={15} />
        {working ? busyLabel : label}
      </button>
      {error && (
        <span className="error-text small" role="alert">
          {error}
        </span>
      )}
    </>
  );
}

/** Stops a run. A working run ends when its current step lets go, so "Stopping…" can take a moment. */
export const StopButton = ({ stopping, onStop }) => (
  <ActionButton action={onStop} label="Stop" busyLabel="Stopping…" busy={stopping} icon={StopIcon} />
);

/** Runs a failed, stopped or rejected run again, as a new run with the same question. */
export const RunAgainButton = ({ onRunAgain, className }) => (
  <ActionButton action={onRunAgain} label="Run again" busyLabel="Starting…" icon={ReplayIcon} className={className} />
);
