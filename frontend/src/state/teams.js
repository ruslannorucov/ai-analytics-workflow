// Teams (owners): what a team may use, in words, and the list while it is edited.

export const FIRST_TEAM = '00000000-0000-0000-0000-000000000001'; // backend/app/teams/scope.py

/** The team under a person's name; '' as long as nobody made teams. */
export function teamLabel(user) {
  return user.team_id === FIRST_TEAM && user.team_name === 'General' ? '' : user.team_name;
}

/** "All data sources", "Sales, Loans" or "No data source, only uploaded files". */
export function dataLabel(team, datasets) {
  if (team.datasets === null) return 'All data sources';
  if (!team.datasets.length) return 'No data source, only uploaded files';
  const names = new Map(datasets.map((dataset) => [dataset.id, dataset.name]));
  return team.datasets.map((id) => names.get(id) ?? `${id} (not offered now)`).join(', ');
}

export const peopleLabel = (count) => (count === 1 ? '1 person' : `${count} people`);

/** The list after a click on one data source. */
export const toggled = (ids, id) => (ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id]);
