import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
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

// The engine finds nothing of a definition unless a test says what it reads (a definition is
// saved only once it is read: U06).
beforeEach(() => {
  vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([]);
});

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

/** Added to the draft once what the engine reads of it as it is now has come back. */
async function addToDraft(user: ReturnType<typeof userEvent.setup>) {
  const save = screen.getByRole('button', { name: '변경에 담기' });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
}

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
  await addToDraft(user);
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

test('a concept it is defined by that nothing says is defined beneath its picture, then drawn into it', async () => {
  const user = userEvent.setup();
  const outer: DefinitionDraft = {
    name: '좋은 상권',
    meaning: '좋은 상권은 역세권이면서 소비상권을 가진다',
    structure: {
      table: null,
      conditions: [],
      related_rows: [],
      // A concept it is made of that nothing defines yet is a part unsaid until defined.
      unmapped: ['역세권', '소비상권'],
    },
    refers: [],
    parent: null,
    mapped: false,
    undefined: ['역세권', '소비상권'],
  };
  const inner: DefinitionDraft = {
    name: '역세권',
    meaning: '역세권은 역에서 500m 안',
    structure: { table: null, conditions: [], related_rows: [], unmapped: ['역에서 500m 안'] },
    refers: [],
    parent: null,
    mapped: false,
  };
  const asked = vi
    .spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer)
    .mockResolvedValueOnce(inner);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), outer.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  // Each concept nothing says, to define next: beneath the picture, in the same window.
  await user.click(await screen.findByRole('button', { name: '역세권' }));
  expect(screen.getAllByRole('dialog')).toHaveLength(1);
  const beneath = screen.getByRole('region', { name: '역세권 정의' });
  await user.type(within(beneath).getByLabelText('역세권 정의 문장'), inner.meaning);
  await user.click(within(beneath).getByRole('button', { name: '정리하기' }));
  expect(asked).toHaveBeenLastCalledWith('p1', { text: inner.meaning, name: '역세권' });
  // Drawn into it at once: it refers to the one defined, with what that one is; that one is
  // marked defined (and may be taken out), the other is left to define.
  const tree = await screen.findByLabelText('좋은 상권의 정의');
  await expect.poll(() => tree.textContent).toContain('역에서 500m 안');
  expect(tree.querySelector('li[data-state="uses"]')).toHaveTextContent('역세권');
  await expect.poll(() => screen.queryByRole('region', { name: '역세권 정의' })).toBeNull();
  expect(screen.getByRole('button', { name: '역세권 빼기' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '소비상권' })).toBeInTheDocument();
  // Nothing is in the draft until the whole is added.
  expect(localStorage.getItem(draftKey('p1'))).toBeNull();
  // Defined again from what it was: the same sentence, other words given to it; nothing
  // read again when the sentence did not change.
  await user.click(screen.getByRole('button', { name: '역세권 다시 정의' }));
  const again = await screen.findByRole('region', { name: '역세권 정의' });
  expect(within(again).getByLabelText('역세권 정의 문장')).toHaveValue(inner.meaning);
  await user.type(within(again).getByLabelText('역세권의 다른 말'), '역 근처, near station');
  const calls = asked.mock.calls.length;
  await user.click(within(again).getByRole('button', { name: '정리하기' }));
  await expect.poll(() => screen.queryByRole('region', { name: '역세권 정의' })).toBeNull();
  expect(asked.mock.calls.length).toBe(calls);
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  // The one it is made of first, so it is there when this one is applied.
  expect(changes.map((c: { term: { term: string } }) => c.term.term)).toEqual([
    '역세권',
    '좋은 상권',
  ]);
  expect(changes[0].term.synonyms).toEqual(['역 근처', 'near station']);
  expect(changes[1].term.structure).toMatchObject({
    uses: ['역세권'],
    unmapped: ['소비상권'],
  });
});

test('a chain of concepts defined beneath the picture unfolds in it to the last', async () => {
  const user = userEvent.setup();
  const blank = { table: null, conditions: [], related_rows: [], unmapped: [] };
  const reading = (name: string, meaning: string, unmapped: string[], next: string[]) =>
    ({
      name,
      meaning,
      structure: { ...blank, unmapped },
      refers: [],
      parent: null,
      mapped: false,
      undefined: next,
    }) satisfies DefinitionDraft;
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(reading('좋은 상권', '좋은 상권은 역세권이다', ['역세권'], ['역세권']))
    .mockResolvedValueOnce(reading('역세권', '역세권은 소비상권이다', ['소비상권'], ['소비상권']))
    .mockResolvedValueOnce(
      reading('소비상권', '소비상권은 별마트가 있는 곳', ['별마트'], ['별마트']),
    );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), '좋은 상권은 역세권이다');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  for (const [name, sentence] of [
    ['역세권', '역세권은 소비상권이다'],
    ['소비상권', '소비상권은 별마트가 있는 곳'],
  ]) {
    await user.click(await screen.findByRole('button', { name }));
    const beneath = screen.getByRole('region', { name: `${name} 정의` });
    await user.type(within(beneath).getByLabelText(`${name} 정의 문장`), sentence);
    await user.click(within(beneath).getByRole('button', { name: '정리하기' }));
    await screen.findByRole('button', { name: `${name} 빼기` });
  }
  // 좋은 상권 → 역세권 → 소비상권 → 별마트 (no column says it), each beneath the one before.
  const tree = screen.getByLabelText('좋은 상권의 정의');
  const station = tree.querySelector('li[data-state="uses"]')!;
  expect(station).toHaveTextContent('역세권');
  const market = station.querySelector('li[data-state="uses"]')!;
  expect(market).toHaveTextContent('소비상권');
  expect(market.querySelector('li[data-state="unknown"]')).toHaveTextContent('별마트');
  expect(screen.getByRole('button', { name: '별마트' })).toBeInTheDocument();
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  // Deepest first: each is in the knowledge when the one made of it is applied.
  expect(changes.map((c: { term: { term: string } }) => c.term.term)).toEqual([
    '소비상권',
    '역세권',
    '좋은 상권',
  ]);
  expect(changes[1].term.structure.uses).toEqual(['소비상권']);
  expect(changes[2].term.structure.uses).toEqual(['역세권']);
});

