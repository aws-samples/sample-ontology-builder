import { expect, test } from 'vitest';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import { questionLabels } from './question-labels';

const a = `table_${'a'.repeat(32)}`;
const b = `table_${'b'.repeat(32)}`;
const table = (id = a, label = '구매 요청', state = '요청 상태'): TableKnowledge =>
  ({
    id,
    name: 'purchase_requests',
    label,
    columns: [
      { name: 'state', label: state },
      { name: 'meta.status', label: '상세 상태' },
    ],
  }) as TableKnowledge;
const snapshot = (tables = [table()]): KnowledgeSnapshot => ({ tables }) as KnowledgeSnapshot;

test('known table and column references use labels without changing the saved text', () => {
  const original = `구매 요청(${a})의 요청 상태(state)와 ${a}.meta.status를 확인합니다.`;
  const knowledge = snapshot();
  const before = JSON.stringify(knowledge);
  expect(questionLabels(original, knowledge)).toBe(
    '구매 요청의 요청 상태와 구매 요청 · 상세 상태를 확인합니다.',
  );
  expect(original).toContain(a);
  expect(JSON.stringify(knowledge)).toBe(before);
});

test('ordinary words, values, unknown columns and unknown table ids are not guessed', () => {
  const original = `The state is "state"; '${a}.unknown'; table_${'c'.repeat(32)}; ${a}_suffix`;
  expect(questionLabels(original, snapshot())).toBe(original);
  expect(questionLabels('(state) is a value', snapshot())).toBe('(state) is a value');
  expect(questionLabels('state is a value', snapshot(), a)).toBe('state is a value');
});

test('only delimited unqualified columns in an explicit table context are translated', () => {
  expect(questionLabels('상태(state), `meta.status`, state', snapshot(), a)).toBe(
    '상태(요청 상태), `상세 상태`, state',
  );
});

test('ambiguous unqualified columns stay as written while qualified references remain exact', () => {
  const knowledge = snapshot([table(), table(b, '배송', '배송 상태')]);
  const original = `${a}, ${b}, (state), ${b}.state`;
  expect(questionLabels(original, knowledge)).toBe('구매 요청, 배송, (state), 배송 · 배송 상태');
});

test('same labels across explicitly named tables can label a delimited shared column', () => {
  expect(questionLabels(`(state): ${a}, ${b}`, snapshot([table(), table(b, '반품')]))).toBe(
    '(요청 상태): 구매 요청, 반품',
  );
});

test('the existing language forms are used for both table and column labels', () => {
  const form = (label: string) => ({
    label,
    description: '',
    synonyms: [],
    origin: 'generated' as const,
    basis: '',
    needs_review: false,
  });
  const known = table();
  known.i18n = { en: form('Purchase requests') };
  known.columns[0].i18n = { en: form('Request state') };
  expect(questionLabels(`${a}: (state)`, snapshot([known]), a, 'en')).toBe(
    'Purchase requests: (Request state)',
  );
});

test('no snapshot means no display transformation', () => {
  const original = `${a}: (state)`;
  expect(questionLabels(original)).toBe(original);
});

test('inline labels omit source captions unless referenced table titles need disambiguation', () => {
  const first = { ...table(), source_name: '분석 원본' };
  expect(questionLabels(`구매 요청(${a})`, snapshot([first]))).toBe('구매 요청');
  const second = { ...table(b), source_name: '외부 원본' };
  expect(questionLabels(`${a}, ${b}`, snapshot([first, second]))).toBe(
    '구매 요청 · 분석 원본, 구매 요청 · 외부 원본',
  );
});
