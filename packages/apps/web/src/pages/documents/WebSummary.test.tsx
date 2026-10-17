import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { webApi, type WebSource } from '../../lib/web-sources';
import { WebSummary } from './WebSummary';

afterEach(() => vi.restoreAllMocks());

test('a long summary shows six findings at a time, with searchable sections and expandable sources', async () => {
  const user = userEvent.setup();
  const sections = [
    { id: '', name: '', total: 13 },
    { id: 'admin/manage', name: 'admin/manage', pages: 682, total: 1 },
    { id: 'dev/sdk', name: 'dev/sdk', pages: 217, total: 1 },
  ];
  const read = vi
    .spyOn(webApi, 'summaryPage')
    .mockImplementation(async (_p, _id, section, offset) => ({
      sections,
      section,
      offset,
      total: section ? 1 : 13,
      items: section
        ? [{ text: 'SDK finding.', links: [] }]
        : Array.from({ length: Math.min(6, 13 - offset) }, (_, i) => ({
            text: `Finding ${offset + i + 1}.`,
            links: [`https://docs.example.com/page-${offset + i}`],
          })),
    }));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <WebSummary projectId="p" source={{ id: 'w', version: 1, summary_key: 'k' } as WebSource} />
    </QueryClientProvider>,
  );
  const overview = await screen.findByRole('region', { name: '전체 개요' });
  expect(await within(overview).findByText('Finding 1.')).toBeVisible();
  expect(overview.querySelectorAll('.web-summary-findings > li')).toHaveLength(6);
  expect(screen.queryByText('Finding 7.')).not.toBeInTheDocument();
  await user.click(within(overview).getAllByText('출처 1개')[0]);
  expect(within(overview).getByRole('link', { name: 'docs.example.com/page-0' })).toHaveAttribute(
    'href',
    'https://docs.example.com/page-0',
  );
  await user.click(within(overview).getByRole('button', { name: '다음 쪽' }));
  expect(await screen.findByText('Finding 7.')).toBeVisible();
  expect(screen.queryByText('Finding 1.')).not.toBeInTheDocument();
  await user.type(screen.getByRole('searchbox'), 'dev');
  const nav = screen.getByRole('navigation', { name: '섹션' });
  expect(within(nav).queryByRole('button', { name: /admin/ })).not.toBeInTheDocument();
  await user.click(within(nav).getByRole('button', { name: /dev\/sdk/ }));
  expect(await screen.findByText('SDK finding.')).toBeVisible();
  expect(screen.getByRole('button', { name: '이전 쪽' })).toBeDisabled();
  expect(screen.getByText('핵심 내용 1개 · 페이지 217개')).toBeVisible();
  expect(read.mock.calls.map((args) => [args[2], args[3]])).toEqual([
    ['', 0],
    ['', 6],
    ['dev/sdk', 0],
  ]);
  await user.clear(screen.getByRole('searchbox'));
  await user.click(within(nav).getByRole('button', { name: '전체 개요' }));
  expect(await screen.findByText('Finding 1.')).toBeVisible();
  expect(read).toHaveBeenCalledTimes(3);
});

test('a replaced summary resets a deleted section and its page before requesting the new version', async () => {
  const user = userEvent.setup();
  let replaced = false;
  const read = vi
    .spyOn(webApi, 'summaryPage')
    .mockImplementation(async (_p, _id, section, offset) => {
      if (replaced && section) throw new Error('Section no longer exists');
      return {
        sections: [
          { id: '', name: '', total: 1 },
          ...(!replaced ? [{ id: 'old', name: 'Old section', total: 8, pages: 8 }] : []),
        ],
        section,
        offset,
        total: section ? 8 : 1,
        items: [
          {
            text: replaced ? 'New overview.' : `Original ${section || 'overview'} ${offset}.`,
            links: [],
          },
        ],
      };
    });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = (key: string) => (
    <QueryClientProvider client={client}>
      <WebSummary projectId="p" source={{ id: 'w', version: 1, summary_key: key } as WebSource} />
    </QueryClientProvider>
  );
  const { rerender } = render(view('first'));
  await user.click(await screen.findByRole('button', { name: /Old section/ }));
  await screen.findByText('Original old 0.');
  await user.click(screen.getByRole('button', { name: '다음 쪽' }));
  await screen.findByText('Original old 6.');
  replaced = true;
  read.mockClear();
  rerender(view('replacement'));
  expect(await screen.findByText('New overview.')).toBeVisible();
  expect(screen.getByRole('button', { name: '전체 개요' })).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(read.mock.calls.map((args) => [args[2], args[3]])).toEqual([['', 0]]);
});
