// The URL remembers what is open, so a refresh or a shared link opens it again.
//   #analysis=<id>  an analysis (M1)
//   #run=<id>       an older link to one run: the app opens the run's analysis

/** What the hash asks to open: { analysis, run } (each an id or null). */
export function parseHash(hash) {
  const params = new URLSearchParams(hash.replace(/^#/, ''));
  return { analysis: params.get('analysis'), run: params.get('run') };
}

/** The hash for an open analysis ('' when none is open). */
export function analysisHash(analysisId) {
  return analysisId ? `#analysis=${analysisId}` : '';
}
