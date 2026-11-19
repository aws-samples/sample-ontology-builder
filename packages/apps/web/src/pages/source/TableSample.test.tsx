import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { TableSample, tableSampleSql, useTableSample } from './TableSample';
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

function Sample() {
  return <TableSample sample={useTableSample('p', 's', table)} />;
}

test('a sample runs in place, only after the user submits the edited SQL', async () => {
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
      <Sample />
    </QueryClientProvider>,
  );
  // No window of its own: the SQL is folded to a line, opened to be written over.
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(
    screen.getByText('SELECT * FROM "db"."users" LIMIT 100', { selector: 'summary code' }),
  ).toBeInTheDocument();
  expect(sent).toHaveLength(0);
  await userEvent.click(screen.getByText('SQL 보기·고치기'));
  const editor = screen.getByRole('textbox', { name: '샘플 SQL' });
  await userEvent.clear(editor);
  await userEvent.type(editor, 'SELECT id FROM "db"."users" LIMIT 2');
  await userEvent.click(screen.getByRole('button', { name: '실행' }));
  const result = await screen.findByRole('table', { name: '샘플 조회 결과' });
  expect(within(result).getByText('a')).toBeVisible();
  expect(within(result).getByText('NULL')).toBeVisible();
  // In a frame reached by Tab (it scrolls both ways), with what the run read.
  expect(screen.getByRole('region', { name: '샘플 조회 결과 표' })).toHaveAttribute(
    'tabindex',
    '0',
  );
  const meta = screen.getByText('2행').closest('[role="status"]');
  expect(meta).toHaveTextContent('스캔 1 KB');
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
