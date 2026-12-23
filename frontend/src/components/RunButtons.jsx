import { useState } from 'react';

import { useCanWork } from '../state/session';
import { shortName, statusInfo } from './format';
import { RunAgainIcon, StopIcon } from './icons';
import StatusPill from './StatusPill';

/** Sends an action once at a time and keeps its error. */
function useAction(action) {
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
  return { sent, error, press };
}

const ActionError = ({ error }) =>
  error && (
    <span className="error-text small" role="alert">
      {error}
    </span>
  );

/**
 * The status of a run that has not ended, and the way to stop it, in one button: a turning
 * ring (a still dot while the run waits for you), what the run is doing, and a stop square.
 * Pressing it stops the run. For a viewer it is only the status.
 */
export function RunStatusButton({ status, stopping, onStop }) {
  const canWork = useCanWork();
  const { sent, error, press } = useAction(onStop);
  if (!canWork) return <StatusPill status={status} />;
  const ending = stopping || sent;
  const info = statusInfo(status);
  const label = ending ? 'Stopping…' : status === 'pending' ? 'Queued' : info.label;
  return (
    <>
      <button
        type="button"
        className={`run-status tone-${ending ? 'muted' : status === 'pending' ? 'run' : info.tone}`}
        disabled={ending}
        onClick={press}
        title={ending ? undefined : 'Stop this run'}
        aria-label={ending ? 'Stopping' : `${label}. Stop this run`}
      >
        {!ending && status === 'awaiting_approval' ? (
          <i className="run-status-dot" aria-hidden="true" />
        ) : (
          <i className="run-status-ring" aria-hidden="true" />
        )}
        {label}
        {!ending && <StopIcon size={16} />}
      </button>
      <ActionError error={error} />
    </>
  );
}

/** Runs an ended run again, as a new run with the same question. The old one keeps its tab and its result. */
export function RunAgainButton({ onRunAgain, className = 'btn btn-small', label = 'Run again', title }) {
  const { sent, error, press } = useAction(onRunAgain);
  return (
    <>
      <button type="button" className={className} disabled={sent} onClick={press} title={title}>
        <RunAgainIcon size={15} />
        {sent ? 'Starting…' : label}
      </button>
      <ActionError error={error} />
    </>
  );
}

/** Both ways to repeat a run without a result: at the step that did not finish (when possible), or from the start. */
export function RepeatRunButtons({ continueFrom, onRunAgain, small = false }) {
  const size = small ? 'btn-small' : '';
  return (
    <div className="actions">
      {continueFrom && (
        <RunAgainButton
          onRunAgain={() => onRunAgain({ fromFailedStep: true })}
          className={`btn btn-primary ${size}`}
          label={`Continue from ${shortName(continueFrom)}`}
          title="The steps that finished are kept and not run again"
        />
      )}
      <RunAgainButton
        onRunAgain={() => onRunAgain()}
        className={`btn ${continueFrom ? '' : 'btn-primary'} ${size}`}
        label={continueFrom ? 'Run again from the start' : 'Run again'}
      />
    </div>
  );
}
