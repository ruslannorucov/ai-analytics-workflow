import { MenuIcon, MoonIcon, PanelIcon, SunIcon } from './icons';

export default function Header({ title, theme, onTheme, onMenu, panelOpen, onTogglePanel, showPanelToggle }) {
  return (
    <header className="chat-head">
      <button type="button" className="icon-btn only-drawer" onClick={onMenu} aria-label="Open menu">
        <MenuIcon />
      </button>
      <h1 className="chat-title">{title}</h1>
      <div className="seg-group" role="group" aria-label="Theme">
        <button
          type="button"
          className={`seg ${theme === 'light' ? 'is-on' : ''}`}
          onClick={() => onTheme('light')}
          aria-pressed={theme === 'light'}
          aria-label="Light theme"
        >
          <SunIcon size={16} />
        </button>
        <button
          type="button"
          className={`seg ${theme === 'dark' ? 'is-on' : ''}`}
          onClick={() => onTheme('dark')}
          aria-pressed={theme === 'dark'}
          aria-label="Dark theme"
        >
          <MoonIcon size={16} />
        </button>
      </div>
      {showPanelToggle && (
        <button
          type="button"
          className="icon-btn only-desktop"
          onClick={onTogglePanel}
          aria-pressed={panelOpen}
          aria-label={panelOpen ? 'Hide detail panel' : 'Show detail panel'}
        >
          <PanelIcon />
        </button>
      )}
    </header>
  );
}
