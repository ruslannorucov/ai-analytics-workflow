import { describe, expect, it } from 'vitest';

import { reasonFor, settingFor, undecidedText } from './personalData';

const found = (...columns) => [
  { id: 'bank', suspicious: columns.map((column) => ({ column, kind: 'phone', found_in: 'name' })) },
];

describe('reasonFor', () => {
  it('says what a column looks like and how that was found', () => {
    expect(reasonFor({ kind: 'phone', found_in: 'values' })).toBe('looks like a phone number (its values)');
    expect(reasonFor({ kind: 'name', found_in: 'name' })).toBe('looks like the name of a person (its name)');
    expect(reasonFor({ kind: 'new_kind', found_in: 'name' })).toBe('looks like personal data (its name)');
  });
});

describe('undecidedText', () => {
  it('names the columns of the chosen data source', () => {
    expect(undecidedText(found('c.phone'), 'bank')).toMatch(/^c\.phone may hold personal data/);
    expect(undecidedText(found('c.a', 'c.b', 'c.d', 'c.e', 'c.f'), 'bank')).toMatch(/^c\.a, c\.b, c\.d and 2 more may/);
  });
  it('is empty when there is nothing to decide', () => {
    expect(undecidedText(found('c.phone'), 'other')).toBe('');
    expect(undecidedText(found(), 'bank')).toBe('');
    expect(undecidedText(null, 'bank')).toBe('');
  });
});

describe('settingFor', () => {
  it('is a line of the template', () => {
    expect(settingFor(['c.phone', 'c.full_name'])).toBe('personal_columns = ["c.phone", "c.full_name"]');
  });
});
