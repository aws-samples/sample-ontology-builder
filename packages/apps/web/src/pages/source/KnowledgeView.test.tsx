import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, vi } from 'vitest';
import type { ColumnKnowledge, KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import { KnowledgeView, useKnowledge } from './KnowledgeView';
import { TableDetail } from './TableDetail';
import { sideKnowledge, knowledgePage } from '../../test-knowledge';
import type { AnalysisRun } from '../../lib/analyses';
import { keys } from '../../lib/query-keys';
import { DraftProvider } from './DraftContext';
import { draftKey } from './knowledge-draft';
import i18n from '../../i18n';

function column(name: string, label: string, role: ColumnKnowledge['role']): ColumnKnowledge {
  return {
    name,
    type: 'string',
    label,
    description: '',
    role,
    synonyms: [],
    unit: null,
    partition_key: false,
    code_domain: null,
    values: [],
    excludes_rows_when: null,
    excluded_rows: null,
  };
}

function table(
  id: string,
  label: string,
  role: TableKnowledge['role'],
  columns: ColumnKnowledge[],
) {
  const [database, name] = id.split('.');
  return {
    id,
    source_id: 's1',
    database,
    name,
    label,
    description: '',
    role,
    grain: '',
    temporal_partition_keys: [],
    latest_partition: {},
    rows: 100,
    columns,
    key_columns: [],
    key_verified: false,
  } satisfies TableKnowledge;
}

const sales = table('dw.sales', '매출내역', 'event', [
  column('amount', '결제금액', 'measure'),
  column('country_cd', '국가코드', 'code'),
  { ...column('free_yn', '무료여부', 'code'), proposed_exclusion: 'Y', excluded_rows: 40 },
]);
const country = table('meta.country', '국가', 'dimension', [column('cd', '국가2자리', 'code')]);
const metric = {
  id: 'dw.sales:revenue',
  name: 'revenue',
  label: '매출',
  description: '',
  synonyms: [],
  table: 'dw.sales',
  aggregation: 'sum' as const,
  target_column: 'amount',
  filters: [],
  time_column: null,
  unknowns: [],
  status: 'valid' as const,
  problems: [],
  proposed: null,
};

test('an existing denominator warning is visible even when its historical status is valid', () => {
  const warning = '분모 지표가 없습니다: dw.sales.payers';
  const warned = {
    ...snapshot,
    metrics: [
      {
        ...metric,
        divide_by: 'dw.sales.payers',
        problems: [`knowledge.missing_denominator: ${warning}`],
      },
    ],
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TableDetail
        table={sales}
        snapshot={warned}
        tables={new Map([[sales.id, sales]])}
        tab="metrics"
        item={metric.id}
        drilled={false}
        onFocus={() => {}}
        onDrill={() => {}}
      />
    </QueryClientProvider>,
  );
  expect(screen.getByText(warning)).toBeInTheDocument();
  expect(screen.queryByText(/knowledge.missing_denominator/)).toBeNull();
});
const snapshot: KnowledgeSnapshot = {
  project_id: 'p1',
  version: 4,
  created_at: '2026-09-24T00:00:00Z',
  tables: [sales, country],
  joins: [
    {
      id: 'j1',
      child_table: 'dw.sales',
      parent_table: 'meta.country',
      pairs: [['country_cd', 'cd']],
      parent_conditions: [],
      cardinality: 'N:1',
      inner_safe: true,
      coverage: 1,
    },
  ],
  code_domains: [],
  metrics: [metric],
  concepts: [
    {
      name: 'country',
      label: '국가',
      synonyms: ['나라'],
      identifiers: ['dw.sales.country_cd', 'meta.country.cd'],
      bindings: [
        {
          table: 'meta.country',
          columns: ['cd'],
          identity: true,
          join: null,
          coverage: null,
          aligned: true,
        },
        {
          table: 'dw.sales',
          columns: ['country_cd'],
          identity: false,
          join: 'j1',
          coverage: 1,
          aligned: true,
        },
      ],
      key_size: 1,
      problems: [],
    },
  ],
  terms: [
    {
      term: '하늘별',
      meaning: '카오스 제로 나이트메어',
      refers: [{ table: 'dw.sales', column: 'country_cd', values: ['KR'] }],
      synonyms: [],
      source: 'conversation',
      added_by: 'u1',
      added_at: '2026-09-24T00:00:00Z',
    },
  ],
};

afterEach(() => vi.unstubAllGlobals());

test('approved document concepts and relations render with no database tables', async () => {
  renderView('graph', {
    ...snapshot,
    tables: [],
    joins: [],
    metrics: [],
    terms: [],
    concepts: [
      {
        name: 'team',
        label: '운영팀',
        synonyms: [],
        identifiers: [],
        bindings: [],
        source: 'document:d',
        key_size: 0,
        problems: [],
      },
      {
        name: 'game',
        label: '게임',
        synonyms: [],
        identifiers: [],
        bindings: [],
        source: 'collection:i',
        key_size: 0,
        problems: [],
      },
    ],
    relation_types: [
      {
        name: 'operates',
        label: '운영한다',
        description: '',
        domain: 'team',
        range: 'game',
        source: 'document:d',
      },
    ],
  } as KnowledgeSnapshot);
  expect(await screen.findByRole('button', { name: '개념 운영팀' })).toBeVisible();
  expect(screen.getByRole('button', { name: '개념 게임' })).toBeVisible();
  expect(screen.queryByText(/테이블은 아직 지식에 적용/)).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: '개념 운영팀' }));
  expect(await screen.findByText(/자료에서 정의한 개념/)).toBeVisible();
});

