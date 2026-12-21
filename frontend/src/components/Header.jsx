import { MenuIcon, MoonIcon, SunIcon } from './icons';

export default function Header({ title, theme, onTheme, onMenu }) {
  return (
    <header className="main-head">
      <button type="button" className="icon-btn only-drawer" onClick={onMenu} aria-label="Open menu">
        <MenuIcon />
      </button>
      <h1 className="main-title">{title}</h1>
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
    </header>
  );
}