test('its named things and relations are linked, offered or made new, a value asked in place', async () => {
  const user = userEvent.setup();
  const known = {
    ...snapshot,
    individuals: [{ name: '봄날카페', synonyms: ['스벅'] }],
    relation_types: [],
  } as unknown as KnowledgeSnapshot;
  const reading: DefinitionDraft = {
    name: '좋은 상권',
    meaning: '좋은 상권은 스벅 근처이고 별마트 옆',
    structure: {
      table: null,
      conditions: [],
      related_rows: [],
      unmapped: [],
      relations: [
        { relation: '근처', target_kind: 'individual', target: '봄날카페', value: null },
        { relation: '옆', target_kind: 'individual', target: '별마트', value: 50 },
      ],
    },
    refers: [],
    parent: null,
    mapped: false,
    vocabulary: [
      {
        word: '스벅',
        kind: 'individual',
        match: { kind: 'individual', id: '봄날카페', label: '봄날카페' },
      },
      {
        word: '근처',
        kind: 'relation',
        vague: { asks: '근처는 몇 m 이내인가요?', unit: 'm' },
        unit: 'm',
      },
      { word: '별마트', kind: 'individual', candidates: [] },
      {
        word: '옆',
        kind: 'relation',
        unit: 'm',
        candidates: [{ kind: 'relation', id: '근처', label: '근처' }],
      },
    ],
  };
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(reading);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={known} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), reading.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  const words = await screen.findByRole('region', { name: '개체와 관계' });
  // Said exactly: linked; not held: new; a hit: offered, not taken.
  expect(words).toHaveTextContent("있는 지식 '봄날카페'에 연결");
  expect(words).toHaveTextContent('새 개체로 저장');
  // The value the sentence left unstated, asked in place; the one it stated, kept.
  // Each use with its own value: the unstated one asked, the stated one kept.
  await user.type(within(words).getByLabelText('봄날카페 근처 값(m)'), '300');
  expect(within(words).getByLabelText('별마트 옆 값(m)')).toHaveValue(50);
  const tree = screen.getByLabelText('좋은 상권의 정의');
  expect(tree).toHaveTextContent('봄날카페 근처 300m 이내');
  // Its bound changed in place: at least it.
  await user.selectOptions(within(words).getByLabelText('별마트 옆 비교'), '>=');
  await user.click(within(words).getByRole('button', { name: "'근처'와(과) 같아요" }));
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  // The new ones first: 근처 (its first value its default), 별마트; then the definition, 옆
  // read as the 근처 the search found.
  expect(changes.map((c: { kind: string }) => c.kind)).toEqual([
    'relation_type.add',
    'individual.add',
    'term.add',
  ]);
  expect(changes[0].relation).toMatchObject({
    name: '근처',
    parameter: { unit: 'm', default: 300 },
  });
  expect(changes[1].individual.name).toBe('별마트');
  expect(changes[2].term.structure.relations).toEqual([
    // A value with no bound said: at most it (within).
    { relation: '근처', target_kind: 'individual', target: '봄날카페', value: 300, op: '<=' },
    { relation: '근처', target_kind: 'individual', target: '별마트', value: 50, op: '>=' },
  ]);
});