function renderView(
  mode: 'graph' | 'tables' = 'tables',
  shown: KnowledgeSnapshot = snapshot,
  withDraft = false,
) {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        sideKnowledge(url) ??
        (url.split('?')[0].endsWith('/documents')
          ? Response.json({ documents: [] })
          : (url.endsWith('/knowledge/pages') ? knowledgePage : Response.json)({
              version: { version: 4, applied: 'approved', created_at: '2026-09-24T00:00:00Z' },
              snapshot: shown,
            })),
    ),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      {withDraft ? (
        <DraftProvider projectId="p1" canApply>
          <KnowledgeView projectId="p1" mode={mode} />
        </DraftProvider>
      ) : (
        <KnowledgeView projectId="p1" mode={mode} />
      )}
    </QueryClientProvider>,
  );
}

test('a document concept can add its first manual mapping after database tables arrive', async () => {
  const user = userEvent.setup();
  renderView(
    'graph',
    {
      ...snapshot,
      concepts: [
        {
          name: 'team',
          label: '운영팀',
          synonyms: [],
          identifiers: [],
          bindings: [],
          source: 'document:d',
          key_size: 0,
          problems: [],
        },
      ],
    },
    true,
  );
  await user.click(await screen.findByRole('button', { name: '개념 운영팀' }));
  await user.click(within(inspector()).getByRole('tab', { name: /테이블/ }));
  await user.click(screen.getByRole('button', { name: '식별 컬럼 잇기' }));
  const dialog = screen.getByRole('dialog', { name: '운영팀 · 식별 컬럼 잇기' });
  await user.selectOptions(within(dialog).getByRole('combobox'), 'dw.sales');
  await user.click(within(dialog).getAllByRole('checkbox')[0]);
  await user.click(within(dialog).getByRole('button', { name: '변경에 담기' }));
  const draft = JSON.parse(localStorage.getItem(draftKey('p1'))!);
  expect(draft.changes).toContainEqual({
    kind: 'concept.bind',
    concept: 'team',
    table: 'dw.sales',
    columns: [snapshot.tables.find((table) => table.id === 'dw.sales')!.columns[0].name],
  });
  localStorage.removeItem(draftKey('p1'));
});

const inspector = () => screen.getByRole('complementary', { name: '선택한 항목' });

test('a concept a person defined has one name, wherever its knowledge is read', async () => {
  renderView('graph');
  await userEvent.click(await screen.findByRole('button', { name: '개념 국가' }));
  const named = within(inspector()).getByRole('heading', { name: '정의한 개념' });
  expect(within(named.parentElement!).getByRole('button', { name: '#하늘별' })).toBeInTheDocument();
});

test('the legend says what a circle means and leaves the count to the row above the map', async () => {
  renderView('graph');
  expect(await screen.findByRole('button', { name: /^개념 \d+$/ })).toBeInTheDocument();
  const legend = screen.getByRole('region', { name: '그래프 읽는 법' });
  expect(within(legend).getByText('개념')).toBeInTheDocument();
  expect(within(legend).queryByText(/^개념 \d/)).toBeNull();
});

test('the counts open what they count: defined concepts among the concepts, and changes to review', async () => {
  const user = userEvent.setup();
  renderView('graph');
  // A concept a person defined is one of the concepts, listed under them.
  await user.click(await screen.findByRole('button', { name: /^개념 \d+/ }));
  expect(within(inspector()).getByText('정의한 개념')).toBeInTheDocument();
  expect(within(inspector()).getByText('카오스 제로 나이트메어')).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: '검토할 변경 제안 1' }));
  await user.click(within(inspector()).getByRole('button', { name: '넓은 검토 화면에서 확인' }));
  const review = screen.getByRole('dialog', { name: '지식 변경 검토' });
  expect(within(review).getByText('무료여부 = Y 인 행 빼기')).toBeInTheDocument();

  // Inspecting the source keeps the review and the underlying knowledge view in place.
  await user.click(within(review).getByText('무료여부 = Y 인 행 빼기'));
  const details = screen.getByRole('dialog', { name: '지식 상세' });
  expect(within(details).getByRole('tab', { name: /컬럼/ })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  await user.click(within(details).getByRole('button', { name: '검토로 돌아가기' }));
  expect(screen.queryByRole('dialog', { name: '지식 상세' })).not.toBeInTheDocument();
  expect(screen.getByRole('dialog', { name: '지식 변경 검토' })).toBe(review);
  expect(within(review).getByText('무료여부 = Y 인 행 빼기')).toBeInTheDocument();
  await user.click(within(review).getByRole('button', { name: '닫기' }));
  expect(
    within(inspector()).getByRole('heading', { name: /검토할 변경 제안/ }),
  ).toBeInTheDocument();
});

