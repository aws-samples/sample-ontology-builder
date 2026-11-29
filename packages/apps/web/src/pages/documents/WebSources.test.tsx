import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import { webApi, type WebPreview, type WebSource } from '../../lib/web-sources';
import { AddDocumentDialog, LibraryDocumentDialog } from './DocumentLibraryDialogs';

const source = {
  id: 'w',
  start_url: 'https://docs.example.com/',
  version: 2,
  phase: 'previewed',
  error: '',
  listed: 3,
  in_scope: 3,
  robots_blocked: 1,
  sections: [],
  caps: { pages: 5000, tokens: 5_000_000, usd: 30 },
  round: 0,
  fetched: 0,
  known: 0,
  failed_pages: 0,
  measured_usd: 0,
  measured_tokens: 0,
  refresh: false,
  unchanged: 0,
  new_pages: 0,
  summary_key: '',
  collection_id: '',
  import_id: '',
} as WebSource;
const preview: WebPreview = {
  mode: 'sitemap',
  sitemaps: ['https://docs.example.com/sitemap.xml'],
  sitemap_errors: [],
  left_out: {},
  sections: {
    name: '/',
    pages: 3,
    lastmod: ['2026-01-01', '2026-03-01'],
    children: [
      {
        name: 'admin',
        pages: 2,
        lastmod: ['2026-01-01', '2026-03-01'],
        children: [{ name: 'guides', pages: 2, lastmod: null, children: [] }],
      },
      { name: 'dev', pages: 1, lastmod: null, children: [] },
    ],
  },
  estimate: {
    pages: 3,
    tokens: 3600,
    fetch_minutes: 0.1,
    upper_bound_all_sonnet_full: { dollars: 0.3, hours: 0.01 },
  },
};

afterEach(() => vi.restoreAllMocks());

