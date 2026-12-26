// Personal data in the databases (owners): the answer of GET /datasets/personal-data in words.

const KINDS = {
  name: 'the name of a person',
  phone: 'a phone number',
  email: 'an e-mail address',
  card: 'a card number',
  iban: 'a bank account',
  id_document: 'an ID document or personal code',
  address: 'an address',
};

/** Why a column is on the list: "looks like a phone number (its values)". */
export function reasonFor({ kind, found_in: foundIn }) {
  return `looks like ${KINDS[kind] ?? 'personal data'} (its ${foundIn === 'values' ? 'values' : 'name'})`;
}

/** What to warn an owner about before an analysis of this data source; '' when all is decided. */
export function undecidedText(items, datasetId) {
  const columns = (items ?? []).find((item) => item.id === datasetId)?.suspicious ?? [];
  if (!columns.length) return '';
  const names = columns.slice(0, 3).map((found) => found.column).join(', ');
  const more = columns.length > 3 ? ` and ${columns.length - 3} more` : '';
  return `${names}${more} may hold personal data, and nobody has decided whether to hide it. The AI model can read it now.`;
}

/** The line of the template (docs/datasets.md) that hides these columns. */
export function settingFor(columns) {
  return `personal_columns = [${columns.map((column) => JSON.stringify(column)).join(', ')}]`;
}