test('a measured no-value marker waits for a person: confirmed or declined as a column edit', async () => {
  const user = userEvent.setup();
  const marked = {
    ...sales,
    columns: [
      ...sales.columns.filter((c) => c.name !== 'free_yn'),
      {
        ...column('memo_cd', '메모코드', 'code'),
        proposed_no_value_marker: '_',
        proposed_no_value_share: 0.25,
      },
    ],
  };
  renderView('tables', { ...snapshot, tables: [marked, country] });
  await user.click(await screen.findByRole('button', { name: '검토할 변경 제안 1' }));
  await user.click(within(inspector()).getByRole('button', { name: '넓은 검토 화면에서 확인' }));
  const review = screen.getByRole('dialog', { name: '지식 변경 검토' });
  const item = within(review).getByText('메모코드의 "_"는 값 없음').closest('li')!;
  expect(within(item as HTMLElement).getByText('표본 값의 25%')).toBeInTheDocument();
  expect(within(item as HTMLElement).getByRole('button', { name: /^확인$/ })).toBeInTheDocument();
  expect(within(item as HTMLElement).getByRole('button', { name: /거절/ })).toBeInTheDocument();
});

test('a column left out of every count is picked from its values; with none seen, typed and why', async () => {
  const user = userEvent.setup();
  const seen = {
    ...sales,
    columns: [
      ...sales.columns.filter((c) => c.name !== 'country_cd'),
      { ...column('country_cd', '국가코드', 'code'), values: ['KR', 'JP', 'TEST'] },
    ],
  };
  renderView('tables', { ...snapshot, tables: [seen, country] });
  await user.click(await screen.findByRole('button', { name: '매출내역 · 사건' }));
  await user.click(within(inspector()).getByRole('tab', { name: /컬럼/ }));
  await user.click(within(inspector()).getAllByRole('button', { name: /국가코드/ })[0]);
  await user.click(within(inspector()).getByRole('button', { name: 'country_cd 편집' }));
  const dialog = screen.getByRole('dialog');
  const leave = within(dialog).getByRole('switch', { name: '이 값인 행은 모든 집계에서 빼기' });
  expect(leave).not.toBeChecked();
  expect(within(dialog).queryByRole('textbox', { name: '뺄 값' })).not.toBeInTheDocument();
  await user.click(leave);
  const values = within(dialog).getByRole('group', { name: '뺄 값' });
  expect(
    within(values)
      .getAllByRole('radio')
      .map((r) => r.getAttribute('value')),
  ).toEqual(['KR', 'JP', 'TEST']);
  await user.click(within(values).getByRole('radio', { name: 'TEST' }));
  expect(values).toHaveTextContent('"TEST"인 행이 이 테이블의 모든 지표와 질문에서 빠집니다.');
  // Off again, nothing is left out.
  await user.click(leave);
  expect(within(dialog).queryByRole('group', { name: '뺄 값' })).not.toBeInTheDocument();
  await user.click(leave);
  expect(
    within(within(dialog).getByRole('group', { name: '뺄 값' })).getByRole('radio', {
      name: 'TEST',
    }),
  ).not.toBeChecked();
  await user.click(within(dialog).getByRole('button', { name: '취소' }));

  // A column whose values the analysis did not see: typed, with the reason said.
  await user.click(within(inspector()).getAllByRole('button', { name: /결제금액/ })[0]);
  await user.click(within(inspector()).getByRole('button', { name: 'amount 편집' }));
  const typed = screen.getByRole('dialog');
  await user.click(within(typed).getByRole('switch', { name: '이 값인 행은 모든 집계에서 빼기' }));
  expect(typed).toHaveTextContent('분석이 이 컬럼에서 본 값이 없어');
  expect(within(typed).getByRole('textbox', { name: '뺄 값' })).toBeInTheDocument();
});

