import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, expect, test, vi } from 'vitest';
import { ApiError } from '../../lib/api';
import type { KnowledgeSnapshot } from '../../lib/knowledge';
import { waitUntil } from '../../test-wait';
import { DefinitionsView } from './DefinitionsView';

const snapshot = {
  version: 3,
  tables: [
    {
      id: 'db.film',
      name: 'film',
      label: '영화',
      columns: [{ name: 'rental_rate', label: '대여 요금' }],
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

const premium = {
  term: '프리미엄 영화',
  meaning: '프리미엄 영화는 대여료가 4.99인 영화',
  synonyms: [],
  refers: [],
  structure: {
    table: 'db.film',
    conditions: [{ table: 'db.film', column: 'rental_rate', op: '=', value: '4.99' }],
    related_rows: [],
    unmapped: [],
  },
};

const shell = (node: ReactNode) => (
  <QueryClientProvider client={new QueryClient()}>{node}</QueryClientProvider>
);

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

test('with none defined, the way to define one comes first, with sentences to write like', async () => {
  const user = userEvent.setup();
  render(shell(<DefinitionsView projectId="p1" snapshot={snapshot} canEdit />));
  expect(screen.getByText('휴면 고객은 최근 90일 동안 주문이 없는 고객')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  expect(screen.getByRole('dialog', { name: '개념 정의하기' })).toBeInTheDocument();
  expect(screen.getByLabelText('정의 문장')).toBeInTheDocument();
});

test('each concept defined is drawn as its definition, to be defined again; a viewer only reads', () => {
  const defined = { ...snapshot, terms: [premium] } as unknown as KnowledgeSnapshot;
  const { unmount } = render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
  const tree = screen.getByLabelText('프리미엄 영화의 정의');
  expect(tree).toHaveTextContent('대여 요금 = 4.99');
  expect(screen.getByRole('button', { name: '프리미엄 영화 다시 정의' })).toBeInTheDocument();
  unmount();
  render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit={false} />));
  expect(screen.getByLabelText('프리미엄 영화의 정의')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /개념 정의|다시 정의/ })).toBeNull();
});

test('a definition in the draft is drawn among them, marked as not reviewed yet', () => {
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify({ base: 3, changes: [{ kind: 'term.add', term: premium }] }),
  );
  render(shell(<DefinitionsView projectId="p1" snapshot={snapshot} canEdit />));
  expect(screen.getByLabelText('프리미엄 영화의 정의')).toHaveTextContent('대여 요금 = 4.99');
  const list = screen.getByRole('navigation', { name: '정의한 개념' });
  expect(within(list).getByRole('button', { name: /프리미엄 영화/ })).toHaveTextContent('검토 전');
  expect(screen.queryByText(/아직 정의한 개념이 없어요/)).toBeNull();
});

test('the list stays beside the one picked: one drawn at a time, with what is inferred of it', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const { vi } = await import('vitest');
  const dormant = {
    ...premium,
    term: '고급 영화',
    meaning: '고급 영화는 대여료가 4.99인 영화',
  };
  const defined = { ...snapshot, terms: [premium, dormant] } as unknown as KnowledgeSnapshot;
  vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([
    { kind: 'same', term: '고급 영화', other: '프리미엄 영화', why: [] },
  ]);
  const user = userEvent.setup();
  render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
  // The newest first, drawn; the other only listed.
  expect(screen.getByLabelText('고급 영화의 정의')).toBeInTheDocument();
  expect(screen.queryByLabelText('프리미엄 영화의 정의')).toBeNull();
  const list = screen.getByRole('navigation', { name: '정의한 개념' });
  await user.click(within(list).getByRole('button', { name: /프리미엄 영화/ }));
  expect(screen.getByLabelText('프리미엄 영화의 정의')).toBeInTheDocument();
  expect(screen.queryByLabelText('고급 영화의 정의')).toBeNull();
  expect(await screen.findByRole('region', { name: '추론' })).toHaveTextContent(
    '고급 영화와(과) 프리미엄 영화는 같은 정의예요',
  );
});

test('what the engine reads of those kept is offered and a kind confirmed goes into the draft', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const { vi } = await import('vitest');
  const long = {
    ...premium,
    term: '장편 영화',
    meaning: '장편 영화는 상영 시간 120분 이상',
    structure: { ...premium.structure, conditions: [] },
  };
  const defined = { ...snapshot, terms: [premium, long] } as unknown as KnowledgeSnapshot;
  vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([
    { kind: 'kind_of', term: '프리미엄 영화', other: '장편 영화', why: [] },
  ]);
  const user = userEvent.setup();
  render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
  const said = await screen.findByRole('region', { name: '추론' });
  expect(said).toHaveTextContent('프리미엄 영화은(는) 장편 영화의 한 종류예요');
  await user.click(
    screen.getByRole('button', { name: '프리미엄 영화을(를) 장편 영화의 한 종류로 반영' }),
  );
  const [change] = JSON.parse(localStorage.getItem('knoria:draft:p1')!).changes;
  expect(change).toMatchObject({
    kind: 'term.add',
    term: { term: '프리미엄 영화', structure: { broader: ['장편 영화'] } },
  });
  expect(await screen.findByText('반영됨')).toBeInTheDocument();
});

