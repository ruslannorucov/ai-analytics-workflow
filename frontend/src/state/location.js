// The URL remembers what is open, so a refresh or a shared link opens it again.
//   #analysis=<id>                      an analysis (M1)
//   #dashboard=<id>                     a dashboard ("new": the page that creates one)
//   #activity                           the activity log (owners)
//   #run=<id>                           an older link to one run: the app opens the run's analysis

/** What the hash asks to open: { analysis, run, dashboard } (ids or null) and activity (true or false). */
export function parseHash(hash) {
  const params = new URLSearchParams(hash.replace(/^#/, ''));
  return {
    analysis: params.get('analysis'),
    run: params.get('run'),
    dashboard: params.get('dashboard'),
    activity: params.has('activity'),
  };
}

/** The hash for an open analysis ('' when none is open). */
export function analysisHash(analysisId) {
  return analysisId ? `#analysis=${analysisId}` : '';
}

/** The hash for an open dashboard. */
export const dashboardHash = (id) => `#dashboard=${encodeURIComponent(id)}`;

export const ACTIVITY_HASH = '#activity';
