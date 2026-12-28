import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { changeSides } from './change-sides';
import { initialKnowledge, type Change, type KnowledgeSnapshot } from './knowledge';

const column = (name: string, label: string, more: object = {}) => ({
  name,
  label,
  description: '',
  synonyms: [],
  type: 'string',
  excludes_rows_when: null,
  excluded_rows: null,
  ...more,
});

function knowledge(): KnowledgeSnapshot {
  const snapshot = initialKnowledge('p');
  snapshot.tables = [
    {
      id: 'orders',
      name: 'orders',
      label: '주문',
      description: '주문 한 건이 한 행입니다.',
      source_id: 's',
      columns: [
        column('amount', '결제 금액', { description: '할인을 뺀 금액' }),
        column('status', '주문 상태'),
        column('kind', '주문 종류', { excludes_rows_when: 'test' }),
        column('member_id', '회원 번호'),
        column('device_id', '기기 번호'),
      ],
    },
  ] as unknown as KnowledgeSnapshot['tables'];
  snapshot.metrics = [
    {
      id: 'revenue',
      name: 'revenue',
      label: '매출',
      description: '받은 돈의 합',
      synonyms: [],
      table: 'orders',
      aggregation: 'sum',
      target_column: 'amount',
      filters: [],
      time_column: 'ordered_at',
      unknowns: [],
      status: 'valid',
      problems: [],
      proposed: null,
    },
  ];
  snapshot.terms = [
    { term: '단골', meaning: '세 번 넘게 산 손님', synonyms: ['단골손님'] },
  ] as unknown as KnowledgeSnapshot['terms'];
  snapshot.concepts = [
    { name: 'member', label: '회원', synonyms: [], bindings: [], identifiers: [] },
  ] as unknown as KnowledgeSnapshot['concepts'];
  return snapshot;
}
const sides = (change: Change) => changeSides(change, knowledge());
afterEach(() => i18n.changeLanguage('ko'));

test('a new word has nothing before it, a word already known shows the meaning it loses', () => {
  const added = (term: string) =>
    sides({
      kind: 'term.add',
      term: { term, meaning: '한 달에 두 번 산 손님', synonyms: [] },
    } as unknown as Change);
  expect(added('새손님')).toEqual({ about: '새손님', now: '', then: '한 달에 두 번 산 손님' });
  expect(added('단골').now).toContain('세 번 넘게 산 손님');
  expect(sides({ kind: 'term.update', term: '단골', meaning: '다섯 번 넘게 산 손님' })).toEqual({
    about: '단골',
    now: '세 번 넘게 산 손님',
    then: '다섯 번 넘게 산 손님',
  });
  expect(sides({ kind: 'term.remove', term: '단골' }).then).toBe('지식에서 뺍니다.');
});

test('a metric shows its whole calculation on both sides, not the name of the edited part', () => {
  expect(
    sides({
      kind: 'metric.update',
      metric: 'revenue',
      filters: [{ column: 'status', op: '=', value: '완료' }],
    } as Change),
  ).toEqual({
    about: '매출',
    now: '결제 금액 합계',
    then: '결제 금액 합계 · 주문 상태 = 완료',
  });
  // Only the period moves: both sides say which date they read.
  const moved = sides({ kind: 'metric.update', metric: 'revenue', time_column: 'paid_at' });
  expect(moved.now).toContain('ordered_at');
  expect(moved.then).toContain('paid_at');
  // Only the words move: the calculation, which stays, is not repeated on both sides.
  expect(
    sides({ kind: 'metric.update', metric: 'revenue', description: '환불을 뺀 돈의 합' }),
  ).toMatchObject({ now: '받은 돈의 합', then: '환불을 뺀 돈의 합' });
});

test('other names are compared as names, and none so far is said, not taken for no metric', () => {
  const named = (more: object) =>
    sides({ kind: 'metric.update', metric: 'revenue', synonyms: ['판매액'], ...more } as Change);
  expect(named({})).toEqual({ about: '매출', now: '다른 이름: 없음', then: '다른 이름: 판매액' });
  // With the calculation, both are read: nothing that is approved goes unsaid.
  const both = named({ aggregation: 'avg', description: '한 건에 받은 돈' });
  expect(both.now).toMatch(/합계.*받은 돈의 합.*다른 이름: 없음/);
  expect(both.then).toMatch(/평균.*한 건에 받은 돈.*다른 이름: 판매액/);
  expect(
    sides({ kind: 'concept.update', concept: 'member', label: '가입 회원', synonyms: ['고객'] }),
  ).toEqual({
    about: '회원',
    now: '회원 · 다른 이름: 없음',
    then: '가입 회원 · 다른 이름: 고객',
  });
  // A column's words with a rule on its values: told whole, not by its words alone.
  const column = sides({
    kind: 'column.update',
    table: 'orders',
    column: 'status',
    label: '진행 상태',
    no_value_marker: '-',
  });
  expect(column.now).toBeNull();
  expect(column.then).toMatch(/진행 상태.*-/);
});

test('a rule says in words which rows are counted before and after', async () => {
  const rule = (column: string, value: string | null) =>
    sides({ kind: 'exclusion.set', table: 'orders', column, value });
  expect(rule('status', '취소')).toMatchObject({
    now: '모든 행을 셉니다.',
    then: "주문 상태 값이 '취소'인 행을 모든 집계에서 뺍니다.",
  });
  expect(rule('kind', null)).toMatchObject({
    now: "주문 종류 값이 'test'인 행을 모든 집계에서 뺍니다.",
    then: '모든 행을 셉니다.',
  });
  const identity: Change = {
    kind: 'row_identity.add',
    table: 'orders',
    column: 'member_id',
    marker: '0',
    instead: 'device_id',
  };
  expect(sides(identity).then).toBe("회원 번호 값이 '0'인 행은 기기 번호 값으로 구분해 셉니다.");
  await i18n.changeLanguage('en');
  expect(rule('status', '취소').now).toBe('Every row is counted.');
});

test('a change with no side to compare is told as it is, never as if nothing were there', () => {
  expect(sides({ kind: 'metric.remove', metric: 'gone' }).now).toBeNull();
  expect(sides({ kind: 'concept.merge', concept: 'a', into: 'b' })).toMatchObject({
    now: null,
    then: expect.stringContaining('개념 합치기'),
  });
});
