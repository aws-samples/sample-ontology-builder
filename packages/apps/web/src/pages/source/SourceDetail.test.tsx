import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import type { AnalysisRun } from '../../lib/analyses';
import type { Source } from '../../lib/sources';
import { SourceDetail } from './SourceDetail';

afterEach(() => {
  vi.unstubAllGlobals();
  delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
});

const source = {
  id: 's1',
  project_id: 'p1',
  name: 'Shop',
  kind: 'athena_glue',
  status: 'ready',
  created_at: '',
  updated_at: '',
  capture: { table_count: 3, captured_at: '2026-11-01T00:00:00Z', catalog_key: 'k1' },
  last_error: '',
  config: { databases: ['shop'] },
} as unknown as Source;

const table = (name: string) => ({
  database: 'shop',
  name,
  description: '',
  table_type: '',
  location: '',
  columns: [{ name: 'id', type: 'string', description: '' }],
  partition_keys: [],
});
const catalog = {
  captured_at: '',
  databases: ['shop'],
  tables: [table('orders'), table('stores'), table('users')],
};

const run = {
  id: 'r1',
  source_id: 's1',
  status: 'succeeded',
  stage: 'done',
  budget_bytes: 1e9,
  scanned_bytes: 1,
  table_count: 3,
  profiled_done: 3,
  interpreted_done: 3,
  tables: [],
  profiled_tables: ['shop.orders', 'shop.stores', 'shop.users'],
  interpreted_tables: ['shop.orders', 'shop.stores', 'shop.users'],
  relationships: {},
  interpreted: 3,
  metrics: 0,
  knowledge_version: null,
  started_at: '2026-11-01T00:00:00Z',
  finished_at: '2026-11-01T00:10:00Z',
  error: '',
} as unknown as AnalysisRun;

test("a table in the analysis's list opens in the tables tab, chosen there and brought into view", async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const path = String(url);
      if (path.endsWith('/sources/s1')) return Response.json(source);
      if (path.endsWith('/catalog')) return Response.json(catalog);
      if (path.includes('/analyses')) return Response.json({ analyses: [run] });
      return Response.json({ detail: 'not in this test' }, { status: 404 });
    }),
  );
  const scrolled: Element[] = [];
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this);
  };
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SourceDetail projectId="p1" sourceId="s1" canEdit={false} />
    </QueryClientProvider>,
  );
  // No knowledge yet: the source opens on its analysis, its tables listed there.
  expect(await screen.findByRole('tab', { name: '분석' })).toHaveAttribute('aria-selected', 'true');
  await userEvent.click(await screen.findByRole('button', { name: /stores/ }));

  expect(screen.getByRole('tab', { name: '테이블' })).toHaveAttribute('aria-selected', 'true');
  const list = await screen.findByRole('list', { name: '테이블' });
  const stores = within(list).getByRole('button', { name: /stores/ });
  expect(stores).toHaveAttribute('aria-pressed', 'true');
  expect(scrolled).toContain(stores);
  expect(screen.getByRole('region', { name: 'stores' })).toBeInTheDocument();

  // Chosen there, it is the one shown on coming back.
  await userEvent.click(within(list).getByRole('button', { name: /users/ }));
  await userEvent.click(screen.getByRole('tab', { name: '분석' }));
  await userEvent.click(screen.getByRole('tab', { name: '테이블' }));
  expect(
    within(await screen.findByRole('list', { name: '테이블' })).getByRole('button', {
      name: /users/,
    }),
  ).toHaveAttribute('aria-pressed', 'true');
});

test("an editor re-imports a CSV source's tables from its files", async () => {
  const csv = {
    ...source,
    kind: 'csv_upload',
    config: {
      glue_database: 'shop',
      tables: [
        {
          table_name: 'orders',
          upload_id: 'u1',
          file_name: 'orders.csv',
          spec: { table_name: 'orders', columns: [] },
          encoding: 'utf-8',
          delimiter: ',',
          status: 'ready',
          lossy_rows: {},
          error: '',
          imported_at: null,
        },
      ],
    },
  } as unknown as Source;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const path = String(url);
      if (path.endsWith('/sources/s1')) return Response.json(csv);
      if (path.includes('/analyses')) return Response.json({ analyses: [run] });
      return Response.json({ detail: 'not in this test' }, { status: 404 });
    }),
  );
  const shown = (canEdit: boolean) =>
    render(
      <QueryClientProvider
        client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
      >
        <SourceDetail projectId="p1" sourceId="s1" canEdit={canEdit} />
      </QueryClientProvider>,
    );
  const viewer = shown(false);
  await userEvent.click(await screen.findByRole('button', { name: '파일 관리' }));
  expect(screen.queryByRole('button', { name: '다시 가져오기' })).toBeNull();
  viewer.unmount();

  shown(true);
  await userEvent.click(await screen.findByRole('button', { name: '파일 관리' }));
  await userEvent.click(screen.getByRole('button', { name: '다시 가져오기' }));
  expect(screen.getByRole('dialog', { name: '테이블 다시 가져오기' })).toBeInTheDocument();
});

test('a previously saved federated connector still opens and recaptures by source ID', async () => {
  const stored = {
    ...source,
    config: { ...source.config, connection: 'connector', catalog: 'saved_federation' },
  };
  const requests: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = String(url);
      if (path.endsWith('/sources/s1/capture')) {
        requests.push(init?.method ?? 'GET');
        return Response.json(stored);
      }
      if (path.endsWith('/sources/s1')) return Response.json(stored);
      if (path.endsWith('/catalog')) return Response.json(catalog);
      if (path.includes('/analyses')) return Response.json({ analyses: [run] });
      return Response.json({ detail: 'unused' }, { status: 404 });
    }),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <SourceDetail projectId="p1" sourceId="s1" canEdit />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/Athena 커넥터/)).toBeInTheDocument();
  await userEvent.click(await screen.findByRole('button', { name: '테이블 다시 가져오기' }));
  expect(requests).toEqual(['POST']);
});