test('stored website failures follow the selected UI language', async () => {
  const failed = {
    ...source,
    phase: 'failed',
    error: '[job.start_failed] 작업을 시작하지 못했습니다.',
  } as WebSource;
  vi.spyOn(webApi, 'read').mockResolvedValue({ source: failed, preview: null, report: null });
  try {
    await i18n.changeLanguage('en');
    show([failed]);
    expect(
      await screen.findByText(
        i18n.t('documents:web.failed', { error: i18n.t('common:job.startFailed') }),
      ),
    ).toBeVisible();
    await act(() => i18n.changeLanguage('ja'));
    expect(
      screen.getByText(i18n.t('documents:web.failed', { error: i18n.t('common:job.startFailed') })),
    ).toBeVisible();
    expect(screen.queryByText(failed.error)).not.toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

function show(sources: WebSource[] = []) {
  vi.spyOn(webApi, 'list').mockResolvedValue({ sources });
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {sources[0] ? (
        <LibraryDocumentDialog
          projectId="p"
          entry={{ kind: 'web', id: sources[0].id, name: sources[0].start_url, web: sources[0] }}
          canEdit
          onClose={() => {}}
        />
      ) : (
        <AddDocumentDialog projectId="p" onClose={() => {}} />
      )}
    </QueryClientProvider>,
  );
}

test('a site is found, its sections chosen with caps, and started only once confirmed', async () => {
  const create = vi.spyOn(webApi, 'create').mockResolvedValue({ source });
  vi.spyOn(webApi, 'read').mockResolvedValue({ source, preview, report: null });
  const start = vi
    .spyOn(webApi, 'start')
    .mockResolvedValue({ source: { ...source, phase: 'crawling' } });
  show();
  await userEvent.click(await screen.findByRole('button', { name: /^웹사이트/ }));
  await userEvent.type(screen.getByLabelText('시작 URL'), 'https://docs.example.com/');
  await userEvent.click(screen.getByRole('button', { name: '페이지 찾기' }));
  expect(create).toHaveBeenCalledWith('p', 'https://docs.example.com/');
  expect(await screen.findByText(/페이지 3개/)).toBeVisible();
  await userEvent.click(screen.getByRole('checkbox', { name: /admin/ }));
  expect(screen.getByText(/선택 2페이지/)).toBeVisible();
  const begin = screen.getByRole('button', { name: '가져오기 시작' });
  expect(begin).toBeDisabled();
  await userEvent.clear(screen.getByLabelText('금액(USD)'));
  await userEvent.type(screen.getByLabelText('금액(USD)'), '12');
  await userEvent.click(screen.getByRole('checkbox', { name: '견적과 상한을 확인했습니다' }));
  await userEvent.click(begin);
  expect(start).toHaveBeenCalledWith('p', source, ['admin'], {
    pages: 5000,
    tokens: 5_000_000,
    usd: 12,
  });
});

test('the add window is as small as its address until the pages are found; Enter finds them', async () => {
  const create = vi.spyOn(webApi, 'create').mockResolvedValue({ source });
  vi.spyOn(webApi, 'read').mockResolvedValue({ source, preview, report: null });
  show();
  await userEvent.click(await screen.findByRole('button', { name: /^웹사이트/ }));
  const dialog = screen.getByRole('dialog', { name: '웹 사이트' });
  expect(dialog).toHaveClass('sources-modal', 'web-source-dialog');
  expect(dialog).not.toHaveClass('web-source-dialog-found');
  await userEvent.type(screen.getByLabelText('시작 URL'), 'https://docs.example.com/{Enter}');
  expect(create).toHaveBeenCalledWith('p', 'https://docs.example.com/');
  expect(await screen.findByText(/페이지 3개/)).toBeVisible();
  expect(dialog).toHaveClass('web-source-dialog-found');
});

test('a source read past its caps says by how much and is imported only with larger caps', async () => {
  const over = {
    ...source,
    phase: 'over_cap',
    error: '$82.6 > $30.0',
    measured_usd: 82.6,
    measured_tokens: 1_480_000,
  } as WebSource;
  vi.spyOn(webApi, 'read').mockResolvedValue({ source: over, preview, report: null });
  const raise = vi
    .spyOn(webApi, 'raiseCaps')
    .mockResolvedValue({ source: { ...over, phase: 'crawling' } });
  show([over]);
  expect(await screen.findByText(/측정 \$82\.60/)).toBeVisible();
  await userEvent.clear(screen.getByLabelText('금액(USD)'));
  await userEvent.type(screen.getByLabelText('금액(USD)'), '90');
  await userEvent.click(screen.getByRole('button', { name: '상한을 올려 가져오기' }));
  expect(raise).toHaveBeenCalledWith('p', over, { pages: 5000, tokens: 5_000_000, usd: 90 });
});

test('an imported source is listed with its refresh', async () => {
  const imported = {
    ...source,
    phase: 'imported',
    refresh: true,
    unchanged: 3,
    new_pages: 1,
  } as WebSource;
  vi.spyOn(webApi, 'read').mockResolvedValue({ source: imported, preview, report: null });
  const again = vi
    .spyOn(webApi, 'refresh')
    .mockResolvedValue({ source: { ...imported, phase: 'crawling' } });
  show([imported]);
  await userEvent.click(await screen.findByText('수집 정보'));
  expect(await screen.findByText(/같은 페이지 3개/)).toBeVisible();
  await userEvent.click(screen.getByRole('button', { name: '바뀐 페이지만 다시 가져오기' }));
  expect(again).toHaveBeenCalledWith('p', imported);
});

test('an import stopped at its dollar cap reads the pages left under larger caps', async () => {
  const imported = { ...source, phase: 'imported', caps: { ...source.caps, usd: 40 } } as WebSource;
  vi.spyOn(webApi, 'read').mockResolvedValue({
    source: imported,
    preview,
    report: null,
    stopped:
      '[job.budget_reached] 모델 비용 $40.57가 상한 $40.00에 닿아 남은 문서를 읽지 않았습니다.',
  });
  const again = vi
    .spyOn(webApi, 'refresh')
    .mockResolvedValue({ source: { ...imported, phase: 'crawling' } });
  show([imported]);
  expect(await screen.findByText(/모델 비용이 상한에 닿아/)).toBeVisible();
  // The default cap is offered where the source's own is lower.
  expect(screen.getByLabelText('금액(USD)')).toHaveValue(200);
  await userEvent.click(screen.getByRole('button', { name: '상한을 올려 남은 페이지 읽기' }));
  expect(again).toHaveBeenCalledWith('p', imported, { pages: 5000, tokens: 5_000_000, usd: 200 });
});

test('an imported source writes its summary and shows it once written', async () => {
  const imported = { ...source, phase: 'imported', summary_key: 'k' } as WebSource;
  vi.spyOn(webApi, 'read').mockResolvedValue({ source: imported, preview, report: null });
  const ask = vi
    .spyOn(webApi, 'askSummary')
    .mockResolvedValue({ source: { ...imported, phase: 'summarizing' } });
  vi.spyOn(webApi, 'summaryPage').mockResolvedValue({
    sections: [{ id: '', name: '', total: 1 }],
    section: '',
    offset: 0,
    total: 1,
    items: [{ text: 'A finding', links: [] }],
  });
  show([imported]);
  await userEvent.click(await screen.findByRole('button', { name: '사이트 요약 만들기' }));
  expect(ask).toHaveBeenCalledWith('p', imported);
  expect(await screen.findByText('A finding')).toBeVisible();
});
