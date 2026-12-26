import { describe, expect, it } from 'vitest';

import { ACTIVITY_HASH, analysisHash, dashboardHash, parseHash } from './location';

describe('location hash', () => {
  it('reads an analysis and an older run link', () => {
    expect(parseHash('#analysis=a1')).toEqual({ analysis: 'a1', run: null, dashboard: null, activity: false });
    expect(parseHash('#run=r1')).toEqual({ analysis: null, run: 'r1', dashboard: null, activity: false });
    expect(parseHash('')).toEqual({ analysis: null, run: null, dashboard: null, activity: false });
    expect(parseHash(ACTIVITY_HASH).activity).toBe(true);
  });

  it('writes the hash of an open analysis', () => {
    expect(analysisHash('a1')).toBe('#analysis=a1');
    expect(analysisHash(null)).toBe('');
  });

  it('reads and writes a dashboard', () => {
    expect(dashboardHash('d1')).toBe('#dashboard=d1');
    expect(parseHash(dashboardHash('d1'))).toEqual({ analysis: null, run: null, dashboard: 'd1', activity: false });
    // A link to a day of the earlier daily dashboard still opens the dashboard page, which says that it is gone.
    expect(parseHash('#dashboard=restaurant_overview&day=2026-12-21').dashboard).toBe('restaurant_overview');
  });
});
