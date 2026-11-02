import { expect, test } from 'vitest';
import type { KnowledgeSnapshot, TableKnowledge } from '../../lib/knowledge';
import { selectionSubject } from './selection-subject';

const table = (id: string, label: string): TableKnowledge =>
  ({ id, name: id, label, columns: [] }) as unknown as TableKnowledge;
const snapshot = (labels: string[]): KnowledgeSnapshot =>
  ({
    tables: labels.map((label, index) => table(`table_${String(index + 1).repeat(32)}`, label)),
  }) as KnowledgeSnapshot;
const catalog = snapshot([
  'LDG 기기 등록 현황',
  'BRV 단말(EU)',
  'BRV 단말(미국 리전)',
  'ALF 단말(EU)',
  'ALF 단말(US)',
]);

test('an explicitly named ledger uses its descriptive catalog title', () => {
  const question =
    '시리얼 해시가 Qx7mPa2c로 시작하는 기기의 공통 기기 원장(LDG 기기 등록 현황)에 있는 기록을 알려주세요.';
  expect(selectionSubject(question, catalog)).toBe('LDG 기기 등록 현황');
});

test('a question covering both regions names the service without inventing one region', () => {
  const question =
    '시리얼 해시가 Qx7mPa2c로 시작하는 기기의 BRV 단말 기록(EU와 US 전체)과 각 기록의 BRV 단말 상태를 알려주세요.';
  expect(selectionSubject(question, catalog)).toBe('BRV 단말');
});

test.each(['EU', 'US'])('a regional choice retains the exact ALF %s target', (region) => {
  const question = `시리얼 해시가 Qx7mPa2c로 시작하는 기기의 ALF 단말(${region}) 기록과 각 기록의 ALF 단말 상태를 알려주세요.`;
  expect(selectionSubject(question, catalog)).toBe(`ALF 단말(${region})`);
});

test('a longer exact target wins over a catalog title contained within it', () => {
  const question = '배송 기록(서부)에서 승인된 건을 확인합니다.';
  expect(selectionSubject(question, snapshot(['배송 기록', '배송 기록(서부)']))).toBe(
    '배송 기록(서부)',
  );
});

test('a missing or unrelated catalog keeps the full subject instead of a numeric reference', () => {
  const question = '선택한 리전의 상태 조건';
  expect(selectionSubject(question)).toBe(question);
  expect(selectionSubject(question, catalog)).toBe(question);
});

test('duplicate catalog labels do not pretend to identify one source', () => {
  const question = '승인된 배송 기록의 상태를 확인합니다.';
  expect(selectionSubject(question, snapshot(['배송 기록', '배송 기록']))).toBe(question);
});

test('an explicit unknown region is retained instead of broadening the subject to the service', () => {
  const question = 'ALF 단말(APAC)의 기록을 확인합니다.';
  const subject = selectionSubject(question, catalog);
  expect(subject).toContain('ALF 단말');
  expect(subject).toContain('APAC');
  expect(subject).not.toContain('EU');
  expect(subject).not.toContain('US');
});

test('one regional table alone does not establish a family label for a broader question', () => {
  const question = 'BRV 단말 기록(EU와 US 전체)을 확인합니다.';
  expect(selectionSubject(question, snapshot(['BRV 단말(EU)']))).toBe(question);
});

test('a generic catalog title does not erase an explicit qualifier in the question', () => {
  const question = 'ALF 단말(APAC)의 기록을 확인합니다.';
  const subject = selectionSubject(question, snapshot(['ALF 단말']));
  expect(subject).toContain('ALF 단말');
  expect(subject).toContain('APAC');
});