test('a draft the engine reads as a kind of a kept one is offered; one no thing can be is not added', async () => {
  const user = userEvent.setup();
  const reading = (value: string): DefinitionDraft => ({
    ...drafted,
    name: '대작',
    structure: {
      ...drafted.structure,
      unmapped: [],
      conditions: [{ table: 'db.film', column: 'length', op: '>=', value }],
    },
  });
  const asked = vi
    .spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(reading('150'))
    .mockResolvedValueOnce(reading('999'));
  // What the engine reads of the definition as sent (as it is now in the window).
  vi.spyOn(knowledgeApi, 'definitionInferences').mockImplementation(async (_, terms = []) => {
    const mine = terms.at(-1)!;
    return mine.structure?.conditions[0]?.value === '150'
      ? [{ kind: 'kind_of', term: mine.term, other: '장편 영화', why: [] }]
      : [{ kind: 'contradiction', term: mine.term, other: '', why: ['range|length'] }];
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), '대작은 150분 이상');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  await user.click(
    await screen.findByRole('button', { name: '대작을(를) 장편 영화의 한 종류로 반영' }),
  );
  await addToDraft(user);
  const [change] = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(change.term.structure.broader).toEqual(['장편 영화']);
  // No thing can be it: said, and not added.
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), '대작은 150분 이상이고 100분 미만');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  expect(
    await screen.findByText(/정의가 서로 맞지 않아요: length: 범위가 겹치지 않음/),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
  expect(asked).toHaveBeenCalledTimes(2);
});

test('a value said again is read again: a kind inferred of the old one is offered no more', async () => {
  const user = userEvent.setup();
  const near: DefinitionDraft = {
    name: '역세권',
    meaning: '역세권은 역 근처 500m',
    structure: {
      table: 'db.film',
      conditions: [],
      related_rows: [],
      unmapped: [],
      relations: [
        { relation: '근처', target_kind: 'individual', target: '역', value: 500, op: '<=' },
      ],
    },
    refers: [],
    parent: null,
    mapped: false,
    vocabulary: [
      {
        word: '근처',
        kind: 'relation',
        match: { kind: 'relation', id: '근처', label: '근처' },
        unit: 'm',
      },
      { word: '역', kind: 'individual', match: { kind: 'individual', id: '역', label: '역' } },
    ],
  };
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(near);
  const inferences = vi
    .spyOn(knowledgeApi, 'definitionInferences')
    .mockImplementation(async (_, terms = []) =>
      terms.at(-1)!.structure?.relations?.[0]?.value === 500
        ? [{ kind: 'kind_of', term: terms.at(-1)!.term, other: '넓은 역세권', why: [] }]
        : [],
    );
  const known = {
    ...snapshot,
    individuals: [{ name: '역', synonyms: [] }],
    relation_types: [{ name: '근처', label: '근처', parameter: { name: '거리', unit: 'm' } }],
  } as unknown as KnowledgeSnapshot;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={known} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), near.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  const offer = { name: '역세권을(를) 넓은 역세권의 한 종류로 반영' };
  expect(await screen.findByRole('button', offer)).toBeInTheDocument();
  // Review R03: 500 said as 2000; what was read of 500 is no more offered.
  const value = screen.getByRole('spinbutton');
  await user.clear(value);
  await user.type(value, '2000');
  expect(screen.queryByRole('button', offer)).toBeNull();
  await waitFor(() =>
    expect(inferences.mock.calls.at(-1)![1]!.at(-1)!.structure?.relations?.[0]?.value).toBe(2000),
  );
  await waitFor(() => expect(screen.getByRole('button', { name: '변경에 담기' })).toBeEnabled());
  expect(screen.queryByRole('button', offer)).toBeNull();
});

test("defined again where the draft defined it, it starts from the draft's sentence and words", async () => {
  const user = userEvent.setup();
  const old = {
    term: '역세권',
    meaning: 'old sentence',
    synonyms: ['역 근처'],
    refers: [],
    source: 'person',
    added_by: 'a',
    added_at: '2026-11-24T00:00:00Z',
    structure: { table: null, conditions: [], related_rows: [], unmapped: [] },
  };
  localStorage.setItem(
    draftKey('p1'),
    JSON.stringify({
      base: 3,
      changes: [{ kind: 'term.add', term: { ...old, meaning: 'new draft sentence' } }],
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton
          snapshot={{ ...snapshot, terms: [old] } as unknown as KnowledgeSnapshot}
          taken={['역세권']}
          again={{ name: '역세권', meaning: old.meaning }}
        />
      </DraftProvider>
    </QueryClientProvider>,
  );
  // Review R05.
  await user.click(screen.getByRole('button', { name: '역세권 다시 정의' }));
  expect(screen.getByLabelText('정의 문장')).toHaveValue('new draft sentence');
});

test('a concept already in the draft is linked, drawn with what it is, and not added again', async () => {
  const user = userEvent.setup();
  const station = {
    term: '역세권',
    meaning: '역세권은 역으로부터 500m 이내',
    synonyms: [],
    refers: [],
    source: '',
    added_by: '',
    added_at: '2026-11-24T00:00:00Z',
    structure: {
      table: null,
      conditions: [],
      related_rows: [],
      unmapped: [],
      relations: [
        { relation: '거리', target_kind: 'individual', target: '역', value: 500, op: '<=' },
      ],
    },
  };
  localStorage.setItem(
    draftKey('p1'),
    JSON.stringify({
      base: 3,
      changes: [
        {
          kind: 'relation_type.add',
          relation: {
            name: '거리',
            label: '거리',
            description: '',
            domain: '',
            range: '',
            source: '',
            parameter: { name: 'value', unit: 'm', default: 500 },
          },
        },
        { kind: 'term.add', term: station },
      ],
    }),
  );
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue({
    name: '좋은상권',
    meaning: '좋은상권은 역세권이다',
    structure: { table: null, conditions: [], related_rows: [], unmapped: ['역세권'] },
    refers: [],
    parent: null,
    mapped: false,
    undefined: ['역세권'],
  });
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={snapshot} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), '좋은상권은 역세권이다');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  const tree = await screen.findByLabelText('좋은상권의 정의');
  // Linked: drawn with what it is (its relation, in its unit), never asked to be defined again.
  expect(tree.querySelector('li[data-state="uses"]')).toHaveTextContent('역세권');
  expect(tree).toHaveTextContent('역 거리 500m 이내');
  expect(tree.querySelector('li[data-state="unknown"]')).toBeNull();
  expect(screen.queryByRole('button', { name: '역세권' })).toBeNull();
  expect(screen.getByTitle('변경에 담긴 정의를 씁니다')).toHaveTextContent('역세권');
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  // Only the new one: the one it is made of is in the draft already.
  expect(
    changes.map((c: { kind: string; term?: { term: string } }) => c.term?.term ?? c.kind),
  ).toEqual(['relation_type.add', '역세권', '좋은상권']);
  expect(changes[2].term.structure.uses).toEqual(['역세권']);
});

