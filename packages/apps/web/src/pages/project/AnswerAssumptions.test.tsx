import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, test } from 'vitest';
import i18n from '../../i18n';
import type { Note } from '../../lib/notes';
import type { Answer } from '../../lib/questions';
import { AnswerAssumptions } from './AnswerAssumptions';

afterEach(async () => {
  cleanup();
  await i18n.changeLanguage('ko');
});

// Made-up schema: a grade column on a made-up review table.
const assumed: Note = {
  code: 'told.assumed',
  params: { assumption: "'A' → 4, 'B' → 3, 'C' → 2", term: '평균 등급 점수' },
  text: '이번 분석의 가정',
};
const readAs: Note = {
  code: 'word.read_as',
  params: { word: '미답변', meaning: '답변일이 비어 있는 리뷰' },
  text: '다음과 같이 읽었습니다',
};
const readBy: Note = {
  code: 'word.read_by',
  params: { word: '우수 매장', meaning: '«우수 매장은 평점 4점 이상» 평점이 4 이상인 매장' },
  text: '다음과 같이 읽었습니다',
};
const leftOut: Note = {
  code: 'answer.figure_left_out',
  params: { figure: '평균 등급 점수', needs: '등급마다 셀 점수' },
  text: '계산하지 않았습니다',
};

function answer(notes: Note[]): Answer {
  return {
    question: '리뷰 수와 평균 등급 점수',
    status: 'answered',
    engine: 'queryspec',
    spec: null,
    sql: 'SELECT COUNT(*) AS reviews FROM fixture_reviews',
    columns: ['리뷰 수'],
    column_types: ['bigint'],
    rows: [['12']],
    notes,
    message: '',
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
}

test('an agreed assumption and a figure left out are shown beside the figures', async () => {
  await i18n.changeLanguage('en');
  const { container } = render(<AnswerAssumptions answer={answer([assumed, leftOut])} />);
  const [shown, out] = [...container.querySelectorAll('.answer-assumption')];
  expect(shown).toHaveTextContent("This analysis's assumption: 'A' → 4, 'B' → 3, 'C' → 2");
  expect(shown).toHaveTextContent('not saved to the knowledge');
  expect(out).toHaveClass('answer-left-out');
  expect(out).toHaveTextContent("'평균 등급 점수' was not calculated. It needs: 등급마다 셀 점수");
  expect(container.textContent).not.toContain('—');
});

test('each language says both notes', async () => {
  for (const [language, said] of [
    ['ko', '이번 분석의 가정'],
    ['ja', 'この分析の仮定'],
  ]) {
    await i18n.changeLanguage(language);
    const { container } = render(<AnswerAssumptions answer={answer([assumed, leftOut])} />);
    expect(container).toHaveTextContent(said);
    expect(container.querySelector('.answer-left-out')?.textContent).toMatch(/평균 등급 점수/);
    cleanup();
  }
});

test('a word read by what the documents or the data say is shown beside the figures', async () => {
  for (const [language, said] of [
    ['ko', "'우수 매장'은(는) 자료나 대화에 있는 말을 근거로 다음과 같이 읽었습니다: «우수 매장은"],
    ['en', "'우수 매장' was read by what the documents, the data or this conversation say: «"],
    ['ja', "'우수 매장' は資料や会話にある言葉を根拠に、次のように読みました: «"],
  ]) {
    await i18n.changeLanguage(language);
    const { container } = render(<AnswerAssumptions answer={answer([readBy, readAs])} />);
    const [shown, ...others] = [...container.querySelectorAll('.answer-assumption')];
    expect(shown).toHaveTextContent(said);
    expect(shown.querySelectorAll('p')).toHaveLength(2);
    expect(others).toEqual([]);
    expect(container.textContent).not.toContain('—');
    cleanup();
  }
});

test('a word read by a guess and not asked back is shown beside the figures', async () => {
  for (const [language, said] of [
    [
      'ko',
      "'미답변'은(는) 지식에 정의된 말이 아니어서 다음과 같이 읽었습니다: 답변일이 비어 있는 리뷰",
    ],
    ['en', "'미답변' is not defined in the knowledge, so it was read as: 답변일이 비어 있는 리뷰"],
    ['ja', "'미답변' は知識に定義がないため、次のように読みました: 답변일이 비어 있는 리뷰"],
  ]) {
    await i18n.changeLanguage(language);
    const { container } = render(<AnswerAssumptions answer={answer([readAs])} />);
    const [shown, ...others] = [...container.querySelectorAll('.answer-assumption')];
    expect(shown).toHaveTextContent(said);
    expect(others).toEqual([]);
    cleanup();
  }
});

test('an answer resting on nothing unsaid shows neither', () => {
  const { container } = render(<AnswerAssumptions answer={answer([])} />);
  expect(container.querySelector('.answer-assumption')).toBeNull();
});