test('a new project with no knowledge applied yet offers defining the first concept', async () => {
  const user = userEvent.setup();
  render(shell(<DefinitionsView projectId="p1" snapshot={null} canEdit />));
  expect(screen.getByText('휴면 고객은 최근 90일 동안 주문이 없는 고객')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '개념 정의' }));
  expect(screen.getByLabelText('정의 문장')).toBeInTheDocument();
});

test('the knowledge still read is loading; a read that failed is said, with a way to read again', async () => {
  const user = userEvent.setup();
  const { unmount } = render(
    shell(<DefinitionsView projectId="p1" snapshot={undefined} canEdit />),
  );
  expect(screen.queryByRole('button', { name: '개념 정의' })).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  unmount();
  const retry = vi.fn();
  render(
    shell(
      <DefinitionsView
        projectId="p1"
        snapshot={undefined}
        error={new ApiError(500, '서버 오류')}
        onRetry={retry}
        canEdit
      />,
    ),
  );
  expect(screen.getByRole('alert')).toHaveTextContent('불러오지 못했습니다');
  expect(screen.queryByRole('button', { name: '개념 정의' })).toBeNull();
  await user.click(screen.getByRole('button', { name: '다시 시도' }));
  expect(retry).toHaveBeenCalled();
});

test('a kind confirmed of a concept defined again in the draft keeps the new definition, in its place', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const kept = {
    ...premium,
    term: '역세권',
    meaning: 'old definition',
    structure: {
      ...premium.structure,
      conditions: [{ table: 'db.film', column: 'rental_rate', op: '=', value: '0.99' }],
    },
  };
  const broad = { ...premium, term: '좋은 지역', meaning: '좋은 지역' };
  const again = {
    ...kept,
    meaning: 'new definition',
    structure: {
      ...kept.structure,
      conditions: [{ table: 'db.film', column: 'rental_rate', op: '=', value: '4.99' }],
    },
  };
  const other = { kind: 'term.remove', term: '다른 것' };
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify({ base: 3, changes: [{ kind: 'term.add', term: again }, other] }),
  );
  vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([
    { kind: 'kind_of', term: '역세권', other: '좋은 지역', why: [] },
  ]);
  const user = userEvent.setup();
  const defined = { ...snapshot, terms: [kept, broad] } as unknown as KnowledgeSnapshot;
  render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
  await user.click(
    await screen.findByRole('button', { name: '역세권을(를) 좋은 지역의 한 종류로 반영' }),
  );
  const { changes } = JSON.parse(localStorage.getItem('knoria:draft:p1')!);
  // One version of it, where it was: the one defined again, now a kind of the other too.
  expect(changes).toHaveLength(2);
  expect(changes[1]).toEqual(other);
  expect(changes[0]).toMatchObject({
    kind: 'term.add',
    term: {
      term: '역세권',
      meaning: 'new definition',
      structure: { conditions: [{ value: '4.99' }], broader: ['좋은 지역'] },
    },
  });
});

test('what the engine reads is read with the draft in place: a kind of the old definition is not offered', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const { vi } = await import('vitest');
  const at = (name: string, value: string) => ({
    ...premium,
    term: name,
    meaning: name,
    structure: {
      ...premium.structure,
      conditions: [{ table: 'db.film', column: 'rental_rate', op: '>=', value }],
    },
  });
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify({ base: 3, changes: [{ kind: 'term.add', term: at('VIP', '0') }] }),
  );
  const asked = vi
    .spyOn(knowledgeApi, 'definitionInferences')
    .mockImplementation(async (_, drafted = []) =>
      drafted.some((t) => t.term === 'VIP' && t.structure?.conditions[0]?.value === '0')
        ? [{ kind: 'kind_of', term: '우수 고객', other: 'VIP', why: [] }]
        : [{ kind: 'kind_of', term: 'VIP', other: '우수 고객', why: [] }],
    );
  const defined = { ...snapshot, terms: [at('VIP', '10'), at('우수 고객', '5')] };
  render(
    shell(
      <DefinitionsView projectId="p1" snapshot={defined as unknown as KnowledgeSnapshot} canEdit />,
    ),
  );
  // Review R03: VIP is 0 or more in the draft: the other way round, never the old offer.
  const list = screen.getByRole('navigation', { name: '정의한 개념' });
  await userEvent.setup().click(within(list).getByRole('button', { name: /우수 고객/ }));
  expect(
    await screen.findByRole('button', { name: '우수 고객을(를) VIP의 한 종류로 반영' }),
  ).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'VIP을(를) 우수 고객의 한 종류로 반영' })).toBeNull();
  expect(asked.mock.calls.at(-1)![1]!.map((t) => t.term)).toEqual(['VIP']);
});