/** A sentence read with a relation to a concept nothing says yet (`to`): near it. */
const nearReading = (name: string, meaning: string, to: string): DefinitionDraft => ({
  name,
  meaning,
  structure: {
    table: null,
    conditions: [],
    related_rows: [],
    unmapped: [],
    relations: [{ relation: '근처', target_kind: 'term', target: to, value: 500, op: '<=' }],
  },
  refers: [],
  parent: null,
  mapped: false,
  undefined: [to],
  vocabulary: [
    {
      word: '근처',
      kind: 'relation',
      match: { kind: 'relation', id: '근처', label: '근처' },
      unit: 'm',
    },
    { word: to, kind: 'concept' },
  ],
});

const withNear = {
  ...snapshot,
  relation_types: [{ name: '근처', label: '근처', parameter: { name: '거리', unit: 'm' } }],
} as unknown as KnowledgeSnapshot;

test('a relation to a concept defined beneath the picture relates to it, never is it as well', async () => {
  const user = userEvent.setup();
  const outer = nearReading('역세권', '소비상권 근처인 지역', '소비상권');
  const inner: DefinitionDraft = {
    ...drafted,
    name: '소비상권',
    meaning: 'R 등급인 영화',
    structure: {
      table: 'db.film',
      conditions: [{ table: 'db.film', column: 'rating', op: '=', value: 'R' }],
      related_rows: [],
      unmapped: [],
    },
  };
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer)
    .mockResolvedValueOnce(inner);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={withNear} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), outer.meaning);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  await user.click(await screen.findByRole('button', { name: '소비상권' }));
  const beneath = screen.getByRole('region', { name: '소비상권 정의' });
  await user.type(within(beneath).getByLabelText('소비상권 정의 문장'), inner.meaning);
  await user.click(within(beneath).getByRole('button', { name: '정리하기' }));
  await screen.findByRole('button', { name: '소비상권 빼기' });
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(changes.map((c: { term: { term: string } }) => c.term.term)).toEqual([
    '소비상권',
    '역세권',
  ]);
  // Near one, as when it names one defined before (the server's draft): its relation's
  // target alone, not a plain use besides it (which would say it is one itself).
  expect(changes[1].term.structure.uses ?? []).toEqual([]);
  expect(changes[1].term.structure.relations).toEqual([
    { relation: '근처', target_kind: 'term', target: '소비상권', value: 500, op: '<=' },
  ]);
});

test('a concept defined beneath the picture goes into the draft after the one it relates to', async () => {
  const user = userEvent.setup();
  const plain = (name: string, meaning: string): DefinitionDraft => ({
    ...drafted,
    name,
    meaning,
    structure: { table: null, conditions: [], related_rows: [], unmapped: [meaning] },
  });
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(nearReading('좋은 상권', '역세권 근처', '역세권'))
    .mockResolvedValueOnce(nearReading('역세권', '역 근처', '역'))
    .mockResolvedValueOnce(plain('역', '지하철역'));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={withNear} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), '역세권 근처');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  for (const [name, sentence] of [
    ['역세권', '역 근처'],
    ['역', '지하철역'],
  ]) {
    await user.click(await screen.findByRole('button', { name }));
    const beneath = screen.getByRole('region', { name: `${name} 정의` });
    await user.type(within(beneath).getByLabelText(`${name} 정의 문장`), sentence);
    await user.click(within(beneath).getByRole('button', { name: '정리하기' }));
    await screen.findByRole('button', { name: `${name} 빼기` });
  }
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  // Each is in the knowledge when the one related to it is applied (the server checks a
  // relation's target is there), though none is a use of another.
  expect(changes.map((c: { term: { term: string } }) => c.term.term)).toEqual([
    '역',
    '역세권',
    '좋은 상권',
  ]);
  expect(changes[1].term.structure.uses ?? []).toEqual([]);
  expect(changes[2].term.structure.uses ?? []).toEqual([]);
});

