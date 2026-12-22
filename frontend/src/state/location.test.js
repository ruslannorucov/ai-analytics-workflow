import { describe, expect, it } from 'vitest';

import { analysisHash, dashboardHash, parseHash } from './location';

describe('location hash', () => {
  it('reads an analysis and an older run link', () => {
    expect(parseHash('#analysis=a1')).toEqual({ analysis: 'a1', run: null, dashboard: null });
    expect(parseHash('#run=r1')).toEqual({ analysis: null, run: 'r1', dashboard: null });
    expect(parseHash('')).toEqual({ analysis: null, run: null, dashboard: null });
  });

  it('writes the hash of an open analysis', () => {
    expect(analysisHash('a1')).toBe('#analysis=a1');
    expect(analysisHash(null)).toBe('');
  });

  it('reads and writes a dashboard with or without a day', () => {
    for (const open of [{ id: 'restaurant_overview', day: null }, { id: 'restaurant_overview', day: '2026-12-21' }]) {
      expect(parseHash(dashboardHash(open)).dashboard).toEqual(open);
    }
    expect(dashboardHash({ id: 'sales', day: '2026-12-21' })).toBe('#dashboard=sales&day=2026-12-21');
    expect(parseHash('#dashboard=sales&day=yesterday').dashboard).toEqual({ id: 'sales', day: null });
  });
});
