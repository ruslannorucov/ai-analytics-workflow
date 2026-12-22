import { describe, expect, it } from 'vitest';

import { localTimes } from './format';

describe('localTimes', () => {
  const text = 'lite: the daily free quota is used up (429). It resets at 2026-12-23 08:00 UTC.';
  const at = (iso) => ({ now: new Date(iso), timeZone: 'Asia/Baku' });

  it('shows a UTC moment in the time zone of the reader', () => {
    expect(localTimes(text, at('2026-12-22T14:00:00Z'))).toMatch(/It resets at 12:00 tomorrow\.$/);
    expect(localTimes(text, at('2026-12-22T22:00:00Z'))).toMatch(/It resets at 12:00 today\.$/); // 02:00 in Baku
    expect(localTimes(text, at('2027-01-05T10:00:00Z'))).toMatch(/It resets at 12:00 on Dec 23\.$/);
  });

  it('leaves other text alone', () => {
    expect(localTimes('No data for 2018-08-01.')).toBe('No data for 2018-08-01.');
    expect(localTimes(null)).toBe('');
  });
});
