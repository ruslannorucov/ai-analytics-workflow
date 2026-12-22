import { CloseIcon, RobotIcon } from './icons';

/**
 * The round robot button at the bottom right that opens the chat.
 * `wiggle` changes (a counter) when an analysis has just finished: the robot shakes a
 * few times (not with reduced motion). `invitation`: a short bubble above it.
 */
export default function ChatLauncher({ wiggle, invitation, title = 'Ask your analyst', onOpen, onDismiss }) {
  return (
    <div className="launcher">
      {invitation && (
        <div className="launcher-bubble" role="status">
          <button type="button" className="launcher-bubble-text" onClick={onOpen}>
            {invitation}
          </button>
          <button type="button" className="icon-btn launcher-bubble-close" aria-label="Hide this tip" onClick={onDismiss}>
            <CloseIcon size={14} />
          </button>
        </div>
      )}
      <button
        type="button"
        key={wiggle} // a new key restarts the animation
        className={`launcher-btn ${wiggle ? 'is-wiggling' : ''}`}
        aria-label="Open chat with your analyst"
        title={title}
        onClick={onOpen}
      >
        <RobotIcon size={30} strokeWidth={1.8} />
      </button>
    </div>
  );
}
