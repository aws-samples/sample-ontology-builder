import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, test, vi } from 'vitest';
import { knowledgeApi, type DefinitionDraft, type KnowledgeSnapshot } from '../../lib/knowledge';
import { ConceptDefineButton } from './ConceptDefine';
import { DraftProvider } from './DraftContext';
import { draftKey } from './knowledge-draft';

const snapshot = {
  version: 3,
  tables: [
    {
      id: 'db.film',
      name: 'film',
      label: '영화',
      columns: [
        { name: 'rental_rate', label: '대여 요금' },
        { name: 'rating', label: '관람 등급' },
      ],
    },
  ],
  concepts: [
    {
      name: 'film',
      label: '영화',
      synonyms: [],
      bindings: [{ table: 'db.film', columns: ['film_id'], identity: true }],
    },
  ],
  metrics: [],
  terms: [],
} as unknown as KnowledgeSnapshot;

const drafted: DefinitionDraft = {
  name: '프리미엄 영화',
  meaning: '프리미엄 영화는 대여료가 4.99이고 R 등급이 아닌 영화',
  structure: {
    table: 'db.film',
    conditions: [
      { table: 'db.film', column: 'rental_rate', op: '=', value: '4.99' },
      { table: 'db.film', column: 'rating', op: '!=', value: 'R' },
    ],
    related_rows: [],
    unmapped: ['소비상권 근처'],
  },
  refers: [{ table: 'db.film', column: 'rental_rate', values: ['4.99'] }],
  parent: { kind: 'concept', id: 'film', label: '영화' },
  mapped: false,
};

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

test('a sentence is drawn as a kind of its concept with its conditions, and added to the draft', async () => {
  const user = userEvent.setup();
  const asked = vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), drafted.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  expect(asked).toHaveBeenCalledWith('p1', { text: drafted.meaning });
  // The picture: what it is a kind of, the concept, each condition and whether it applies.
  const tree = await screen.findByLabelText('프리미엄 영화의 정의');
  expect(tree).toHaveTextContent('영화');
  expect(tree).toHaveTextContent('영화의 한 종류');
  expect(tree).toHaveTextContent('대여 요금 = 4.99');
  expect(tree).toHaveTextContent('관람 등급 ≠ R');
  expect(tree).toHaveTextContent('소비상권 근처');
  // Every condition is counted as defined (core.query.defined_concepts), any operator.
  const [applied, compared, unknown] = tree.querySelectorAll('li');
  expect(applied).toHaveAttribute('data-state', 'applied');
  expect(compared).toHaveAttribute('data-state', 'applied');
  expect(unknown).toHaveAttribute('data-state', 'unknown');
  // The name as drafted, changed by the person; then into the draft as a term.
  const name = screen.getByLabelText('이름');
  expect(name).toHaveValue('프리미엄 영화');
  await user.clear(name);
  await user.type(name, '고급 영화');
  await user.click(screen.getByRole('button', { name: '변경에 담기' }));
  const [change] = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(change).toMatchObject({
    kind: 'term.add',
    term: {
      term: '고급 영화',
      meaning: drafted.meaning,
      structure: drafted.structure,
      refers: drafted.refers,
      added_by: '',
    },
  });
});

test('rewriting goes back to the sentence', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={['프리미엄 영화']} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), drafted.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  // A word the knowledge holds: said to be replaced.
  expect(await screen.findByText(/같은 단어가 이미 있습니다/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '다시 쓰기' }));
  expect(await screen.findByLabelText('정의 문장')).toHaveValue(drafted.meaning);
});

test('a definition made of another draws that one with its own conditions beneath it', async () => {
  const user = userEvent.setup();
  const known = {
    ...snapshot,
    terms: [
      {
        term: '프리미엄 영화',
        meaning: '대여료가 4.99인 영화',
        refers: [],
        synonyms: [],
        source: '',
        added_by: 'a',
        added_at: '2026-11-24T00:00:00Z',
        structure: {
          table: 'db.film',
          conditions: [{ table: 'db.film', column: 'rental_rate', op: '=', value: '4.99' }],
          related_rows: [],
          unmapped: [],
        },
      },
    ],
  } as unknown as KnowledgeSnapshot;
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue({
    ...drafted,
    name: '성인 프리미엄 영화',
    structure: {
      table: 'db.film',
      conditions: [{ table: 'db.film', column: 'rating', op: '=', value: 'R' }],
      related_rows: [],
      unmapped: [],
      uses: ['프리미엄 영화'],
    },
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={known} taken={['프리미엄 영화']} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(
    screen.getByLabelText('정의 문장'),
    '성인 프리미엄 영화는 프리미엄 영화 중 R 등급',
  );
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  const tree = await screen.findByLabelText('성인 프리미엄 영화의 정의');
  const used = tree.querySelector('li[data-state="uses"]')!;
  expect(used).toHaveTextContent('프리미엄 영화');
  expect(used).toHaveTextContent('정의한 개념을 그대로 씀');
  expect(used).toHaveTextContent('대여 요금 = 4.99');
});

test('a concept defined before is defined again from its own sentence, under its own name', async () => {
  const user = userEvent.setup();
  const asked = vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton
          snapshot={snapshot}
          taken={['프리미엄 영화']}
          again={{ name: '프리미엄 영화', meaning: '대여료가 4.99인 영화' }}
        />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' }));
  const sentence = screen.getByLabelText('정의 문장');
  expect(sentence).toHaveValue('대여료가 4.99인 영화');
  await user.clear(sentence);
  await user.type(sentence, '대여료가 4.99 이상인 영화');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  expect(asked).toHaveBeenCalledWith('p1', {
    text: '대여료가 4.99 이상인 영화',
    name: '프리미엄 영화',
  });
  expect(await screen.findByLabelText('이름')).toHaveValue('프리미엄 영화');
});