test('a concept defined again keeps its other words and other languages unless they are changed', async () => {
  const user = userEvent.setup();
  const form = {
    label: 'Station area',
    description: 'Films rated R',
    synonyms: ['station zone'],
    origin: 'edited',
    basis: 'b1',
    needs_review: false,
  };
  const prior = {
    ...snapshot,
    terms: [
      {
        term: '프리미엄 영화',
        meaning: '대여료가 4.99인 영화',
        synonyms: ['station area', '역 근처'],
        refers: [],
        structure: drafted.structure,
        i18n: { en: form },
        meaning_id: 'm1',
        source: 'person',
        added_by: 'a',
        added_at: '2026-11-24T00:00:00Z',
      },
    ],
  } as unknown as KnowledgeSnapshot;
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  const defineAgain = () =>
    render(
      <QueryClientProvider client={new QueryClient()}>
        <DraftProvider projectId="p1" canApply>
          <ConceptDefineButton
            snapshot={prior}
            taken={['프리미엄 영화']}
            again={{ name: '프리미엄 영화', meaning: '대여료가 4.99인 영화' }}
          />
        </DraftProvider>
      </QueryClientProvider>,
    );
  const { unmount } = defineAgain();
  await user.click(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' }));
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  expect(await screen.findByLabelText('같은 뜻의 다른 말 (쉼표로 구분)')).toHaveValue(
    'station area, 역 근처',
  );
  await addToDraft(user);
  const [kept] = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(kept.term).toMatchObject({
    term: '프리미엄 영화',
    meaning: drafted.meaning,
    synonyms: ['station area', '역 근처'],
    i18n: { en: form },
    meaning_id: 'm1',
  });
  unmount();
  localStorage.clear();
  // Its other words changed: as the person wrote them.
  defineAgain();
  await user.click(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' }));
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  const words = await screen.findByLabelText('같은 뜻의 다른 말 (쉼표로 구분)');
  await user.clear(words);
  await user.type(words, '고급 영화');
  await addToDraft(user);
  const [edited] = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(edited.term.synonyms).toEqual(['고급 영화']);
});

// The window over one definition's whole life: what it keeps, what it lets go, what it asks
// (UI review 2026-11-25, U01-U10).

const near: KnowledgeSnapshot = {
  ...snapshot,
  individuals: [{ name: '역', synonyms: [] }],
  relation_types: [{ name: '근처', label: '근처', parameter: { name: 'v', unit: 'm' } }],
} as unknown as KnowledgeSnapshot;
const bare = { table: null, conditions: [], related_rows: [], unmapped: [] };
const outer = (unsaid: string[], name = '좋은 상권'): DefinitionDraft => ({
  name,
  meaning: `${name}은 ...`,
  structure: { ...bare, unmapped: [...unsaid] },
  refers: [],
  parent: null,
  mapped: false,
  undefined: unsaid,
});
const inner: DefinitionDraft = {
  name: '역세권',
  meaning: '역세권은 역에서 500m 안',
  structure: { ...bare, unmapped: ['역에서 500m 안'] },
  refers: [],
  parent: null,
  mapped: false,
};
type Saved = {
  kind: string;
  term?: { term: string; meaning: string; structure: DefinitionDraft['structure'] };
};
const saved = (): Saved[] =>
  JSON.parse(localStorage.getItem(draftKey('p1')) ?? '{"changes":[]}').changes;
const savedNames = () => saved().map((c) => c.term?.term ?? c.kind);

function defineOn(on: KnowledgeSnapshot = near, client = new QueryClient()) {
  return render(
    <QueryClientProvider client={client}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton snapshot={on} taken={[]} />
      </DraftProvider>
    </QueryClientProvider>,
  );
}

async function readSentence(user: ReturnType<typeof userEvent.setup>, sentence: string) {
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.type(screen.getByLabelText('정의 문장'), sentence);
  await user.click(screen.getByRole('button', { name: '정리하기' }));
}

async function defineBeneath(
  user: ReturnType<typeof userEvent.setup>,
  word: string,
  sentence: string,
) {
  await user.click(await screen.findByRole('button', { name: word }));
  const beneath = screen.getByRole('region', { name: `${word} 정의` });
  await user.type(within(beneath).getByLabelText(`${word} 정의 문장`), sentence);
  await user.click(within(beneath).getByRole('button', { name: '정리하기' }));
  return beneath;
}

test('U01: a concept defined beneath, then written out of the sentence, is not saved', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer(['역세권']))
    .mockResolvedValueOnce(inner)
    .mockResolvedValueOnce(outer([]));
  defineOn();
  await readSentence(user, '좋은 상권은 역세권');
  await defineBeneath(user, '역세권', inner.meaning);
  await screen.findByRole('button', { name: '역세권 빼기' });
  await user.click(screen.getByRole('button', { name: '다시 쓰기' }));
  await user.clear(await screen.findByLabelText('정의 문장'));
  await user.type(screen.getByLabelText('정의 문장'), '좋은 상권은 유동인구가 많은 곳');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  await screen.findByLabelText('좋은 상권의 정의');
  await addToDraft(user);
  expect(savedNames()).toEqual(['좋은 상권']);
});

