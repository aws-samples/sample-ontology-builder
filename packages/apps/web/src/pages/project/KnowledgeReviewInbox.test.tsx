import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import { KnowledgeReviewInbox } from './KnowledgeReviewInbox';
import { waitUntil } from '../../test-wait';

vi.mock('../source/EvidenceReview', () => ({ EvidenceReview: () => null }));
vi.mock('../documents/DocumentDetail', () => ({ DocumentDetail: () => null }));
vi.mock('./KnowledgeReviewTools', () => ({ KnowledgeReviewTools: () => null }));
afterEach(() => vi.unstubAllGlobals());

function setup(canEdit = true) {
  const sent: { selected: { id: string; support_revision: number; case_revision: number }[] }[] =
    [];
  let revision = 1;
  const candidate = {
    id: 'r',
    label: 'Employment',
    status: 'open',
    semantic_revision: 1,
    support_revision: 3,
    supports: 3,
    contradictions: 0,
    case_revision: 1,
    value: { description: 'Person works for organization' },
    requires: [{ target: 'person', case_id: 'dependency' }],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (raw: string, init?: RequestInit) => {
      const url = new URL(raw, 'http://localhost');
      if (url.pathname.endsWith('/decisions')) {
        sent.push(JSON.parse(String(init?.body)));
        return Response.json({ id: 'decision', state: 'applied', action: 'reject' });
      }
      if (url.pathname.endsWith('/cases'))
        return Response.json({
          items: [
            {
              id: 'root',
              question: 'Employment definition',
              revision,
              state: 'open',
              candidates: 1,
            },
          ],
          next: null,
        });
      if (url.pathname.endsWith('/cases/root'))
        return Response.json({
          case: {
            id: 'root',
            question: 'Employment definition',
            revision,
            state: 'open',
            candidates: 1,
          },
          candidates: [candidate],
          next: null,
        });
      if (url.pathname.endsWith('/cases/dependency'))
        return Response.json({
          case: { id: 'dependency', revision: 4 },
          candidates: [
            {
              id: 'person',
              label: 'Person',
              status: 'open',
              semantic_revision: 2,
              support_revision: 7,
              supports: 7,
              contradictions: 0,
              case_revision: 4,
              value: { description: 'A human being' },
            },
          ],
          next: null,
        });
      return Response.json({ items: [], next: null });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <KnowledgeReviewInbox projectId="p" canEdit={canEdit} />
    </QueryClientProvider>,
  );
  return {
    sent,
    client,
    change: () => {
      revision = 2;
    },
  };
}

test('excludes selected prerequisites when rejecting the root alternative', async () => {
  const { sent } = setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: /Person works/ }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '업무 담당자 확인');
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).toBeDisabled();
  await userEvent.click(await screen.findByRole('radio', { name: 'A human being' }));
  expect(screen.getByRole('button', { name: '선택한 정의 검토' })).toBeEnabled();
  await userEvent.click(screen.getByRole('button', { name: '같은 전제에서 제외' }));
  await waitUntil(() => sent.length === 1);
  expect(sent[0].selected).toEqual([
    { id: 'r', semantic_revision: 1, support_revision: 3, case_revision: 1 },
  ]);
});

test('blocks stale choices when another alternative arrives', async () => {
  const { change, client } = setup();
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  await userEvent.click(await screen.findByRole('radio', { name: /Person works/ }));
  await userEvent.type(screen.getByLabelText('판단 이유'), '선택');
  change();
  await client.invalidateQueries({ queryKey: ['knowledge-review-case'] });
  expect(await screen.findByText(/검토한 뒤 정의나 반례가 바뀌었습니다/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '같은 전제에서 제외' })).toBeDisabled();
});

test('viewers cannot select or prepare a definition', async () => {
  setup(false);
  await userEvent.click(await screen.findByRole('button', { name: /Employment definition/ }));
  expect(await screen.findByRole('radio', { name: /Person works/ })).toBeDisabled();
  expect(screen.queryByRole('button', { name: '선택한 정의 검토' })).not.toBeInTheDocument();
});
