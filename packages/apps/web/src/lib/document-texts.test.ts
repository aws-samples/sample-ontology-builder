import { afterEach, expect, test } from 'vitest';
import i18n from '../i18n';
import { documentText, readingNote, type DocumentAnalysis } from './documents';

const form = (description: string) => ({
  label: '',
  description,
  synonyms: [],
  origin: 'generated' as const,
  basis: 'b',
  needs_review: false,
});
const analysis: Pick<DocumentAnalysis, 'texts' | 'document_texts' | 'page_words'> = {
  texts: { base: 'ko', languages: { ja: 'ready' } },
  page_words: { 'page/3/doubt/0': '주소가 흐림', 'page/3/summary': '1월 청구 요약' },
  document_texts: {
    'overview/type': { ja: form('AWS 請求書') },
    'page/3/doubt/0': { ja: form('住所がぼやけている') },
    'page/3/summary': { ja: form('1月の請求の要約') },
  },
};

afterEach(() => i18n.changeLanguage('ko'));

test('a document’s other words are said in the screen’s language where prepared', async () => {
  await i18n.changeLanguage('ja');
  expect(documentText(analysis, 'overview/type', 'AWS 청구서').description).toBe('AWS 請求書');
  expect(documentText(analysis, 'overview/purpose', '요금 청구').description).toBe('요금 청구');
  // A page read again since is said as it now is, not with the words before.
  expect(documentText(analysis, 'page/3/summary', '2월 청구 요약').description).toBe(
    '2월 청구 요약',
  );
  await i18n.changeLanguage('ko');
  expect(documentText(analysis, 'overview/type', 'AWS 청구서').description).toBe('AWS 청구서');
});

test('a reading’s issues: a page’s uncertainty as its page says it, a fixed message translated', async () => {
  await i18n.changeLanguage('ja');
  expect(readingNote(analysis, '3: 주소가 흐림')).toBe('3: 住所がぼやけている');
  expect(readingNote(analysis, '원문 근거가 맞지 않는 요약 항목을 제외했습니다.')).toBe(
    '原文の根拠と合わない要約項目を除外しました。',
  );
  expect(readingNote(analysis, '묶음 2: 응답 없음')).toBe('まとまり 2: 응답 없음');
  expect(readingNote(analysis, '7: 페이지 설명을 완료하지 못했습니다.')).toBe(
    '7: ページの説明を完了できませんでした。',
  );
  expect(readingNote(analysis, '어떤 문장')).toBe('어떤 문장');
});