test("a table's no-value proposals are one line, opened to confirm some and decline the rest", async () => {
  const user = userEvent.setup();
  const marked = {
    ...sales,
    columns: [
      ...sales.columns.filter((c) => c.name !== 'free_yn'),
      ...['a', 'b', 'c', 'd'].map((n, i) => ({
        ...column(`${n}_cd`, `${n.toUpperCase()}코드`, 'code'),
        proposed_no_value_marker: '-',
        proposed_no_value_share: 0.1 + i / 10,
      })),
    ],
  };
  renderView('tables', { ...snapshot, tables: [marked, country] });
  await user.click(await screen.findByRole('button', { name: '매출내역 · 사건' }));
  const facts = inspector();
  const summary = within(facts).getByRole('button', { name: /4개 컬럼/ });
  expect(summary).toHaveAttribute('aria-expanded', 'false');
  expect(within(facts).queryByRole('checkbox')).not.toBeInTheDocument();
  await user.click(summary);
  const boxes = within(facts).getAllByRole('checkbox');
  expect(boxes).toHaveLength(4);
  await user.click(boxes[3]);
  await user.click(within(facts).getByRole('button', { name: '선택한 3개 확인' }));
  expect(within(facts).getAllByText('변경에 담김')).toHaveLength(3);
  await user.click(boxes[3]);
  await user.click(within(facts).getByRole('button', { name: '선택한 1개 거절' }));
  expect(within(facts).getAllByText('변경에 담김')).toHaveLength(4);
  expect(screen.getByText('변경 4개')).toBeInTheDocument();
});

test('whom an exclusion is about, as the analysis proposed it, waits to be confirmed', async () => {
  const user = userEvent.setup();
  const scoped = {
    ...sales,
    columns: [
      ...sales.columns.filter((c) => c.name !== 'free_yn'),
      {
        ...column('mark_cd', '표시코드', 'code'),
        excludes_rows_when: 'X',
        proposed_exclusion_scope: 'row' as const,
        proposed_exclusion_scope_reason: '행마다 바뀌는 상태',
      },
      {
        ...column('held_cd', '보류코드', 'code'),
        proposed_exclusion: 'Z',
        proposed_exclusion_scope: 'entity' as const,
        proposed_exclusion_scope_reason: '대상에 붙은 표시',
      },
    ],
  };
  renderView('tables', { ...snapshot, tables: [scoped, country] });
  await user.click(await screen.findByRole('button', { name: '검토할 변경 제안 2' }));
  await user.click(within(inspector()).getByRole('button', { name: '넓은 검토 화면에서 확인' }));
  const review = screen.getByRole('dialog', { name: '지식 변경 검토' });
  await user.click(within(review).getByRole('button', { name: '표시코드 검토' }));
  const rule = within(review)
    .getByText('표시코드 = X: 이 행에 대한 규칙 (이 테이블의 해당 행만 뺌)')
    .closest('li') as HTMLElement;
  expect(within(rule).getByText(/근거: 행마다 바뀌는 상태/)).toBeInTheDocument();
  expect(within(rule).getByRole('button', { name: /^확인$/ })).toBeInTheDocument();
  expect(within(rule).getByRole('button', { name: /다르게: 대상 전체/ })).toBeInTheDocument();
  // A held-back exclusion says whom it would be about, applied with it.
  await user.click(within(review).getByRole('button', { name: '보류코드 검토' }));
  const held = within(review).getByText('보류코드 = Z 인 행 빼기').closest('li') as HTMLElement;
  expect(within(held).getByText(/분석이 본 범위: 대상 전체/)).toBeInTheDocument();
});

test('a confirmed scope is changed in place, to the other scope, with what each one means', async () => {
  const user = userEvent.setup();
  const scoped = {
    ...sales,
    columns: [
      ...sales.columns.filter((c) => c.name !== 'free_yn'),
      {
        ...column('mark_cd', '표시코드', 'code'),
        excludes_rows_when: 'X',
        exclusion_scope: 'entity' as const,
      },
      {
        ...column('held_cd', '보류코드', 'code'),
        excludes_rows_when: 'Z',
        exclusion_scope: 'row' as const,
      },
    ],
  };
  renderView('tables', { ...snapshot, tables: [scoped, country] });
  await user.click(await screen.findByRole('button', { name: '매출내역 · 사건' }));
  const facts = inspector();
  expect(
    within(facts).getByText(
      '대상 전체: 그 대상을 가리키는 다른 테이블의 행도 뺍니다. 이 행만: 이 테이블의 해당 행만 뺍니다.',
    ),
  ).toBeInTheDocument();
  const toRow = within(facts).getByRole('button', { name: '이 행만으로 바꾸기' });
  const toEntity = within(facts).getByRole('button', { name: '대상 전체로 바꾸기' });
  expect(toRow.closest('.exclusion')).toHaveTextContent('표시코드 = X');
  expect(toEntity.closest('.exclusion')).toHaveTextContent('보류코드 = Z');
  // Each drafts the rule again with the other scope, for the review and apply as today.
  await user.click(toRow);
  await user.click(toEntity);
  expect(within(facts).getAllByRole('button', { name: '변경에 담김' })).toHaveLength(2);
  expect(screen.getByText('변경 2개')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: /^검토하고 / }));
  expect(
    screen.getByText(/mark_cd = X인 행을 모든 집계에서 뺌 \(이 행에 대한 규칙/),
  ).toBeInTheDocument();
  expect(
    screen.getByText(/held_cd = Z인 행을 모든 집계에서 뺌 \(대상 전체에 대한 규칙/),
  ).toBeInTheDocument();
});

