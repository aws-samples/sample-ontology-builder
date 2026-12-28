import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { keys } from '../../lib/query-keys';
import { waitUntil } from '../../test-wait';
import { DocumentLanguageStatus } from './DocumentLanguageStatus';

afterEach(() => vi.unstubAllGlobals());

const said = (counts: Record<string, { done: number; missing: number }>, languages: string[]) => ({
  languages,
  base_language: 'ko',
  counts,
  last: null,
});

function shown(answer: unknown, canEdit: boolean, sent: { url: string; init?: RequestInit }[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      sent.push({ url, init });
      // The API answers a started round with 202 and `null`, as FastAPI says None.
      const body = init?.method === 'POST' ? null : answer;
      return new Response(JSON.stringify(body), { status: init?.method === 'POST' ? 202 : 200 });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const drawn = render(
    <QueryClientProvider client={client}>
      <DocumentLanguageStatus projectId="p1" canEdit={canEdit} />
    </QueryClientProvider>,
  );
  /** The answer is in, and drawn. */
  const settled = async () => {
    await waitUntil(() =>
      expect(client.getQueryState(keys.documentTranslations('p1'))?.status).toBe('success'),
    );
    await act(async () => {});
  };
  return { ...drawn, settled };
}

test('the documents say each language they miss and an editor fills them again', async () => {
  const sent: { url: string; init?: RequestInit }[] = [];
  shown(
    said({ en: { done: 70, missing: 9 }, ja: { done: 79, missing: 0 } }, ['ko', 'en', 'ja']),
    true,
    sent,
  );
  expect(await screen.findByText('영어 번역이 없는 문서 9개')).toBeInTheDocument();
  expect(screen.getByText('일본어 번역 완료')).toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '빠진 번역 만들기' }));
  await waitUntil(() =>
    expect(
      sent.some((s) => s.init?.method === 'POST' && s.url.endsWith('/documents/translations')),
    ).toBe(true),
  );
  expect(await screen.findByText('번역을 시작했습니다')).toBeInTheDocument();
});

test('a viewer sees the counts without the retry, and one language says nothing', async () => {
  const sent: { url: string; init?: RequestInit }[] = [];
  const { unmount } = shown(said({ en: { done: 1, missing: 2 } }, ['ko', 'en']), false, sent);
  expect(await screen.findByText('영어 번역이 없는 문서 2개')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '빠진 번역 만들기' })).toBeNull();
  unmount();
  const { container } = shown(said({}, ['ko']), true, sent);
  await waitUntil(() => expect(sent.length).toBeGreaterThan(1));
  expect(container.querySelector('.translation-status')).toBeNull();
});

test('with no document read there is nothing to call translated', async () => {
  const sent: { url: string; init?: RequestInit }[] = [];
  const none = { done: 0, missing: 0 };
  const { container, settled } = shown(
    said({ en: none, ja: none }, ['ko', 'en', 'ja']),
    true,
    sent,
  );
  await settled();
  expect(container.querySelector('.translation-status')).toBeNull();
});
