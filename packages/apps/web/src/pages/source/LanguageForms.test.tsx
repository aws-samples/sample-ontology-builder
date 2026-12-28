import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import {
  formWords,
  shown,
  tableTitle,
  type KnowledgeSnapshot,
  type TableKnowledge,
} from '../../lib/knowledge';
import { waitUntil } from '../../test-wait';
import { DraftBar } from './DraftBar';
import { DraftProvider } from './DraftContext';
import { TableEdit } from './KnowledgeEditor';
import { TranslationStatus } from './LanguageForms';

const generated = (label: string) => ({
  label,
  description: '',
  synonyms: [],
  origin: 'generated' as const,
  basis: 'b',
  needs_review: false,
});

const table = {
  id: 'dw.sales',
  name: 'sales',
  label: '매출 내역',
  description: '결제 한 건마다 한 행',
  columns: [],
  i18n: {
    en: { ...generated('Sales'), synonyms: ['revenue'] },
    ja: { ...generated('売上明細'), origin: 'edited', needs_review: true },
  },
} as unknown as TableKnowledge;
const snapshot = { version: 7, tables: [table], metrics: [] } as unknown as KnowledgeSnapshot;

const translations = {
  languages: ['ko', 'en', 'ja'],
  base_language: 'ko',
  counts: {
    en: { done: 10, missing: 2, review: 0 },
    ja: { done: 11, missing: 0, review: 1 },
  },
  last: null,
};

afterEach(() => vi.unstubAllGlobals());

function serve(sent: { url: string; init?: RequestInit }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      sent.push({ url, init });
      if (url.endsWith('/knowledge/translations') && init?.method === 'POST') {
        return Response.json(null, { status: 202 });
      }
      if (url.endsWith('/knowledge/translations')) return Response.json(translations);
      return Response.json({ id: 'change-1', status: 'pending' }, { status: 201 });
    }),
  );
}

test('an item reads in the reader language first, then its own words, then its name', () => {
  expect(shown(table, 'en')).toEqual({
    label: 'Sales',
    description: '결제 한 건마다 한 행',
    synonyms: ['revenue'],
  });
  expect(shown(table, 'ko').label).toBe('매출 내역');
  expect(tableTitle({ ...table, label: '', i18n: {} } as TableKnowledge)).toBe('sales');
  // A search meets an item by its words in every language.
  expect(formWords(table)).toEqual(expect.arrayContaining(['Sales', 'revenue', '売上明細']));
});

test("a table's words in another language are edited beside its own, as a form change", async () => {
  const sent: { url: string; init?: RequestInit }[] = [];
  serve(sent);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply={false}>
        <TableEdit table={table} />
        <DraftBar projectId="p1" snapshot={snapshot} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await userEvent.click(screen.getByRole('button', { name: /편집/ }));
  const forms = await screen.findByRole('region', { name: '다른 언어' });
  const english = within(forms).getByText('영어').closest('.language-form') as HTMLElement;
  const japanese = within(forms).getByText('일본어').closest('.language-form') as HTMLElement;
  expect(within(english).getByText('자동 번역')).toBeInTheDocument();
  expect(within(japanese).getByText('기본 말이 바뀜: 다시 확인')).toBeInTheDocument();
  const label = within(english).getByLabelText('이름');
  expect(label).toHaveValue('Sales');
  await userEvent.clear(label);
  await userEvent.type(label, 'Sales ledger');
  // The person's Japanese form, read again and kept as it is.
  await userEvent.click(within(japanese).getByRole('button', { name: '이대로 맞음' }));
  await userEvent.click(screen.getByRole('button', { name: '변경에 담기' }));
  // Its own words unchanged: only the two forms go in the draft.
  expect(screen.getByText('변경 2개')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '검토하고 제안' }));
  expect(screen.getByText('매출 내역: 영어 표현 수정')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '제안 보내기' }));
  await waitUntil(() => expect(sent.some((s) => s.init?.method === 'POST')).toBe(true));
  const body = JSON.parse(String(sent.find((s) => s.init?.method === 'POST')!.init!.body));
  expect(body.changes).toEqual([
    {
      kind: 'form.set',
      target: 'table',
      id: 'dw.sales',
      lang: 'en',
      label: 'Sales ledger',
      description: '',
    },
    {
      kind: 'form.set',
      target: 'table',
      id: 'dw.sales',
      lang: 'ja',
      label: '売上明細',
      description: '',
    },
  ]);
});

test('the status says what each language misses and an editor writes it again', async () => {
  const sent: { url: string; init?: RequestInit }[] = [];
  serve(sent);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TranslationStatus projectId="p1" canEdit />
    </QueryClientProvider>,
  );
  expect(await screen.findByText('영어 번역 2개 빠짐')).toBeInTheDocument();
  expect(screen.getByText('일본어 번역 1개 다시 확인')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '빠진 번역 만들기' }));
  await waitUntil(() =>
    expect(
      sent.some((s) => s.init?.method === 'POST' && s.url.endsWith('/knowledge/translations')),
    ).toBe(true),
  );
  expect(await screen.findByText('번역을 시작했습니다')).toBeInTheDocument();
});

test('a completed translation with gaps unlocks retry and reports the remaining count', async () => {
  let posts = 0;
  const last = {
    at: '2026-10-16T09:00:00Z',
    version: 6,
    written: 0,
    failed: 2,
    missing: { en: 2 },
    error: 'label is required',
    more: false,
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts += 1;
        return Response.json(null, { status: 202 });
      }
      return Response.json({
        ...translations,
        last: posts ? { ...last, at: `2026-10-16T09:0${posts}:00Z` } : last,
      });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TranslationStatus projectId="p1" canEdit />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '빠진 번역 만들기' }));
  expect(
    await screen.findByText('번역이 끝났지만 2개가 남았습니다. 다시 시도할 수 있습니다.'),
  ).toBeVisible();
  const retry = screen.getByRole('button', { name: '빠진 번역 만들기' });
  expect(retry).toBeEnabled();
  await userEvent.click(retry);
  await waitUntil(() => expect(posts).toBe(2));
});

test('a translation request failure is shown and can be retried', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (_url: string, init?: RequestInit) =>
      init?.method === 'POST'
        ? Response.json({ detail: '작업을 시작하지 못했습니다.' }, { status: 503 })
        : Response.json(translations),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TranslationStatus projectId="p1" canEdit />
    </QueryClientProvider>,
  );
  await userEvent.click(await screen.findByRole('button', { name: '빠진 번역 만들기' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('작업을 시작하지 못했습니다.');
  expect(screen.getByRole('button', { name: '빠진 번역 만들기' })).toBeEnabled();
});
