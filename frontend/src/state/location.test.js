import { describe, expect, it } from 'vitest';

import { analysisHash, parseHash } from './location';

describe('location hash', () => {
  it('reads an analysis and an older run link', () => {
    expect(parseHash('#analysis=a1')).toEqual({ analysis: 'a1', run: null });
    expect(parseHash('#run=r1')).toEqual({ analysis: null, run: 'r1' });
    expect(parseHash('')).toEqual({ analysis: null, run: null });
  });

  it('writes the hash of an open analysis', () => {
    expect(analysisHash('a1')).toBe('#analysis=a1');
    expect(analysisHash(null)).toBe('');
  });
});
