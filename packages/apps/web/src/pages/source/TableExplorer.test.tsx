import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import i18n, { locale } from '../../i18n';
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

test('column labels, descriptions, search results and value dialogs follow the screen language', async () => {
  const original = locale();
  const actorForm = {
    label: 'Actor ID',
    description: 'Identifies a performer',
    synonyms: [],
    basis: '',
    origin: 'generated' as const,
    needs_review: false,
  };
  const actor = {
    ...snapshot.tables[0].columns[0],
    name: 'actor_id',
    label: '배우 ID',
    description: '배우 식별자',
    i18n: { en: actorForm },
  };
  const physical = {
    ...catalog.tables[0],
    columns: [
      column('actor_id', 'varchar'),
      ...Array.from({ length: 8 }, (_, i) => column(`field_${i}`, 'varchar')),
    ],
    partition_keys: [],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/catalog')
        ? Response.json({ ...catalog, tables: [physical] })
        : Response.json({ analyses: [] }),
    ),
  );
  try {
    await i18n.changeLanguage('en');
    render(
      <QueryClientProvider client={new QueryClient()}>
        <TableExplorer
          projectId="p1"
          source={source}
          snapshot={{
            ...snapshot,
            tables: [{ ...snapshot.tables[0], columns: [actor] }],
          }}
        />
      </QueryClientProvider>,
    );
    const panel = await screen.findByRole('tabpanel', { name: /Columns/ });
    expect(within(panel).getByText('Actor ID')).toHaveAttribute('title', 'Identifies a performer');
    expect(within(panel).getByText('actor_id')).toBeInTheDocument();
    expect(within(panel).getByText('field_0')).toBeInTheDocument();
    expect(within(panel).queryByText('배우 ID')).not.toBeInTheDocument();
    await userEvent.type(
      screen.getByRole('searchbox', { name: 'Search tables or columns' }),
      'Actor ID',
    );
    expect(screen.getByText('column Actor ID')).toBeInTheDocument();
    await userEvent.type(within(panel).getByRole('searchbox'), 'performer');
    expect(within(panel).getByText('Actor ID')).toBeInTheDocument();
    expect(within(panel).queryByText('field_0')).not.toBeInTheDocument();
    await userEvent.click(
      within(panel).getByRole('button', { name: 'See the 2 values of Actor ID' }),
    );
    expect(screen.getByRole('dialog', { name: 'The values of Actor ID' })).toHaveTextContent('web');
    await userEvent.keyboard('{Escape}');
    await act(() => i18n.changeLanguage('ko'));
    expect(within(panel).getByText('배우 ID')).toHaveAttribute('title', '배우 식별자');
  } finally {
    await act(() => i18n.changeLanguage(original));
  }
});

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
  await userEvent.click(within(detail).getByRole('tab', { name: '샘플 데이터' }));
  expect(within(detail).getByRole('textbox', { name: '샘플 SQL' })).toHaveValue(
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
  // Its columns are a tab, grouped by what each is, each group saying how many.
  expect(within(orders).getByRole('tab', { name: /^컬럼\s*3$/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(
    within(orders)
      .getAllByRole('heading', { level: 5 })
      .map((h) => h.textContent),
  ).toEqual(['구분 1', '측정 1', '시간 1']);
  expect(within(orders).getByRole('list', { name: '구분 1' })).toHaveTextContent(
    'channel · varchar · 코드',
  );
  expect(within(orders).getByRole('list', { name: '시간 1' })).toHaveTextContent(
    'day · date · 파티션',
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

test("a table's tabs show its joins and metrics, its title leaves out the source, and a joined table opens in its place", async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      url.endsWith('/catalog') ? Response.json(catalog) : Response.json({ analyses: [] }),
    ),
  );
  const logs = {
    ...snapshot.tables[0],
    id: 'shop.raw_logs',
    name: 'raw_logs',
    label: 'Logs',
    role: 'dimension',
    rows: 10,
    latest_partition: {},
    temporal_partition_keys: [],
    columns: [known('line', 'attribute')],
  };
  const elsewhere = {
    ...logs,
    id: 'crm.people',
    source_id: 's2',
    label: 'People',
    source_name: 'CRM',
  };
  const linked = {
    ...snapshot,
    tables: [
      { ...snapshot.tables[0], source_name: 'Shop' },
      { ...logs, source_name: 'Shop' },
      elsewhere,
    ],
    metrics: [
      {
        id: 'shop.orders:revenue',
        name: 'revenue',
        table: 'shop.orders',
        label: 'Revenue',
        description: 'Money taken',
        aggregation: 'sum',
        target_column: 'amount',
        filters: [],
        time_column: 'day',
        synonyms: [],
        status: 'valid',
        problems: [],
      },
    ],
    joins: [
      {
        id: 'j1',
        child_table: 'shop.orders',
        parent_table: 'shop.raw_logs',
        pairs: [['channel', 'line']],
        parent_conditions: [],
        cardinality: 'N:1',
        inner_safe: true,
        coverage: 0.9,
      },
      {
        id: 'j2',
        child_table: 'crm.people',
        parent_table: 'shop.orders',
        pairs: [['line', 'channel']],
        parent_conditions: [],
        cardinality: 'N:1',
        inner_safe: false,
        coverage: 0.5,
      },
    ],
  } as unknown as KnowledgeSnapshot;
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  const picks: string[] = [];
  function Held() {
    const [picked, setPicked] = useState<string | null>('shop.orders');
    return (
      <TableExplorer
        projectId="p1"
        source={source}
        snapshot={linked}
        picked={picked}
        onPick={(id) => {
          picks.push(id);
          setPicked(id);
        }}
      />
    );
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Held />
    </QueryClientProvider>,
  );
  // The source is named by the window around it, not on each table again.
  const list = await screen.findByRole('list', { name: '테이블' });
  expect(within(list).getByRole('button', { name: /Orders/ })).not.toHaveTextContent('Shop');
  const orders = screen.getByRole('region', { name: 'Orders' });
  expect(within(orders).getByRole('heading', { level: 3 })).toHaveTextContent(/^Orders$/);
  expect(scroll).toHaveBeenCalled();

  const tabs = within(orders).getByRole('tablist', { name: '테이블 내용' });
  expect(
    within(tabs)
      .getAllByRole('tab')
      .map((tab) => tab.textContent),
  ).toEqual(['컬럼3', '샘플 데이터', '연결2', '지표1']);
  await userEvent.click(within(tabs).getByRole('tab', { name: /지표/ }));
  const panel = within(orders).getByRole('tabpanel', { name: /지표/ });
  expect(panel).toHaveTextContent('Revenue');
  expect(panel).toHaveTextContent('Money taken');

  await userEvent.click(within(tabs).getByRole('tab', { name: /연결/ }));
  const joins = within(orders).getByRole('tabpanel', { name: /연결/ });
  // One of another source is named with its source, and does not open here.
  expect(within(joins).getByText('People · CRM')).toBeInTheDocument();
  expect(within(joins).getByText('다른 소스의 테이블')).toBeInTheDocument();
  expect(within(joins).getAllByRole('button')).toHaveLength(1);
  await userEvent.click(within(joins).getByRole('button', { name: /Logs/ }));
  expect(picks).toEqual(['shop.raw_logs']);
  const logsView = await screen.findByRole('region', { name: 'Logs' });
  expect(within(list).getByRole('button', { name: /Logs/ })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  // The tab chosen stays as the table changes.
  expect(within(logsView).getByRole('tab', { name: /연결/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
});