test('U01: taking out a concept defined beneath takes the ones made under it too', async () => {
  const user = userEvent.setup();
  const mid: DefinitionDraft = { ...inner, undefined: ['역 주변'] };
  const leaf: DefinitionDraft = { ...inner, name: '역 주변', meaning: '역 주변은 ...' };
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer(['역세권']))
    .mockResolvedValueOnce(mid)
    .mockResolvedValueOnce(leaf);
  defineOn();
  await readSentence(user, '좋은 상권은 역세권');
  await defineBeneath(user, '역세권', 'mid sentence');
  await defineBeneath(user, '역 주변', 'leaf sentence');
  await screen.findByRole('button', { name: '역 주변 빼기' });
  await user.click(screen.getByRole('button', { name: '역세권 빼기' }));
  expect(screen.queryByRole('button', { name: '역 주변' })).toBeNull();
  // The focus stays on the word, now to be defined again.
  expect(screen.getByRole('button', { name: '역세권' })).toHaveFocus();
  await addToDraft(user);
  expect(savedNames()).toEqual(['좋은 상권']);
  expect(saved()[0].term!.structure.unmapped).toEqual(['역세권']);
});

test('U02: a reading cancelled beneath the picture makes nothing when it comes back', async () => {
  const user = userEvent.setup();
  let answer: (d: DefinitionDraft) => void = () => {};
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer(['역세권']))
    .mockImplementationOnce(() => new Promise((r) => (answer = r)));
  defineOn();
  await readSentence(user, '좋은 상권은 역세권');
  const beneath = await defineBeneath(user, '역세권', inner.meaning);
  await user.click(within(beneath).getByRole('button', { name: '취소' }));
  await act(async () => answer(inner));
  expect(screen.queryByRole('button', { name: '역세권 빼기' })).toBeNull();
  await addToDraft(user);
  expect(savedNames()).toEqual(['좋은 상권']);
});

test('U02, U08: a window closed while a concept beneath is read leaves nothing to the next', async () => {
  const user = userEvent.setup();
  let answer: (d: DefinitionDraft) => void = () => {};
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(outer(['역세권']))
    .mockImplementationOnce(() => new Promise((r) => (answer = r)))
    .mockResolvedValueOnce(outer([], '다른 개념'));
  defineOn();
  await readSentence(user, '좋은 상권은 역세권');
  await defineBeneath(user, '역세권', inner.meaning);
  await user.click(screen.getByRole('button', { name: '닫기' }));
  await user.click(screen.getByRole('button', { name: '버리고 닫기' }));
  await act(async () => answer(inner));
  await readSentence(user, '다른 개념은 무엇');
  await screen.findByLabelText('다른 개념의 정의');
  await addToDraft(user);
  expect(savedNames()).toEqual(['다른 개념']);
});

test('U08: closing with a reading to lose asks first; with none it closes at once', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  defineOn(snapshot);
  // Nothing read yet: closed at once.
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  await user.click(screen.getByRole('button', { name: '닫기' }));
  expect(screen.queryByLabelText('정의 문장')).toBeNull();
  await readSentence(user, drafted.meaning);
  await screen.findByLabelText('프리미엄 영화의 정의');
  // Escape (the dialog's cancel) and the X both ask; keeping goes on where it was.
  const dialog = screen.getByRole('dialog', { name: '개념 정의하기' });
  fireEvent(dialog, new Event('cancel', { cancelable: true }));
  const asked = screen.getByRole('group', { name: '정리한 정의를 버리고 닫을까요?' });
  expect(within(asked).getByRole('button', { name: '계속 정의하기' })).toHaveFocus();
  await user.click(within(asked).getByRole('button', { name: '계속 정의하기' }));
  expect(screen.getByLabelText('프리미엄 영화의 정의')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '닫기' }));
  await user.click(screen.getByRole('button', { name: '버리고 닫기' }));
  expect(screen.queryByLabelText('프리미엄 영화의 정의')).toBeNull();
  expect(savedNames()).toEqual([]);
});

test("U05: a word naming a draft's concept by its other word is used, not left unsaid", async () => {
  const user = userEvent.setup();
  const pending = {
    term: '우수 고객',
    meaning: 'm',
    synonyms: ['VIP'],
    refers: [],
    source: '',
    added_by: '',
    added_at: '2026-11-24T00:00:00Z',
    structure: { ...bare, table: 'db.film' },
  };
  localStorage.setItem(
    draftKey('p1'),
    JSON.stringify({ base: 3, changes: [{ kind: 'term.add', term: pending }] }),
  );
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(outer(['vip'], '골드'));
  defineOn();
  await readSentence(user, '골드는 vip 중 ...');
  expect(await screen.findByTitle('변경에 담긴 정의를 씁니다')).toHaveTextContent('vip');
  const tree = screen.getByLabelText('골드의 정의');
  expect(tree.querySelector('li[data-state="uses"]')).toHaveTextContent('우수 고객');
  expect(tree.querySelector('li[data-state="unknown"]')).toBeNull();
  await addToDraft(user);
  const mine = saved().at(-1)!.term!.structure;
  expect(mine.uses).toEqual(['우수 고객']);
  expect(mine.unmapped).toEqual([]);
});

