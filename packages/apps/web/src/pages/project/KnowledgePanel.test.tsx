import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { KnowledgePanel } from './KnowledgePanel';
import { initialKnowledge } from '../../lib/knowledge';
import type { SourceGraphPage } from '../../lib/source-knowledge';

vi.mock('./GraphGlance', () => ({
  TracedGraphGlance: () => <canvas data-testid="knowledge-preview" />,
}));
vi.mock('./CosmicGraphGlance', () => ({
  SourceGraphGlance: ({ page }: { page: SourceGraphPage }) => (
    <canvas data-testid="source-preview" data-nodes={page.nodes.length} />
  ),
}));

function panel(props: Partial<Parameters<typeof KnowledgePanel>[0]> = {}) {
  render(
    <KnowledgePanel
      snapshot={undefined}
      sources={[]}
      onOpenKnowledge={() => {}}
      onOpenSources={() => {}}
      {...props}
    />,
  );
}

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

test('a concept a person defined is counted among the concepts, as the knowledge screen counts it', () => {
  const snapshot = initialKnowledge('p');
  snapshot.concepts = ['customer', 'order'].map((name) => ({
    name,
    label: name,
    description: '',
    synonyms: [],
    identifiers: [],
    bindings: [],
    key_size: 0,
    problems: [],
    source: 'document:guide',
  }));
  snapshot.terms = [
    {
      term: 'regular',
      meaning: 'Bought twice',
      synonyms: [],
      refers: [],
      source: 'user',
      added_by: 'dev',
      added_at: '2026-12-01T00:00:00Z',
    },
  ];
  panel({ snapshot });
  const card = screen.getByRole('button', { name: '지식 그래프 보기' });
  const figures = [...card.querySelectorAll('.deck-figure')].map((f) => f.textContent);
  expect(figures[0]).toBe('3개념');
  expect(figures[2]).toBe('1정의한 개념');
  // The folded deck (a phone) says the same numbers.
  expect(
    screen.getByRole('button', { name: /개념 3 · 지표 0 · 정의한 개념 1/ }),
  ).toBeInTheDocument();
});

test('the initial read reserves the graph and figures instead of giving their space to history', () => {
  panel({ loading: true });
  const card = screen.getByRole('button', { name: '지식 그래프 보기' });
  expect(card).toBeDisabled();
  expect(card.querySelector('.deck-graph-slot')).not.toBeNull();
  expect(card.querySelectorAll('.deck-figure')).toHaveLength(3);
  expect(within(card).queryByTestId('knowledge-preview')).toBeNull();
});

test('the review inbox opens independently from inside the knowledge card', async () => {
  const review = vi.fn();
  const graph = vi.fn();
  panel({ onOpenReview: review, onOpenKnowledge: graph });
  const inbox = screen.getByRole('button', { name: '지식 검토함' });
  const card = inbox.closest('.deck-knowledge-card') as HTMLElement;
  expect(card).not.toBeNull();
  expect(within(card).getAllByRole('button')).toHaveLength(2);
  expect(inbox.parentElement?.closest('button')).toBeNull();
  await userEvent.click(inbox);
  expect(review).toHaveBeenCalledOnce();
  expect(graph).not.toHaveBeenCalled();
});

test('without an inbox action the deck has no review button', () => {
  panel();
  expect(screen.queryByRole('button', { name: '지식 검토함' })).toBeNull();
});

test('documents alone, their own knowledge is the graph preview', () => {
  panel({
    snapshot: initialKnowledge('p'),
    sourceKnowledge: {
      has_usable_knowledge: true,
      indexed: { documents: 3, nodes: 906, edges: 258 },
      nodes: [{ id: 'n1', kind: 'concept' }],
      edges: [],
    } as unknown as SourceGraphPage,
  });
  const card = screen.getByRole('button', { name: '지식 그래프 보기' });
  expect(within(card).getByTestId('source-preview')).toHaveAttribute('data-nodes', '1');
  expect(within(card).queryByTestId('knowledge-preview')).toBeNull();
  expect(within(card).getByText('906')).toBeInTheDocument();
});
