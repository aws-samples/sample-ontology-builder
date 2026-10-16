import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { TableSampleDialog, tableSampleSql } from './TableSampleDialog';
import type { Table } from '../../lib/sources';
import type { TableKnowledge } from '../../lib/knowledge';

afterEach(() => vi.unstubAllGlobals());
const table: Table = {
  database: 'db',
  name: 'users',
  description: '',
  table_type: '',
  location: '',
  columns: [{ name: 'id', type: 'string', description: '' }],
  partition_keys: [],
};

test('a sample is executed only after the user submits the edited SQL', async () => {
  const sent: unknown[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      sent.push(JSON.parse(String(init?.body)));
      return Response.json({
        sql: 'SELECT id FROM "db"."users" LIMIT 2',
        columns: ['id'],
        rows: [['a'], [null]],
        types: ['varchar'],
        truncated: false,
        scanned_bytes: 1024,
        billing_known: true,
        elapsed_ms: 25,
      });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TableSampleDialog projectId="p" sourceId="s" table={table} />
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: '샘플 SQL 실행' }));
  expect(sent).toHaveLength(0);
  const editor = screen.getByRole('textbox', { name: '샘플 SQL' });
  await userEvent.clear(editor);
  await userEvent.type(editor, 'SELECT id FROM "db"."users" LIMIT 2');
  await userEvent.click(screen.getByRole('button', { name: '실행' }));
  const result = await screen.findByRole('table', { name: '샘플 조회 결과' });
  expect(within(result).getByText('a')).toBeVisible();
  expect(within(result).getByText('NULL')).toBeVisible();
  expect(sent).toEqual([
    { database: 'db', table: 'users', sql: 'SELECT id FROM "db"."users" LIMIT 2' },
  ]);
});

test('SQL generation quotes identifiers and partition values', () => {
  expect(
    tableSampleSql(
      {
        ...table,
        name: 'user"data',
        partition_keys: [{ name: 'day', type: 'string', description: '' }],
      },
      { latest_partition: { day: "it's today" } } as unknown as TableKnowledge,
    ),
  ).toBe('SELECT *\nFROM "db"."user""data"\nWHERE "day" = \'it\'\'s today\'\nLIMIT 100');
});
