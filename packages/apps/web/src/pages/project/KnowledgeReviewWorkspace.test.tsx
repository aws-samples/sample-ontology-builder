import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { Dialog } from '../../components/Dialog';
import { initialKnowledge } from '../../lib/knowledge';
import { KnowledgeReviewWorkspace } from './KnowledgeReviewWorkspace';

vi.mock('./KnowledgeReviewInbox', () => ({
  KnowledgeReviewCase: ({ id, canEdit }: { id: string; canEdit: boolean }) => (
    <div>
      <p>Definition case: {id}</p>
      <button type="button" disabled={!canEdit}>
        Apply definition
      </button>
    </div>
  ),
  KnowledgeReviewInbox: () => <p>Registered definitions and evidence</p>,
}));
vi.mock('./FallthroughDialog', () => ({
  FallthroughReport: () => <p>Questions answered by other paths: 55</p>,
}));
vi.mock('../source/EvidenceReview', () => ({ EvidenceReview: () => null }));
vi.mock('./KnowledgeReviewTools', () => ({ KnowledgeReviewTools: () => null }));
vi.mock('./PendingReview', () => ({
  PendingReviewContent: ({ initialChange }: { initialChange?: string }) => (
    <p>Review the proposed change: {initialChange}</p>
  ),
}));
vi.mock('./OverlapReview', () => ({ OverlapReviewContent: () => null }));
vi.mock('../source/ProposalWorkspace', () => ({
  ProposalWorkspace: ({
    initialDecision,
    singleDecision,
  }: {
    initialDecision?: string;
    singleDecision?: boolean;
  }) => (
    <p>
      {singleDecision ? 'Selected proposal' : 'Proposal list'}: {initialDecision}
    </p>
  ),
}));

afterEach(() => vi.unstubAllGlobals());

function setup(mode = 'review', kind = 'registry') {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({
        items: ['first', 'chosen'].map((id) => ({
          id: kind === 'pending' ? `change:${id}` : id,
          title: `Definition ${id}`,
          kind,
          reason: 'The sources use different definitions.',
          members: [],
          impact: 'unknown',
          basis: 'a'.repeat(64),
          state: 'open',
          state_revision: 0,
          assignee: '',
        })),
        total: 2,
        next: null,
        counts: { all: 2, open: 2, blocked: 0, deferred: 0 },
      }),
    ),
  );
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Dialog open title="지식 검토함" onClose={() => {}}>
        <KnowledgeReviewWorkspace
          projectId="p"
          snapshot={initialKnowledge('p')}
          changes={[]}
          canEdit
          registry={{ enabled: mode !== 'disabled', mode }}
          onOpenKnowledge={() => {}}
        />
      </Dialog>
    </QueryClientProvider>,
  );
}

test('the inbox opens the decision queue directly and keeps the selected case when returning', async () => {
  setup();
  const user = userEvent.setup();
  const list = await screen.findByRole('navigation', { name: '결정 목록' });
  expect(screen.queryByRole('button', { name: /우선 결정/ })).toBeNull();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(within(list).getByRole('button', { name: /^Definition chosen/ }));
  await user.click(screen.getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(screen.getByText('Definition case: chosen')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Apply definition' })).toBeEnabled();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(screen.getByRole('button', { name: '판단 목록으로' }));
  expect(screen.getByRole('heading', { name: 'Definition chosen' })).toBeVisible();
  expect(within(list).getByRole('button', { name: /^Definition chosen/ })).toHaveAttribute(
    'aria-current',
    'true',
  );
});

test('answer improvement is separate from pending decisions and stays in the same inbox', async () => {
  setup();
  const user = userEvent.setup();
  await screen.findByRole('navigation', { name: '결정 목록' });
  expect(screen.queryByText(/Questions answered by other paths/)).toBeNull();
  await user.click(screen.getByRole('tab', { name: '답변 개선' }));
  expect(screen.getByText('Questions answered by other paths: 55')).toBeVisible();
  expect(screen.queryByRole('navigation', { name: '결정 목록' })).toBeNull();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  await user.click(screen.getByRole('tab', { name: '정의·근거' }));
  expect(screen.getByText('Registered definitions and evidence')).toBeVisible();
  await user.keyboard('{Home}');
  expect(screen.getByRole('tab', { name: '판단할 항목' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('navigation', { name: '결정 목록' })).toBeVisible();
});

test('an observed definition remains read-only when opened from the decision queue', async () => {
  setup('observe');
  await userEvent.click(await screen.findByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(screen.getByRole('button', { name: 'Apply definition' })).toBeDisabled();
});

test('a selected pending change opens by its change ID in the same inbox', async () => {
  setup('review', 'pending');
  const list = await screen.findByRole('navigation', { name: '결정 목록' });
  await userEvent.click(within(list).getByRole('button', { name: /^Definition chosen/ }));
  await userEvent.click(screen.getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(screen.getByText('Review the proposed change: chosen')).toBeVisible();
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
});

test('a selected proposal opens as one review instead of another list', async () => {
  setup('review', 'proposals');
  const list = await screen.findByRole('navigation', { name: '결정 목록' });
  await userEvent.click(within(list).getByRole('button', { name: /^Definition chosen/ }));
  await userEvent.click(screen.getByRole('button', { name: '변경 내용과 영향 검토' }));
  expect(screen.getByText('Selected proposal: chosen')).toBeVisible();
  expect(screen.queryByText(/Proposal list/)).toBeNull();
});

test('projects without the definition registry still have decisions and answer improvement', async () => {
  setup('disabled');
  expect(screen.queryByRole('tab', { name: '정의·근거' })).toBeNull();
  expect(await screen.findByRole('navigation', { name: '결정 목록' })).toBeVisible();
  await userEvent.click(screen.getByRole('tab', { name: '답변 개선' }));
  expect(screen.getByText('Questions answered by other paths: 55')).toBeVisible();
});
