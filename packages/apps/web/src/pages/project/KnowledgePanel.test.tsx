import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import type { ChangeSet } from '../../lib/knowledge';
import { KnowledgePanel } from './KnowledgePanel';
import { initialKnowledge } from '../../lib/knowledge';
import type { SourceGraphPage } from '../../lib/source-knowledge';

vi.mock('./GraphGlance', () => ({
  TracedGraphGlance: () => <canvas data-testid="knowledge-preview" />,
}));

// The deck's decisions and what is worth a look beside them: only synthetic rows.

const set = (id: string): ChangeSet => ({
  id,
  title: id,
  // The same exclusion in both: two waiting sets that say the same thing.
  changes: [{ kind: 'exclusion.set', table: 'shop.orders', column: 'channel', value: 'test' }],
  status: 'pending',
  author: 'mina',
  created_at: '2026-10-01T00:00:00Z',
  base_version: 3,
  applied_version: null,
  decided_by: null,
});

const decisions = {
  items: [
    { id: 'change:cs1', title: 'cs1', reason: '', members: [], kind: 'pending', impact: 'unknown' },
  ],
  total: 1,
  budget_exceeded: false,
};

function panel(props: Partial<Parameters<typeof KnowledgePanel>[0]> = {}) {
  const opened = {
    passedOn: vi.fn(),
    overlaps: vi.fn(),
    pending: vi.fn(),
    proposals: vi.fn(),
    decisions: vi.fn(),
  };
  render(
    <KnowledgePanel
      snapshot={undefined}
      changes={[set('cs1'), set('cs2')]}
      versions={[]}
      sources={[]}
      onOpenDecision={opened.decisions}
      onOpenKnowledge={() => {}}
      onOpenSources={() => {}}
      passedOn={4}
      onOpenPassedOn={opened.passedOn}
      onOpenPending={opened.pending}
      onOpenProposals={opened.proposals}
      onOpenOverlaps={opened.overlaps}
      {...props}
    />,
  );
  return opened;
}

test('decisions and information share one card without adding their counts', async () => {
  const opened = panel({ decisions });
  const card = screen.getByRole('region', { name: '확인할 것' });
  expect(screen.getAllByRole('region')).toHaveLength(1);
  expect(within(card).getAllByRole('listitem')).toHaveLength(3);
  const rows = within(card).getAllByRole('button');
  expect(rows.map((row) => row.textContent)).toEqual([
    '우선 결정1',
    '겹치는 검토 대기 제안2',
    'QuerySpec이 못 한 질문4',
  ]);
  expect(screen.getByRole('button', { name: /^지식/, expanded: false })).toHaveTextContent(
    '확인할 분야 1개',
  );
  await userEvent.click(rows[0]);
  expect(opened.decisions).toHaveBeenCalledWith('all', '');
  await userEvent.click(rows[1]);
  expect(opened.overlaps).toHaveBeenCalled();
  await userEvent.click(rows[2]);
  expect(opened.passedOn).toHaveBeenCalled();
});

test('only the rows with something to show are drawn, and none without any', () => {
  panel({ decisions: { ...decisions, items: [], total: 0 }, changes: [], passedOn: 0 });
  expect(screen.queryByRole('region', { name: '확인할 것' })).not.toBeInTheDocument();
});

test('while the decisions come their place is held, and the kinds before them are not drawn', () => {
  panel({ decisionsLoading: true });
  const held = screen.getByRole('region', { name: '확인할 것' });
  expect(held).toHaveAttribute('aria-busy', 'true');
  expect(within(held).getByRole('status')).toHaveTextContent('결정을 불러오는 중');
  expect(screen.queryByRole('button', { name: /^검토 대기 제안/ })).not.toBeInTheDocument();
  expect(within(held).getByRole('button', { name: /^QuerySpec/ })).toBeInTheDocument();
  // Nothing counted on the folded line until the decisions say how many.
  expect(screen.getByRole('button', { name: /^지식/, expanded: false })).not.toHaveTextContent(
    '확인할',
  );
});

test('with nothing waiting to be decided, no card is held while the decisions come', () => {
  panel({ decisionsLoading: true, changes: [] });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /^우선 결정/ })).not.toBeInTheDocument();
});

test('when the decisions cannot be read, what waits is said by kind as before', () => {
  panel({ decisions: undefined, decisionsLoading: false });
  const check = screen.getByRole('region', { name: /확인할 것/ });
  expect(
    within(check)
      .getAllByRole('button')
      .map((b) => b.textContent),
  ).toEqual(['겹치는 검토 대기 제안2', 'QuerySpec이 못 한 질문4', '검토 대기 제안2']);
  expect(screen.queryByRole('region', { name: '그 밖에 확인할 것' })).not.toBeInTheDocument();
});

test('published knowledge keeps its graph preview when document knowledge is present', () => {
  const snapshot = initialKnowledge('p');
  snapshot.concepts = [
    {
      name: 'customer',
      label: 'Customer',
      description: '',
      synonyms: [],
      identifiers: [],
      bindings: [],
      key_size: 0,
      problems: [],
      source: 'document:guide',
    },
  ];
  panel({
    snapshot,
    sourceKnowledge: {
      has_usable_knowledge: true,
      indexed: { documents: 776, nodes: 18346, edges: 3011 },
    } as SourceGraphPage,
  });
  const card = screen.getByRole('button', { name: '지식 그래프 보기' });
  expect(within(card).getByTestId('knowledge-preview')).toBeVisible();
  expect(within(card).queryByText('자료 근거 지식')).toBeNull();
});

test('the review inbox opens from the deck only where review is enabled', async () => {
  const review = vi.fn();
  panel({ onOpenReview: review });
  await userEvent.click(screen.getByRole('button', { name: '지식 검토함' }));
  expect(review).toHaveBeenCalledOnce();
});

test('without review enabled the deck has no review inbox', () => {
  panel();
  expect(screen.queryByRole('button', { name: '지식 검토함' })).toBeNull();
});
