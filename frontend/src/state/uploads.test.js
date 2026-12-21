import { describe, expect, it } from 'vitest';

import {
  checkFile,
  FILE_SAMPLE_BRIEFS,
  maskedByKind,
  MAX_UPLOAD_BYTES,
  profileSummary,
  tablePeriod,
  uploadAsDataset,
} from './uploads';
import { isFileDataset, orderedNodes, workflowFor } from './workflow';

// The shape of POST /uploads (backend/app/uploads/store.py).
const PROFILE = {
  tables: [
    {
      name: 'sales',
      sheet: 'Sales',
      rows: 1234,
      columns: [
        { name: 'tarix', header: 'Tarix', type: 'date', nulls: 0, masked: null, first: '2026-01-05', last: '2026-02-28' },
        { name: 'musteri_adi', header: 'Müştəri adı', type: 'text', nulls: 0, masked: 'name' },
        { name: 'email', header: 'Email', type: 'text', nulls: 1, masked: 'email' },
        { name: 'note', header: 'Note', type: 'text', nulls: 0, masked: 'phone' },
      ],
    },
    { name: 'branches', sheet: 'Branches', rows: 1, columns: [{ name: 'city', header: 'City', type: 'text' }] },
  ],
  masked: [
    { table: 'sales', column: 'musteri_adi', kind: 'name', how: 'column', values: 4 },
    { table: 'sales', column: 'email', kind: 'email', how: 'column', values: 3 },
    { table: 'sales', column: 'note', kind: 'phone', how: 'values', values: 1 },
  ],
  date_column: { table: 'sales', column: 'tarix' },
};
const UPLOAD = { id: 'file_0123456789ab', name: 'Sales 2026', filename: 'Sales 2026.xlsx', profile: PROFILE };

describe('uploaded files', () => {
  it('summarises a profile', () => {
    expect(profileSummary(PROFILE)).toBe('2 sheets · 1,235 rows · 3 masked columns');
    expect(profileSummary({ tables: [{ rows: 1 }], masked: [] })).toBe('1 sheet · 1 row');
  });

  it('reads the period and the masked columns by their original headers', () => {
    expect(tablePeriod(PROFILE.tables[0])).toBe('2026-01-05 to 2026-02-28');
    expect(tablePeriod(PROFILE.tables[1])).toBeNull();
    expect(maskedByKind(PROFILE)).toEqual([
      { kind: 'name', label: 'Names', columns: ['Müştəri adı'] },
      { kind: 'email', label: 'E-mail addresses', columns: ['Email'] },
      { kind: 'phone', label: 'Phone numbers', columns: ['Note'] },
    ]);
  });

  it('becomes a dataset with briefs that fit any file', () => {
    const dataset = uploadAsDataset(UPLOAD);
    expect(dataset).toMatchObject({ id: UPLOAD.id, name: 'Sales 2026', kind: 'file' });
    expect(dataset.description).toBe('Sales 2026.xlsx · 2 sheets · 1,235 rows · 3 masked columns');
    expect(dataset.sample_questions).toBe(FILE_SAMPLE_BRIEFS);
  });

  it('refuses files the server would refuse, before sending them', () => {
    expect(checkFile({ name: 'a.xlsx', size: 10 })).toBeNull();
    expect(checkFile({ name: 'A.CSV', size: 10 })).toBeNull();
    expect(checkFile({ name: 'a.pdf', size: 10 })).toMatch('.pdf is not supported');
    expect(checkFile({ name: 'noext', size: 10 })).toMatch('This file type is not supported');
    expect(checkFile({ name: 'a.csv', size: 0 })).toBe('The file is empty.');
    expect(checkFile({ name: 'a.csv', size: MAX_UPLOAD_BYTES + 1 })).toBe('The file is larger than 10 MB.');
  });
});

// GET /workflow (version 4): the Excel Agent is a start node for uploaded files only.
const WORKFLOW = {
  entry_node: 'excel',
  start_nodes: ['excel', 'orchestrator'],
  nodes: [
    { id: 'excel', label: 'Excel Agent', only_for: 'file' },
    { id: 'orchestrator', label: 'Orchestrator Agent', only_for: null },
    { id: 'sql_analysis', label: 'SQL', only_for: null },
  ],
  edges: [
    { id: 'excel-orchestrator', source: 'excel', target: 'orchestrator' },
    { id: 'orchestrator-sql_analysis', source: 'orchestrator', target: 'sql_analysis' },
  ],
};

describe('workflow of one run', () => {
  it('knows uploaded files by their id', () => {
    expect(isFileDataset('file_0123456789ab')).toBe(true);
    expect(isFileDataset('restaurant')).toBe(false);
    expect(isFileDataset(undefined)).toBe(false);
  });

  it('starts at the Excel Agent for a file', () => {
    const workflow = workflowFor(WORKFLOW, 'file_0123456789ab');
    expect(workflow).toBe(WORKFLOW);
    expect(orderedNodes(workflow).map((n) => n.id)).toEqual(['excel', 'orchestrator', 'sql_analysis']);
  });

  it('leaves the Excel Agent out of a database run, and of old runs', () => {
    for (const dataset of ['restaurant', undefined]) {
      const workflow = workflowFor(WORKFLOW, dataset);
      expect(workflow.entry_node).toBe('orchestrator');
      expect(orderedNodes(workflow).map((n) => n.id)).toEqual(['orchestrator', 'sql_analysis']);
      expect(workflow.edges.map((e) => e.id)).toEqual(['orchestrator-sql_analysis']);
    }
  });

  it('keeps a workflow without only_for as it is', () => {
    const old = { ...WORKFLOW, nodes: WORKFLOW.nodes.slice(1), entry_node: 'orchestrator' };
    expect(workflowFor(old, 'restaurant')).toBe(old);
    expect(workflowFor(null, 'restaurant')).toBeNull();
  });
});
