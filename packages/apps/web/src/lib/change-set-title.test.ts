import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { changeSetTitle } from './server-messages';

afterEach(async () => {
  await i18n.changeLanguage('ko');
});

test("a change set's title code wrote is read in the reader's language; a person's as written", async () => {
  await i18n.changeLanguage('en');
  expect(changeSetTitle('대화에서 배운 용어: 활성 사용자')).toBe(
    'Term learned in a conversation: 활성 사용자',
  );
  expect(changeSetTitle('변경 3개')).toBe('3 changes');
  expect(changeSetTitle('고객 · DB 연결')).toBe('고객 · DB connection');
  expect(changeSetTitle('7월 매출 기준 정리')).toBe('7월 매출 기준 정리');
  await i18n.changeLanguage('ko');
  expect(changeSetTitle('변경 3개')).toBe('변경 3개');
});