const rated: DefinitionDraft = {
  ...outer([], '대작'),
  structure: {
    ...bare,
    table: 'db.film',
    conditions: [{ table: 'db.film', column: 'rating', op: '=', value: 'R' }],
  },
};

test('U06: a rename reads nothing again; what was read and confirmed stays its own', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(rated);
  const inferences = vi
    .spyOn(knowledgeApi, 'definitionInferences')
    .mockImplementation(async (_p, terms = []) => [
      { kind: 'kind_of', term: terms.at(-1)!.term, other: '장편 영화', why: [] },
    ]);
  defineOn();
  await readSentence(user, '대작은 ...');
  await user.click(
    await screen.findByRole('button', { name: '대작을(를) 장편 영화의 한 종류로 반영' }),
  );
  await user.type(screen.getByLabelText('이름'), ' 영화');
  // Sent under its own mark, never the name typed: no read per keystroke.
  expect(inferences).toHaveBeenCalledTimes(1);
  expect(inferences.mock.calls[0][1]!.at(-1)!.term).toBe('?');
  expect(screen.getByText('반영됨')).toBeInTheDocument();
  expect(screen.getByText(/대작 영화은\(는\) 장편 영화의 한 종류예요/)).toBeInTheDocument();
  await addToDraft(user);
  expect(saved().at(-1)!.term).toMatchObject({ term: '대작 영화' });
  expect(saved().at(-1)!.term!.structure.broader).toEqual(['장편 영화']);
});