test('a card opens its table, a second click drills into its columns and their joins', async () => {
  const user = userEvent.setup();
  renderView();
  const card = await screen.findByRole('button', { name: '매출내역 · 사건' });
  await user.click(card);
  expect(within(inspector()).getByRole('heading', { name: '매출내역' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '국가코드 country_cd' })).not.toBeInTheDocument();

  await user.click(card);
  const map = screen.getByRole('group', { name: '매출내역의 컬럼과 연결' });
  expect(within(map).getByRole('button', { name: '결제금액 amount' })).toBeInTheDocument();
  // The neighbour shows the column it is joined on.
  expect(within(map).getByRole('button', { name: '국가2자리 cd' })).toBeInTheDocument();

  // A column on the map opens it on the right, with where it leads.
  await user.click(within(map).getByRole('button', { name: '국가코드 country_cd' }));
  expect(within(inspector()).getByText('이 컬럼으로 이어지는 표')).toBeInTheDocument();

  // The neighbour's name drills into it; the crumb goes back to the whole map.
  await user.click(within(map).getByRole('button', { name: '국가 펼쳐 보기' }));
  expect(screen.getByRole('group', { name: '국가의 컬럼과 연결' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '전체 지도' }));
  expect(
    screen.getByRole('group', { name: '테이블 지도: 테이블과 측정된 조인' }),
  ).toBeInTheDocument();
});

test('the knowledge graph opens a concept, then where it lives, then a table of it', async () => {
  const user = userEvent.setup();
  renderView('graph');
  const country = await screen.findByRole('button', { name: '개념 국가' });
  await user.click(country);
  expect(within(inspector()).getByRole('heading', { name: '국가' })).toBeInTheDocument();
  // What tells one from another: the column by the names people see, and what it means.
  expect(within(inspector()).getByText('식별 컬럼').parentElement).toHaveTextContent('국가 · cd');
  expect(
    within(inspector()).getByText('이 값이 같으면 어느 테이블에서든 같은 국가입니다.'),
  ).toBeInTheDocument();
  expect(inspector()).not.toHaveTextContent(/IRI|entity\//);

  await user.click(country);
  const map = screen.getByRole('group', { name: '국가: 있는 테이블과 컬럼' });
  expect(within(map).getByRole('button', { name: '국가코드 country_cd' })).toBeInTheDocument();
  expect(within(map).getByRole('button', { name: '국가2자리 cd' })).toBeInTheDocument();

  await user.click(within(map).getByRole('button', { name: '매출내역 펼쳐 보기' }));
  expect(screen.getByRole('group', { name: '매출내역의 컬럼과 연결' })).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: '지식 그래프' }));
  expect(screen.getByRole('group', { name: '지식 그래프: 개념과 그 관계' })).toBeInTheDocument();
});

test('an earlier version is looked back at, read only, and the current one is a click away', async () => {
  const user = userEvent.setup();
  const v = (version: number, tables: number) => ({
    version,
    applied: 'automatic',
    created_at: '2026-09-24T00:00:00Z',
    tables,
    joins: 1,
    metrics: 1,
    valid_metrics: 1,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.split('?')[0].endsWith('/documents')) return Response.json({ documents: [] });
      if (url.endsWith('/knowledge/changes')) return Response.json({ changes: [] });
      if (url.endsWith('/knowledge/versions'))
        return Response.json({
          versions: [{ ...v(5, 3), status: 'candidate' }, v(4, 2), v(3, 1)],
        });
      if (url.endsWith('/knowledge/pages?version=3')) {
        return knowledgePage({
          version: v(3, 1),
          snapshot: { ...snapshot, version: 3, tables: [sales], joins: [], terms: [] },
        });
      }
      return knowledgePage({ version: v(4, 2), snapshot });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <KnowledgeView projectId="p1" mode="tables" canEdit />
    </QueryClientProvider>,
  );
  expect(await screen.findByRole('button', { name: '테이블 2' })).toBeInTheDocument();
  const picker = await screen.findByRole('button', { name: /^버전 고르기/ });
  await user.click(picker);
  await screen.findByRole('button', { name: /^지식 v3/ });
  // A candidate an operator evaluates is listed as one, beside the current version.
  expect(screen.getByRole('button', { name: /^지식 v5 · 후보/ })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /^지식 v4 · 지금/ })).toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: /^지식 v3/ }));
  expect(await screen.findByRole('button', { name: '테이블 1' })).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('지식 v3을 보고 있습니다');
  // Nothing of an earlier version is edited.
  await user.click(screen.getByRole('button', { name: '테이블 1' }));
  await user.click(within(inspector()).getAllByRole('button', { name: /매출내역/ })[0]);
  expect(within(inspector()).getByRole('heading', { name: /매출내역/ })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: '매출내역 편집' })).toBeNull();

  await user.click(screen.getByRole('button', { name: '지금 버전으로' }));
  expect(await screen.findByRole('button', { name: '테이블 2' })).toBeInTheDocument();
  expect(screen.queryByRole('status')).toBeNull();
  await user.click(screen.getByRole('button', { name: '테이블 2' }));
  await user.click(within(inspector()).getAllByRole('button', { name: /매출내역/ })[0]);
  expect(screen.getByRole('button', { name: '매출내역 편집' })).toBeInTheDocument();
});

