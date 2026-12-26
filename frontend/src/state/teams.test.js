import { describe, expect, it } from 'vitest';

import { dataLabel, FIRST_TEAM, peopleLabel, teamLabel, toggled } from './teams';

const DATASETS = [{ id: 'sales', name: 'Sales' }, { id: 'loans', name: 'Loans' }];

describe('teams', () => {
  it('stay unnoticed until somebody makes one', () => {
    expect(teamLabel({ team_id: FIRST_TEAM, team_name: 'General' })).toBe('');
    expect(teamLabel({ team_id: FIRST_TEAM, team_name: 'Head office' })).toBe('Head office');
    expect(teamLabel({ team_id: 'x', team_name: 'General' })).toBe('General');
  });
  it('say what they may use', () => {
    expect(dataLabel({ datasets: null }, DATASETS)).toBe('All data sources');
    expect(dataLabel({ datasets: [] }, DATASETS)).toBe('No data source, only uploaded files');
    expect(dataLabel({ datasets: ['loans', 'gone'] }, DATASETS)).toBe('Loans, gone (not offered now)');
    expect([peopleLabel(0), peopleLabel(1)]).toEqual(['0 people', '1 person']);
  });
  it('switch one data source on and off', () => {
    expect(toggled(['a'], 'b')).toEqual(['a', 'b']);
    expect(toggled(['a', 'b'], 'a')).toEqual(['b']);
  });
});
