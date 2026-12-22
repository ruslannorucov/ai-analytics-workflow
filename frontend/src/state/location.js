// The URL remembers what is open, so a refresh or a shared link opens it again.
//   #analysis=<id>                      an analysis (M1)
//   #dashboard=<id>[&day=2026-12-21]    a dashboard: that day, or the latest one
//   #run=<id>                           an older link to one run: the app opens the run's analysis

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/** What the hash asks to open: { analysis, run, dashboard } (ids or null; dashboard: { id, day } or null). */
export function parseHash(hash) {
  const params = new URLSearchParams(hash.replace(/^#/, ''));
  const dashboard = params.get('dashboard');
  const day = params.get('day');
  return {
    analysis: params.get('analysis'),
    run: params.get('run'),
    dashboard: dashboard ? { id: dashboard, day: DAY.test(day ?? '') ? day : null } : null,
  };
}

/** The hash for an open analysis ('' when none is open). */
export function analysisHash(analysisId) {
  return analysisId ? `#analysis=${analysisId}` : '';
}

/** The hash for an open dashboard; day null: always the latest day. */
export function dashboardHash({ id, day }) {
  return `#dashboard=${encodeURIComponent(id)}${day ? `&day=${day}` : ''}`;
}