test('a candidate picked opens with what applying it changes, and the note says questions keep the current one', async () => {
  const user = userEvent.setup();
  const v = (version: number, tables: number) => ({
    version,
    applied: 'automatic',
    created_at: '2026-10-12T00:00:00Z',
    tables,
    joins: 1,
    metrics: 1,
    valid_metrics: 1,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const side = sideKnowledge(url);
      if (side) return side;
      if (url.endsWith('/documents')) return Response.json({ documents: [] });
      if (url.endsWith('/knowledge/changes')) return Response.json({ changes: [] });
      if (url.endsWith('/knowledge/versions'))
        return Response.json({ versions: [{ ...v(5, 1), status: 'candidate' }, v(4, 2)] });
      if (url.endsWith('/knowledge/versions/5/changes'))
        return Response.json({
          version: { ...v(5, 1), origin: 'analysis-1', status: 'candidate', decisions: [] },
          previous: 4,
          sources: [],
          reached: [{ kind: 'term', id: 'NPU', label: 'NPU', how: 'added', through: '' }],
        });
      if (url.endsWith('/knowledge/pages?version=5')) {
        return knowledgePage({
          version: { ...v(5, 1), status: 'candidate' },
          snapshot: { ...snapshot, version: 5, tables: [sales], joins: [], terms: [] },
        });
      }
      return knowledgePage({ version: v(4, 2), snapshot });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <KnowledgeView projectId="p1" mode="tables" canEdit />
    </QueryClientProvider>,
  );
  await user.click(await screen.findByRole('button', { name: /^버전 고르기/ }));
  await user.click(await screen.findByRole('button', { name: /^지식 v5 · 후보 · 검토 대기/ }));
  expect(await screen.findByText('후보 · 검토 대기')).toBeInTheDocument();
  expect(screen.getByText('지금 지식 v4에 적용하면 바뀌는 것입니다')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '적용' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: '버리기' })).toBeInTheDocument();
  expect(
    screen
      .getAllByRole('status')
      .some((s) => s.textContent?.includes('후보 지식 v5을 보고 있습니다')),
  ).toBe(true);
});

