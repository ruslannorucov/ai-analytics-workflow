// Uploaded Excel/CSV files (POST /uploads) as datasets of the UI.

/** Largest file the server accepts (UPLOAD_MAX_BYTES); checked before sending. */
export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;
export const UPLOAD_ACCEPT = '.xlsx,.xlsm,.csv,.txt';

/** Briefs that fit any file (a file has no template with sample questions). */
export const FILE_SAMPLE_BRIEFS = [
  'Give me an overview of this file: the main totals, how they change over time and anything unusual.',
  'Which items, categories or groups contribute most to the totals, and how did that change in the latest period?',
];

const plural = (n, word) => `${n.toLocaleString('en-US')} ${word}${n === 1 ? '' : 's'}`;

/** "2 sheets · 6 rows · 3 masked columns" */
export function profileSummary(profile) {
  const tables = profile?.tables ?? [];
  const rows = tables.reduce((sum, t) => sum + (t.rows ?? 0), 0);
  const masked = profile?.masked?.length ?? 0;
  return [plural(tables.length, 'sheet'), plural(rows, 'row'), masked ? plural(masked, 'masked column') : null]
    .filter(Boolean)
    .join(' · ');
}

/** The period a table covers, from its date columns: "2026-01-05 to 2026-02-28", or null. */
export function tablePeriod(table) {
  const dates = (table.columns ?? []).filter((c) => c.type === 'date' && c.first && c.last);
  if (dates.length === 0) return null;
  return `${dates[0].first} to ${dates[0].last}`;
}

/** Masked columns grouped by kind, by their original headers: [{ kind, label, columns: ['Email'] }, ...]. */
export function maskedByKind(profile) {
  const headers = new Map();
  for (const t of profile?.tables ?? []) for (const c of t.columns ?? []) headers.set(`${t.name}.${c.name}`, c.header);
  const groups = new Map();
  for (const m of profile?.masked ?? []) {
    if (!groups.has(m.kind)) groups.set(m.kind, []);
    groups.get(m.kind).push(headers.get(`${m.table}.${m.column}`) || m.column);
  }
  return [...groups].map(([kind, columns]) => ({ kind, label: KIND_LABELS[kind] ?? kind, columns }));
}

const KIND_LABELS = {
  email: 'E-mail addresses',
  phone: 'Phone numbers',
  card: 'Card numbers',
  iban: 'IBANs',
  id_document: 'ID documents',
  address: 'Addresses',
  name: 'Names',
};

/** An upload in the shape of GET /datasets items, so the pickers treat both alike. */
export function uploadAsDataset(upload) {
  return {
    id: upload.id,
    name: upload.name,
    kind: 'file',
    filename: upload.filename,
    description: `${upload.filename} · ${profileSummary(upload.profile)}`,
    profile: upload.profile,
    created_at: upload.created_at,
    sample_questions: FILE_SAMPLE_BRIEFS,
  };
}

/** A message for a file that is refused before upload, or null when it may be sent. */
export function checkFile(file) {
  if (!file) return 'Choose a file.';
  const extension = file.name.includes('.') ? file.name.slice(file.name.lastIndexOf('.')).toLowerCase() : '';
  if (!UPLOAD_ACCEPT.split(',').includes(extension)) {
    return `${extension || 'This file type'} is not supported. Upload an Excel (.xlsx) or CSV file.`;
  }
  if (file.size === 0) return 'The file is empty.';
  if (file.size > MAX_UPLOAD_BYTES) return `The file is larger than ${MAX_UPLOAD_BYTES / (1024 * 1024)} MB.`;
  return null;
}