test('U06: a contradiction stays while the name is typed; saving waits for it', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(rated);
  let calls = 0;
  vi.spyOn(knowledgeApi, 'definitionInferences').mockImplementation(async (_p, terms = []) => {
    // Any read after the first is slow: what is drawn meanwhile is what the window shows.
    if (++calls > 1) await new Promise((r) => setTimeout(r, 400));
    return [{ kind: 'contradiction', term: terms.at(-1)!.term, other: '', why: ['range|rating'] }];
  });
  defineOn();
  await readSentence(user, '대작은 ...');
  await screen.findByText(/정의가 서로 맞지 않아요/);
  await user.type(screen.getByLabelText('이름'), '2');
  expect(screen.getByText(/대작2의 정의가 서로 맞지 않아요/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
  expect(calls).toBe(1);
});

const nearBy = (value: number): DefinitionDraft => ({
  name: '역세권',
  meaning: `역 근처 ${value}m`,
  structure: {
    ...bare,
    relations: [{ relation: '근처', target_kind: 'individual', target: '역', value, op: '<=' }],
  },
  refers: [],
  parent: null,
  mapped: false,
  vocabulary: [
    {
      word: '근처',
      kind: 'relation',
      match: { kind: 'relation', id: '근처', label: '근처' },
      unit: 'm',
    },
    { word: '역', kind: 'individual', match: { kind: 'individual', id: '역', label: '역' } },
  ],
});

test('U06: a value typed is read once it settles; saving waits while read, and when it failed', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(nearBy(500));
  let fail = false;
  const inferences = vi.spyOn(knowledgeApi, 'definitionInferences').mockImplementation(async () => {
    if (fail) throw new Error('down');
    return [];
  });
  defineOn(near, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await readSentence(user, '역세권은 역 근처 500m');
  await waitFor(() => expect(screen.getByRole('button', { name: '변경에 담기' })).toBeEnabled());
  fail = true;
  const value = screen.getByRole('spinbutton');
  await user.clear(value);
  await user.type(value, '2000');
  // Not read yet as it is: no saving on what was read of 500.
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
  expect(await screen.findByRole('alert')).toHaveTextContent('정의가 서로 맞는지 보지 못했어요');
  expect(screen.getByRole('button', { name: '변경에 담기' })).toBeDisabled();
  // Read once it settled, not once per keystroke (one before, at most a couple since).
  expect(inferences.mock.calls.length).toBeLessThan(4);
  expect(inferences.mock.calls.at(-1)![1]!.at(-1)!.structure?.relations?.[0]?.value).toBe(2000);
  fail = false;
  await user.click(screen.getByRole('button', { name: '다시 보기' }));
  await addToDraft(user);
  expect(saved().at(-1)!.term!.structure.relations![0].value).toBe(2000);
});

test('U07: a sentence written again forgets the values typed for the one before', async () => {
  const user = userEvent.setup();
  vi.spyOn(knowledgeApi, 'draftDefinition')
    .mockResolvedValueOnce(nearBy(500))
    .mockResolvedValueOnce(nearBy(1000));
  defineOn();
  await readSentence(user, '역세권은 역 근처 500m');
  const value = await screen.findByRole('spinbutton');
  await user.clear(value);
  await user.type(value, '300');
  await user.selectOptions(screen.getByRole('combobox'), '>=');
  await user.click(screen.getByRole('button', { name: '다시 쓰기' }));
  await user.clear(await screen.findByLabelText('정의 문장'));
  await user.type(screen.getByLabelText('정의 문장'), '역세권은 역 근처 1km');
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  expect(await screen.findByRole('spinbutton')).toHaveValue(1000);
  await addToDraft(user);
  expect(saved().at(-1)!.term!.structure.relations![0]).toMatchObject({ value: 1000, op: '<=' });
});

test('U09: the focus stays on the sentence while it is read, then goes to the name; both said', async () => {
  const user = userEvent.setup();
  let answer: (d: DefinitionDraft) => void = () => {};
  vi.spyOn(knowledgeApi, 'draftDefinition').mockImplementation(
    () => new Promise((r) => (answer = r)),
  );
  defineOn(snapshot);
  await readSentence(user, drafted.meaning);
  const sentence = screen.getByLabelText('정의 문장');
  // Read only, never disabled: the focus does not fall to the page.
  expect(sentence).toHaveAttribute('readonly');
  expect(sentence).not.toBeDisabled();
  const status = screen.getByText('데이터에 맞춰 정리하고 있어요', { selector: '[role="status"]' });
  await act(async () => answer(drafted));
  expect(await screen.findByLabelText('이름')).toHaveFocus();
  // The same region, there from the start, says it is done.
  expect(status).toHaveTextContent('프리미엄 영화의 정의를 정리했어요');
});

test('U10: a name the draft holds is defined again in its place, said so, never twice', async () => {
  const user = userEvent.setup();
  const term = (name: string, meaning: string, uses: string[] = []) => ({
    term: name,
    meaning,
    synonyms: [],
    refers: [],
    source: '',
    added_by: '',
    added_at: '2026-11-24T00:00:00Z',
    structure: { ...bare, table: 'db.film', uses },
  });
  localStorage.setItem(
    draftKey('p1'),
    JSON.stringify({
      base: 3,
      changes: [
        { kind: 'term.add', term: term('VIP', 'first') },
        { kind: 'term.add', term: term('골드', 'gold', ['VIP']) },
      ],
    }),
  );
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue({
    ...outer([], 'vip'),
    meaning: 'second',
  });
  defineOn();
  await readSentence(user, 'vip는 ...');
  expect(
    await screen.findByText(
      '변경에 같은 이름의 정의가 담겨 있어요. 담으면 그 정의를 이 내용으로 바꿉니다.',
    ),
  ).toBeInTheDocument();
  await addToDraft(user);
  // In its place: still before the one made of it.
  expect(saved().map((c) => [c.term!.term, c.term!.meaning])).toEqual([
    ['vip', 'second'],
    ['골드', 'gold'],
  ]);
});

test('defined again, the one it replaces is read no more beside it (review N07)', async () => {
  const user = userEvent.setup();
  const kept = {
    term: '프리미엄 영화',
    meaning: '프리미엄 영화는 대여료가 4.99인 영화',
    synonyms: [],
    refers: [],
    source: 'person',
    added_by: 'a',
    added_at: '2026-11-24T00:00:00Z',
    structure: drafted.structure,
  };
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  const asked = vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([]);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton
          snapshot={{ ...snapshot, terms: [kept] } as unknown as KnowledgeSnapshot}
          taken={['프리미엄 영화']}
          again={{ name: '프리미엄 영화', meaning: kept.meaning }}
        />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' }));
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  await expect.poll(() => asked.mock.calls.length).toBeGreaterThan(0);
  expect(asked.mock.calls.at(-1)![2]).toEqual(['프리미엄 영화']);
});

test('defined again, an edit of the version it replaces is taken out of the draft (review M08)', async () => {
  const user = userEvent.setup();
  const kept = {
    term: '프리미엄 영화',
    meaning: '프리미엄 영화는 대여료가 4.99인 영화',
    synonyms: [],
    refers: [],
    source: 'person',
    added_by: 'a',
    added_at: '2026-11-24T00:00:00Z',
    structure: drafted.structure,
  };
  localStorage.setItem(
    draftKey('p1'),
    JSON.stringify({
      base: 3,
      changes: [{ kind: 'term.update', term: '프리미엄 영화', synonyms: ['고급'] }],
    }),
  );
  vi.spyOn(knowledgeApi, 'draftDefinition').mockResolvedValue(drafted);
  vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([]);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DraftProvider projectId="p1" canApply>
        <ConceptDefineButton
          snapshot={{ ...snapshot, terms: [kept] } as unknown as KnowledgeSnapshot}
          taken={['프리미엄 영화']}
          again={{ name: '프리미엄 영화', meaning: kept.meaning }}
        />
      </DraftProvider>
    </QueryClientProvider>,
  );
  await user.click(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' }));
  await user.click(screen.getByRole('button', { name: '정리하기' }));
  await screen.findByRole('button', { name: '변경에 담기' });
  await addToDraft(user);
  const changes = JSON.parse(localStorage.getItem(draftKey('p1'))!).changes;
  expect(changes.map((c: { kind: string }) => c.kind)).not.toContain('term.update');
});