test('a search finds terms, metrics, tables and columns, and each opens where it lives', async () => {
  const user = userEvent.setup();
  renderView('graph');
  const box = await screen.findByRole('searchbox');
  await user.type(box, '하늘별');
  expect(
    within(inspector()).getByRole('heading', { name: "'하늘별' 찾은 것 1" }),
  ).toBeInTheDocument();
  expect(within(inspector()).getByRole('button', { name: /#하늘별/ })).toBeInTheDocument();

  await user.clear(box);
  await user.type(box, '매출');
  const results = within(inspector());
  expect(results.getByRole('heading', { name: /지표/ })).toBeInTheDocument();
  expect(results.getByRole('heading', { name: /테이블/ })).toBeInTheDocument();
  const metrics = results.getByRole('heading', { name: /지표/ }).closest('section')!;
  await user.click(within(metrics as HTMLElement).getByRole('button'));
  // The metric opens on its table.
  expect(within(inspector()).getByRole('heading', { name: /매출내역/ })).toBeInTheDocument();
});

test('a count opened lights what it counts on the map, and says so', async () => {
  const user = userEvent.setup();
  renderView('graph');
  await user.click(await screen.findByRole('button', { name: '테이블 2' }));
  expect(screen.getByRole('status')).toHaveTextContent('테이블 2개를 밝혔습니다');
  await user.click(screen.getByRole('button', { name: '밝힌 것 지우기' }));
  expect(screen.queryByRole('status')).toBeNull();
});

test('an analysis without published knowledge shows live progress until the graph arrives', async () => {
  let ready = false;
  let graphStatus = 404;
  let releaseGraph!: () => void;
  const graphReady = new Promise<void>((resolve) => {
    releaseGraph = resolve;
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url.includes('/knowledge/project-graph')) {
        await graphReady;
        return Response.json({ detail: 'Graph unavailable' }, { status: graphStatus });
      }
      if (url.endsWith('/knowledge/pages')) {
        return ready
          ? knowledgePage({ version: { version: 4 }, snapshot })
          : Response.json({ detail: 'No knowledge yet' }, { status: 404 });
      }
      return sideKnowledge(url) ?? Response.json({ versions: [], documents: [], changes: [] });
    }),
  );
  const client = new QueryClient();
  const running: AnalysisRun = {
    id: 'r1',
    source_id: 's1',
    status: 'running',
    stage: 'interpret',
    budget_bytes: 0,
    scanned_bytes: 0,
    table_count: 17,
    profiled_done: 17,
    interpreted_done: 8,
    tables: [],
    relationships: {},
    interpreted: 0,
    metrics: 0,
    knowledge_version: null,
    started_at: '',
    finished_at: null,
    error: '',
  };
  render(
    <QueryClientProvider client={client}>
      <KnowledgeView projectId="p1" mode="graph" running={running} />
    </QueryClientProvider>,
  );
  // A completed empty read can replace the loading element. Check the current
  // document on each side of that transition, before publishing the graph.
  const expectProgress = () => {
    expect(screen.getByText('분석 중 · 의미 해석 8/17')).toBeInTheDocument();
    expect(screen.getByText('지식을 연결하고 있습니다')).toBeInTheDocument();
  };
  expectProgress();
  await waitFor(() => {
    expect(client.getQueryData(keys.knowledge.active('p1'))).toBeNull();
    expectProgress();
  });
  const graph = { queryKey: keys.projectGraph('p1') };
  releaseGraph();
  await waitFor(() => {
    expect(client.isFetching(graph)).toBe(0);
    expectProgress();
    expect(screen.queryByRole('alert')).toBeNull();
  });
  graphStatus = 500;
  await client.invalidateQueries(graph);
  expect(await screen.findByRole('alert')).toBeInTheDocument();
  graphStatus = 404;
  await client.invalidateQueries(graph);
  await waitFor(expectProgress);
  ready = true;
  await client.invalidateQueries({ queryKey: keys.knowledge.active('p1') });
  expect(await screen.findByRole('button', { name: /^지표 \d+/ })).toBeInTheDocument();
  expect(screen.queryByText('지식을 연결하고 있습니다')).not.toBeInTheDocument();
});

test('knowledge not applied yet is empty; knowledge that failed to load says it failed', async () => {
  const user = userEvent.setup();
  let status = 404;
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async (url: string) =>
        sideKnowledge(url) ??
        (url.split('?')[0].endsWith('/documents')
          ? Response.json({ documents: [] })
          : status === 200
            ? knowledgePage({
                version: { version: 4, applied: 'approved', created_at: '2026-09-24T00:00:00Z' },
                snapshot,
              })
            : Response.json({ detail: `status ${status}` }, { status })),
    ),
  );
  const { unmount } = render(
    <QueryClientProvider client={new QueryClient()}>
      <KnowledgeView projectId="p1" mode="tables" />
    </QueryClientProvider>,
  );
  expect(await screen.findByText(/지식이 적용되면 여기에 지도가/)).toBeInTheDocument();
  expect(screen.queryByRole('alert')).toBeNull();
  unmount();

  status = 500;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <KnowledgeView projectId="p1" mode="tables" />
    </QueryClientProvider>,
  );
  const failed = await screen.findByRole('alert');
  expect(failed).toHaveTextContent('status 500');
  status = 200;
  await user.click(within(failed).getByRole('button', { name: '다시 시도' }));
  expect(await screen.findByRole('button', { name: /^지표 \d+/ })).toBeInTheDocument();
});

test('a metric whose last check the engine turned away says its verdict is held, and why', async () => {
  const user = userEvent.setup();
  const held = { ...metric, unverified: 'TOO_MANY_REQUESTS: Rate exceeded' };
  renderView('tables', { ...snapshot, metrics: [held] });
  await user.click(await screen.findByRole('button', { name: '매출내역 · 사건' }));
  await user.click(within(inspector()).getByRole('tab', { name: /지표/ }));
  await user.click(within(inspector()).getByRole('button', { name: /^매출/, expanded: false }));

  expect(
    within(inspector()).getByText(/이전 판정을 유지합니다: TOO_MANY_REQUESTS: Rate exceeded/),
  ).toBeInTheDocument();
});

test('a metric left invalid by a check the engine turned away says it in the reader language', async () => {
  const user = userEvent.setup();
  const invalid = {
    ...metric,
    status: 'invalid' as const,
    problems: ['verify.unverified: TOO_MANY_REQUESTS'],
    unverified: 'TOO_MANY_REQUESTS',
  };
  renderView('tables', { ...snapshot, metrics: [invalid] });
  await user.click(await screen.findByRole('button', { name: '매출내역 · 사건' }));
  await user.click(within(inspector()).getByRole('tab', { name: /지표/ }));
  await user.click(within(inspector()).getByRole('button', { name: /^매출/, expanded: false }));

  expect(
    within(inspector()).getByText(
      '사용 안 함: 일시 오류(엔진 부하)로 확인하지 못함: TOO_MANY_REQUESTS',
    ),
  ).toBeInTheDocument();
});