test('U10: a name defined twice in the draft, or again in another case, is listed once, its latest', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const asked = vi.spyOn(knowledgeApi, 'definitionInferences').mockResolvedValue([]);
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
  const as = (term: string, meaning: string) => ({ ...premium, term, meaning });
  localStorage.setItem(
    'knoria:draft:p1',
    JSON.stringify({
      base: 3,
      changes: [
        { kind: 'term.add', term: as('VIP', 'first') },
        { kind: 'term.add', term: as('vip', 'second') },
      ],
    }),
  );
  const defined = { ...snapshot, terms: [as('Vip', 'kept')] } as unknown as KnowledgeSnapshot;
  render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
  const list = screen.getByRole('navigation', { name: '정의한 개념' });
  const items = within(list).getAllByRole('button', { name: /vip/i });
  expect(items).toHaveLength(1);
  expect(items[0]).toHaveTextContent('second');
  expect(errors.mock.calls.some((c) => String(c[0]).includes('same key'))).toBe(false);
  await waitUntil(() => expect(asked).toHaveBeenCalled());
  expect(asked.mock.calls.at(-1)![1]!.map((t) => t.meaning)).toEqual(['second']);
});

test('U09: on a narrow window the focus goes to the one picked, and back to it in the list', async () => {
  const user = userEvent.setup();
  const narrow = vi.fn(() => ({ matches: true }) as MediaQueryList);
  vi.stubGlobal('matchMedia', narrow);
  try {
    const other = { ...premium, term: '고급 영화', meaning: '고급' };
    const defined = { ...snapshot, terms: [premium, other] } as unknown as KnowledgeSnapshot;
    render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
    const list = screen.getByRole('navigation', { name: '정의한 개념' });
    await user.click(within(list).getByRole('button', { name: /프리미엄 영화/ }));
    expect(screen.getByRole('heading', { name: '프리미엄 영화' })).toHaveFocus();
    await user.click(screen.getByRole('button', { name: '정의한 개념' }));
    expect(within(list).getByRole('button', { name: /프리미엄 영화/ })).toHaveFocus();
  } finally {
    vi.unstubAllGlobals();
  }
});

test('U14: an export is one at a time, says a failure, and lets its file go only later', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const user = userEvent.setup();
  let answer: (text: string) => void = () => {};
  const exported = vi
    .spyOn(knowledgeApi, 'exportDefinitions')
    .mockImplementationOnce(() => new Promise((r) => (answer = r)))
    .mockRejectedValueOnce(new Error('down'));
  const made = vi.fn(() => 'blob:x');
  const revoked = vi.fn();
  const was = { made: URL.createObjectURL, revoked: URL.revokeObjectURL };
  URL.createObjectURL = made;
  URL.revokeObjectURL = revoked;
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  try {
    const defined = { ...snapshot, terms: [premium] } as unknown as KnowledgeSnapshot;
    render(shell(<DefinitionsView projectId="p1" snapshot={defined} canEdit />));
    const owl = screen.getByRole('button', { name: /^OWL/ });
    await user.click(owl);
    await user.click(owl);
    await user.click(screen.getByRole('button', { name: /SHACL 규칙/ }));
    expect(exported).toHaveBeenCalledTimes(1);
    expect(owl).toHaveAttribute('aria-busy', 'true');
    await act(async () => answer('@prefix : <x> .'));
    expect(clicked).toHaveBeenCalledTimes(1);
    expect(revoked).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: /SHACL 규칙/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('내려받지 못했어요');
  } finally {
    URL.createObjectURL = was.made;
    URL.revokeObjectURL = was.revoked;
  }
});

test('the whole ontology and its quality shapes are offered even before a concept is defined', async () => {
  const { knowledgeApi } = await import('../../lib/knowledge');
  const user = userEvent.setup();
  const exported = vi.spyOn(knowledgeApi, 'exportDefinitions').mockResolvedValue('@prefix : <x> .');
  const was = { made: URL.createObjectURL, revoked: URL.revokeObjectURL };
  URL.createObjectURL = vi.fn(() => 'blob:x');
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  try {
    render(shell(<DefinitionsView projectId="p1" snapshot={snapshot} canEdit />));
    expect(screen.queryByRole('button', { name: /^OWL/ })).toBeNull();
    await user.click(screen.getByRole('button', { name: /전체 온톨로지/ }));
    expect(exported).toHaveBeenCalledWith('p1', 'ontology');
    expect(screen.getByRole('button', { name: /품질 검사 모양/ })).toBeVisible();
  } finally {
    URL.createObjectURL = was.made;
    URL.revokeObjectURL = was.revoked;
  }
});
