import { describe, expect, it } from 'vitest';

import { activityQuery, detailLines, NO_FILTERS, objectHash, summary } from './activity';

describe('activityQuery', () => {
  it('asks for everything without filters', () => {
    expect(activityQuery(NO_FILTERS)).toBe('');
    expect(activityQuery(NO_FILTERS, { before_id: 7 })).toBe('before_id=7');
  });
  it('takes days of the reader, the last one included', () => {
    const query = new URLSearchParams(activityQuery({ ...NO_FILTERS, from: '2026-12-31', to: '2026-12-31', text: ' loans ' }));
    expect(query.get('since')).toBe(new Date(2026, 11, 31).toISOString());
    expect(query.get('until')).toBe(new Date(2027, 0, 1).toISOString());
    expect(query.get('text')).toBe('loans');
  });
});

describe('an entry in words', () => {
  const entry = (details, more = {}) => ({ details, address: null, ...more });
  it('lists the details without the SQL', () => {
    const sql = [{ purpose: 'Total', sql: 'SELECT 1' }];
    expect(detailLines(entry({ size_bytes: 30, data: ['bank', 'sales'], sql }, { address: '10.0.0.1' }))).toEqual([
      ['Size bytes', '30'], ['Data', 'bank, sales'], ['Address', '10.0.0.1'],
    ]);
  });
  it('sums it up', () => {
    expect(summary(entry({ sql: [{ purpose: 'Sales' }, { purpose: 'Costs' }] }))).toBe('Sales; Costs');
    expect(summary(entry({ sql: [{ sql: 'SELECT 1' }] }))).toBe('SQL');
    expect(summary(entry({ data: ['bank'], result: 1, question: 'Why?' }))).toBe('Why?');
    expect(summary(entry({ result: 1 }))).toBe('');
    expect(summary(entry({}))).toBe('');
  });
  it('links what can be opened', () => {
    expect(objectHash({ target_type: 'analysis', target_id: 'a1' })).toBe('#analysis=a1');
    expect(objectHash({ target_type: 'user', target_id: 'u1' })).toBeNull();
  });
});