test('known empty knowledge stays empty during background invalidation and can later fill', async () => {
  let ready = false;
  let unblock: (() => void) | undefined;
  let reads = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      reads++;
      if (reads > 1)
        await new Promise<void>((resolve) => {
          unblock = resolve;
        });
      return ready
        ? knowledgePage({ version: { version: 4 }, snapshot })
        : Response.json({ detail: 'No knowledge yet' }, { status: 404 });
    }),
  );
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  function CardState() {
    const read = useKnowledge('empty-state');
    return (
      <output data-testid="card-state" data-loading={read.isPending}>
        {read.data === null ? 'empty' : read.data ? 'ready' : 'unsettled'}
      </output>
    );
  }
  render(
    <QueryClientProvider client={client}>
      <CardState />
    </QueryClientProvider>,
  );
  const state = screen.getByTestId('card-state');
  await waitFor(() => expect(state).toHaveTextContent('empty'));
  act(() => {
    void client.invalidateQueries({ queryKey: keys.knowledge.active('empty-state') });
  });
  await waitFor(() => expect(reads).toBe(2));
  expect(state).toHaveAttribute('data-loading', 'false');
  expect(state).toHaveTextContent('empty');
  ready = true;
  await act(async () => unblock?.());
  await waitFor(() => expect(state).toHaveTextContent('ready'));
});

const translatedForm = (label: string, description = '') => ({
  label,
  description,
  synonyms: [],
  origin: 'generated' as const,
  basis: 'test',
  needs_review: false,
});

const translatedSnapshot: KnowledgeSnapshot = {
  ...snapshot,
  tables: [
    {
      ...sales,
      i18n: { en: translatedForm('Sales') },
      columns: sales.columns.map((c) => ({
        ...c,
        i18n: {
          en: translatedForm(
            c.name === 'country_cd' ? 'Country code' : c.name,
            'Translated column meaning',
          ),
        },
      })),
    },
    {
      ...country,
      i18n: { en: translatedForm('Country') },
      columns: [
        {
          ...country.columns[0],
          i18n: { en: translatedForm('Two-letter code', 'Translated key meaning') },
        },
      ],
    },
  ],
  concepts: [
    { ...snapshot.concepts![0], i18n: { en: translatedForm('Country') } },
    {
      name: 'region',
      label: '지역',
      source: 'document:d',
      synonyms: [],
      identifiers: [],
      bindings: [],
      key_size: 0,
      problems: [],
      i18n: { en: translatedForm('Region') },
    },
  ],
  concept_relations: [
    {
      id: 'country_region',
      subject: 'country',
      object: 'region',
      table: sales.id,
      columns: ['country_cd'],
      label: '국가의 지역',
      join: 'j1',
      coverage: 1,
      i18n: { en: translatedForm('Country region') },
    },
  ],
  relation_types: [
    {
      name: 'belongs_to',
      label: '속한다',
      description: '',
      domain: 'country',
      range: 'region',
      source: 'document:d',
      i18n: { en: translatedForm('Belongs to') },
    },
  ],
};

test('concept columns and both kinds of relation use the selected language, including after switching', async () => {
  const user = userEvent.setup();
  await i18n.changeLanguage('en');
  try {
    renderView('graph', translatedSnapshot);
    const concept = await screen.findByRole('button', { name: 'Concept Country' });
    await user.click(concept);
    expect(screen.getByText('Country region')).toBeInTheDocument();
    expect(screen.getByText('Belongs to')).toBeInTheDocument();
    expect(screen.queryByText('국가의 지역')).not.toBeInTheDocument();
    await user.click(concept);
    const map = screen.getByRole('group', { name: 'Country: the tables and columns that hold it' });
    const column = within(map).getByRole('button', { name: 'Country code country_cd' });
    expect(column.querySelector('title')).toHaveTextContent(
      'Country code · country_cd · Translated column meaning',
    );
    expect(within(map).getByRole('button', { name: 'Two-letter code cd' })).toBeInTheDocument();
    await act(() => i18n.changeLanguage('ko'));
    expect(screen.getByRole('button', { name: '국가코드 country_cd' })).toBeInTheDocument();
    expect(screen.getByText('국가의 지역')).toBeInTheDocument();
    await act(() => i18n.changeLanguage('en'));
    expect(screen.getByRole('button', { name: 'Country code country_cd' })).toBeInTheDocument();
    expect(screen.getByText('Belongs to')).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: /Tables/ }));
    expect(
      within(screen.getByRole('tabpanel')).getByRole('button', {
        name: /Country code\s*country_cd/,
      }),
    ).toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});

test('table drill localizes centre and neighbour columns and highlights a translated search', async () => {
  const user = userEvent.setup();
  await i18n.changeLanguage('en');
  try {
    renderView('tables', translatedSnapshot);
    const card = await screen.findByRole('button', { name: /^Sales ·/ });
    await user.click(card);
    await user.click(card);
    const map = screen.getByRole('group', { name: 'Sales: columns and links' });
    const column = within(map).getByRole('button', { name: 'Country code country_cd' });
    const neighbour = within(map).getByRole('button', { name: 'Two-letter code cd' });
    expect(neighbour.querySelector('title')).toHaveTextContent('Translated key meaning');
    await user.type(screen.getByRole('searchbox'), 'Country code');
    expect(column).toHaveClass('match');
    expect(within(map).queryByText('국가코드')).not.toBeInTheDocument();
  } finally {
    await act(() => i18n.changeLanguage('ko'));
  }
});
