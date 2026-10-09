import { expect, test } from 'vitest';
import { checkReady, newCheck, referenceForSave } from './reference-form';

test('a question is enough for naming while an explicitly named reference keeps its title', () => {
  const draft = { title: '', question: '  지난달 매출은?  ', checks: [newCheck('status')] };
  expect(referenceForSave(draft, '기준 질문')).toMatchObject({
    title: '지난달 매출은?',
    question: '지난달 매출은?',
    suite: '기준 질문',
  });
  expect(referenceForSave({ ...draft, title: '회계팀 매출' }, '기준 질문').title).toBe(
    '회계팀 매출',
  );
});

test('an unentered numeric expectation is not silently treated as zero', () => {
  expect(checkReady(newCheck('number'))).toBe(false);
  expect(checkReady({ ...newCheck('number'), minimum: 0, maximum: 0 })).toBe(true);
  expect(checkReady({ ...newCheck('number'), minimum: 10, maximum: 3 })).toBe(false);
});

test('optional conditions survive preparing an edited reference for storage', () => {
  const check = {
    ...newCheck('sql_result'),
    value: 'SELECT amount FROM shop.sales',
    ordered: true,
    required: false,
  };
  const result = referenceForSave(
    {
      title: '매출',
      question: '매출은?',
      checks: [newCheck('status'), check],
      as_of: '2026-08-01',
      purpose: 'generalization',
      reference_source: 'existing_answer',
      notes: '환불 제외',
      replies: ['게임 A', ''],
      tables: ['shop.sales', ''],
      knowledge_refs: ['metric:revenue'],
    },
    '기준 질문',
  );
  expect(result.checks[1]).toEqual(check);
  expect(result).toMatchObject({
    as_of: '2026-08-01',
    purpose: 'generalization',
    reference_source: 'existing_answer',
    notes: '환불 제외',
    replies: ['게임 A'],
    tables: ['shop.sales'],
    knowledge_refs: ['metric:revenue'],
  });
});
