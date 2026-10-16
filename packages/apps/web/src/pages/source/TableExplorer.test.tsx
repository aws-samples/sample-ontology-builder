import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import type { Source } from '../../lib/sources';
import { TableExplorer } from './TableExplorer';

afterEach(() => vi.unstubAllGlobals());

const source = {
  id: 's1',
  kind: 'athena_glue',
  capture: { table_count: 2, captured_at: '', catalog_key: 'k1' },
} as unknown as Source;

const column = (name: string, type: string) => ({ name, type, description: '' });
const catalog = {
  captured_at: '',
  databases: ['shop'],
  tables: [
    {
      database: 'shop',
      name: 'orders',
      description: '',
      table_type: '',
      location: '',
      columns: [column('channel', 'varchar'), column('amount', 'decimal')],
      partition_keys: [column('day', 'date')],
    },
    {
      database: 'shop',
      name: 'raw_logs',
      description: '',
      table_type: '',
      location: '',
      columns: [column('line', 'varchar')],
      partition_keys: [],
    },
  ],
};

const known = (name: string, role: string) => ({
  name,
  label: name[0].toUpperCase() + name.slice(1),
  role,
  values: role === 'code' ? ['web', 'app'] : [],
  excludes_rows_when: name === 'channel' ? 'test' : null,
});
const snapshot = {
  tables: [
    {
      id: 'shop.orders',
      database: 'shop',
      name: 'orders',
      source_id: 's1',
      label: 'Orders',
      role: 'event',
      rows: 4800,
      latest_partition: { day: '2026-09-28' },
      temporal_partition_keys: ['day'],
      columns: [known('channel', 'code'), known('amount', 'measure'), known('day', 'time')],
    },
  ],
  metrics: [{ id: 'shop.orders:revenue', table: 'shop.orders', label: 'Revenue', status: 'valid' }],
} as unknown as KnowledgeSnapshot;

test('scoped table IDs still attach labels and analysis to their physical catalog table', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/catalog') ? Response.json(catalog) : Response.json({ analyses: [] }),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TableExplorer
        projectId="p1"
        source={source}
        snapshot={{ ...snapshot, tables: [{ ...snapshot.tables[0], id: 'table_scoped_id' }] }}
      />
    </QueryClientProvider>,
  );
  const detail = await screen.findByRole('region', { name: 'Orders' });
  expect(within(detail).getByText('4,800')).toBeInTheDocument();
  expect(within(detail).queryByText(/분석이 아직 이 테이블/)).not.toBeInTheDocument();
  await userEvent.click(within(detail).getByRole('button', { name: '샘플 SQL 실행' }));
  expect(screen.getByRole('textbox', { name: '샘플 SQL' })).toHaveValue(
    'SELECT *\nFROM "shop"."orders"\nWHERE "day" = CAST(\'2026-09-28\' AS DATE)\nLIMIT 100',
  );
});

test('a table is explored by what its columns are, and a question is put together from it and asked', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/catalog') ? Response.json(catalog) : Response.json({ analyses: [] }),
    ),
  );
  const asked = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TableExplorer projectId="p1" source={source} snapshot={snapshot} onAsk={asked} />
    </QueryClientProvider>,
  );
  const list = await screen.findByRole('list', { name: '테이블' });
  // The first is shown; one the analysis has not read says so.
  expect(within(list).getByRole('button', { name: /Orders/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  const orders = screen.getByRole('region', { name: 'Orders' });
  expect(within(orders).getByText('4,800')).toBeInTheDocument();
  expect(within(orders).getByText('test인 행은 집계에서 뺌')).toBeInTheDocument();
  // Each column by what it is: the code column, its type, and values seen.
  expect(orders.querySelector('.explorer-columns [data-role="code"]')).toHaveTextContent(
    'channel · varchar · 코드',
  );

  // Its values in a window of their own, not on the line: there may be very many.
  await userEvent.click(within(orders).getByRole('button', { name: 'Channel의 값 2개 보기' }));
  const values = screen.getByRole('dialog', { name: 'Channel의 값' });
  expect(
    within(values)
      .getAllByRole('listitem')
      .map((li) => li.textContent),
  ).toEqual(['web', 'app']);
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('textbox', { name: '물어볼 질문' })).not.toBeInTheDocument();
  await userEvent.click(within(orders).getByRole('button', { name: '이 테이블로 물어보기' }));
  const ask = screen.getByRole('dialog', { name: '이 테이블로 물어보기' });
  await userEvent.click(within(ask).getByRole('button', { name: 'Channel' }));
  await userEvent.click(within(ask).getByRole('button', { name: '지난달' }));
  const question = within(ask).getByLabelText('물어볼 질문');
  expect(question).toHaveValue('지난달 Channel별 Revenue');
  await userEvent.click(within(ask).getByRole('button', { name: '대화에서 묻기' }));
  expect(asked).toHaveBeenCalledWith('지난달 Channel별 Revenue');
  expect(screen.queryByRole('dialog', { name: '이 테이블로 물어보기' })).not.toBeInTheDocument();

  // A table is found by a column too, and says which.
  await userEvent.type(screen.getByLabelText('테이블이나 컬럼 검색'), 'amount');
  const found = within(screen.getByRole('list', { name: '테이블' })).getAllByRole('button');
  expect(found).toHaveLength(1);
  expect(found[0]).toHaveTextContent('컬럼 Amount');
  await userEvent.clear(screen.getByLabelText('테이블이나 컬럼 검색'));

  await userEvent.click(within(list).getByRole('button', { name: /raw_logs/ }));
  expect(await screen.findByText(/분석이 아직 이 테이블을 읽지 않았습니다/)).toBeInTheDocument();
});
