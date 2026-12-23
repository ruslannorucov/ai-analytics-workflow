import { ChartIcon } from './icons';
import { Notice } from './Notice';

/** What a viewer sees before opening something: they cannot start an analysis. */
export default function ViewerHome({ dashboards, onOpenDashboard, onMenu, loadError }) {
  return (
    <div className="main-scroll">
      <div className="main-col new-analysis">
        <div className="welcome-icon" aria-hidden="true"><ChartIcon size={26} /></div>
        <h2>{dashboards.length > 0 ? 'Open a dashboard' : 'Open an analysis'}</h2>
        <p className="muted">You can look at every dashboard and analysis, filter dashboards, and export reports.</p>
        {loadError && <Notice tone="bad">{loadError}</Notice>}
        {dashboards.length > 0 && (
          <ul className="pick-list">
            {dashboards.map((item) => (
              <li key={item.id}>
                <button type="button" className="pick" onClick={() => onOpenDashboard(item.id)}>{item.title}</button>
              </li>
            ))}
          </ul>
        )}
        <div className="only-drawer">
          <button type="button" className="btn" onClick={onMenu}>Show the analyses</button>
        </div>
      </div>
    </div>
  );
}
