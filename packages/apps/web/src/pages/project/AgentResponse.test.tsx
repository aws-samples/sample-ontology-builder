import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn, PublishedAnswerSection } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import { AgentResponse } from './AgentResponse';
import type { DocumentReferenceSelection } from './document-references';

const question: Question = {
  id: 'q1',
  conversation_id: 'c1',
  question: '지난달 매출',
  status: 'running',
  asked_at: '2026-10-28T00:00:00Z',
  finished_at: null,
  answer: null,
  error: '',
  term_answer: null,
  knowledge_added: null,
  response_language: 'ko',
};
const turn: AgentTurn = {
  id: 'q1',
  conversation_id: 'c1',
  status: 'running',
  cancel_requested: false,
  created_at: question.asked_at,
  finished_at: null,
  model_id: 'claude',
  calls: [],
  question_ids: [],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  narration: [],
  progress: [],
};
const text = '지난달 매출을 전월과 비교하겠습니다.';
const preface = { sequence: 1, source: 'agent' as const, kind: 'preface', text };
const renderTurn = (next: Partial<AgentTurn>, q = question) => (
  <AgentResponse question={q} turn={{ ...turn, ...next }} />
);
afterEach(async () => {
  cleanup();
  vi.useRealTimers();
  await act(() => i18n.changeLanguage('ko'));
});

test('no event or elapsed time fabricates model text', () => {
  vi.useFakeTimers();
  const { container } = render(renderTurn({}));
  act(() => vi.advanceTimersByTime(60_000));
  expect(container.textContent).toBe('');
});

test('draft, preface, next draft and final answer share the same surface and keep earlier text', async () => {
  const { container, rerender } = render(renderTurn({ draft: text }));
  await waitFor(() => expect(container).toHaveTextContent(text));
  // Text is visible even before the lazy renderer arrives. Track stable word nodes once it does.
  await waitFor(() => expect(container.querySelector('.model-word')).not.toBeNull());
  const surface = container.querySelector('.agent-prose');
  const paragraph = container.querySelector('p');
  const first = container.querySelector('.model-word');
  rerender(renderTurn({ draft: '' }));
  expect(container).toHaveTextContent(text);
  rerender(renderTurn({ narration: [preface], draft: '' }));
  expect(container.querySelector('p')).toBe(paragraph);
  expect(container.querySelector('.model-word')).toBe(first);
  rerender(
    renderTurn({ narration: [preface], model_calls: 2, draft: '확인한 매출은 12원입니다.' }),
  );
  await waitFor(() => expect(container).toHaveTextContent('확인한 매출은 12원입니다.'));
  expect(container).toHaveTextContent(text);
  expect(container.querySelector('.model-word')).toBe(first);
  rerender(renderTurn({ narration: [preface], model_calls: 2, status: 'completed', draft: '' }));
  expect(container).toHaveTextContent('12원입니다.');
  const final: Question = {
    ...question,
    status: 'chat',
    answer: {
      question: question.question,
      status: 'chat',
      message: '확인한 매출은 12원입니다.',
      spec: null,
      sql: '',
      columns: [],
      rows: [],
      notes: [],
      clarification: null,
      knowledge_version: 1,
      elapsed_ms: {},
      scanned_bytes: 0,
    },
  };
  rerender(
    renderTurn({ narration: [preface], model_calls: 2, status: 'completed', draft: '' }, final),
  );
  expect(container.querySelector('.agent-prose')).toBe(surface);
  expect(container.querySelector('p')).toBe(paragraph);
  expect(container.querySelector('.model-word')).toBe(first);
  expect(container.querySelectorAll('p')).toHaveLength(2);
  expect(container.querySelector('.agent-response')).toBeNull();
});

test('keeps all accepted prefaces without duplicates, but never presents host templates as model prose', async () => {
  const narration = [
    preface,
    preface,
    { ...preface, sequence: 2, text: '비교 기준을 확인하겠습니다.' },
    { ...preface, sequence: 3, text: '추가 조회가 필요합니다.' },
    { ...preface, sequence: 4, source: 'host' as const, text: '고정 문구' },
  ];
  const { container } = render(renderTurn({ narration }));
  await waitFor(() => expect(container.querySelectorAll('p')).toHaveLength(3));
  expect(container).toHaveTextContent(text);
  expect(container.textContent).not.toContain('고정 문구');
});

test('revocation and cancellation clear prose immediately, including a held draft', async () => {
  const { container, rerender } = render(renderTurn({ draft: '제한된 값' }));
  await waitFor(() => expect(container).toHaveTextContent('제한된 값'));
  rerender(renderTurn({ withheld: 'access.narrowed' }));
  expect(container.textContent).toBe('');
  rerender(renderTurn({ draft: '', withheld: '' }));
  expect(container.textContent).toBe('');
  rerender(renderTurn({ draft: '새로 확인한 값' }));
  await waitFor(() => expect(container).toHaveTextContent('새로 확인한 값'));
  rerender(renderTurn({ cancel_requested: true }));
  expect(container.textContent).toBe('');
});

test.each(['before-clear', 'after-clear'])(
  'a complete preface consumes its last partial fragment (%s), but not a later response',
  async (order) => {
    const partial = '지난달 매출을';
    const { container, rerender } = render(renderTurn({ draft: partial }));
    await waitFor(() => expect(container).toHaveTextContent(partial));
    const first = container.querySelector('.model-word');
    if (order === 'after-clear') rerender(renderTurn({ draft: '' }));
    rerender(renderTurn({ narration: [preface], draft: order === 'before-clear' ? partial : '' }));
    expect(container.querySelectorAll('p')).toHaveLength(1);
    expect(container.textContent).toBe(text);
    expect(container.querySelector('.model-word')).toBe(first);
    rerender(renderTurn({ narration: [preface], draft: '' }));
    expect(container.textContent).toBe(text);
    rerender(renderTurn({ narration: [preface], model_calls: 2, draft: partial }));
    expect(container.querySelectorAll('p')).toHaveLength(2);
    expect(container.querySelectorAll('p')[1]).toHaveTextContent(partial);
  },
);

const section = (
  index: number,
  text: string,
  kind: PublishedAnswerSection['kinds'][number] = 'source',
): PublishedAnswerSection => ({
  id: `q1:section:${index}`,
  index,
  text,
  kinds: [kind],
  references: [{ id: `reference-${index}`, kind, document_id: 'admin-guide' }],
});

const completedQuestion = (message: string): Question => ({
  ...question,
  status: 'chat',
  answer: {
    question: question.question,
    status: 'chat',
    message,
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
});

test('completed result updates leave the body only after the final question arrives', async () => {
  const update = { ...preface, sequence: 2, text: '계산 결과의 기준을 확인하고 있습니다.' };
  const warning = { ...preface, sequence: 3, kind: 'warning', text: '일부 자료는 미확인입니다.' };
  const finding = { ...preface, sequence: 4, kind: 'finding', text: '확인된 기준은 건수입니다.' };
  const unknown = { ...preface, sequence: 5, kind: 'future-kind', text: '추가 원문 안내입니다.' };
  const narration = [preface, update, warning, finding, unknown];
  const draw = (status: AgentTurn['status'], q = question) => (
    <AgentResponse
      question={q}
      turn={{ ...turn, status, narration, draft: '최종 집계를 설명합니다.' }}
      mode="answer"
      prefaceThrough={1}
    />
  );
  const { container, rerender } = render(draw('running'));
  await waitFor(() => expect(container).toHaveTextContent(update.text));
  rerender(draw('waiting'));
  expect(container).toHaveTextContent(update.text);
  rerender(draw('completed'));
  expect(container).toHaveTextContent(update.text);
  rerender(draw('completed', completedQuestion('확인한 결제는 12건입니다.')));
  expect(container).not.toHaveTextContent(update.text);
  for (const line of [warning, finding, unknown]) expect(container).toHaveTextContent(line.text);
  expect(container).toHaveTextContent('확인한 결제는 12건입니다.');
  expect(narration[1]).toEqual(update);
});

test('a final answer identical to an archived update is still a final answer', async () => {
  const update = { ...preface, sequence: 2, text: '기준을 확인했습니다.' };
  const { container } = render(
    <AgentResponse
      question={completedQuestion(update.text)}
      turn={{ ...turn, status: 'completed', narration: [preface, update] }}
      mode="answer"
      prefaceThrough={1}
    />,
  );
  await waitFor(() => expect(container).toHaveTextContent(update.text));
  expect(container.querySelectorAll('p')).toHaveLength(1);
});

test.each(['warning', 'finding', 'future-kind'])(
  'a %s with the same words as an archived update remains in the answer',
  async (kind) => {
    const words = '일부 자료는 미확인입니다.';
    const update = { ...preface, sequence: 2, text: words };
    const kept = { ...update, sequence: 3, kind };
    const { container } = render(
      <AgentResponse
        question={completedQuestion('확인된 건수는 12건입니다.')}
        turn={{ ...turn, status: 'completed', narration: [preface, update, kept] }}
        mode="answer"
        prefaceThrough={1}
      />,
    );
    await waitFor(() => expect(container).toHaveTextContent(words));
    expect(container).toHaveTextContent('확인된 건수는 12건입니다.');
  },
);

test('complete sections arrive before done, append once, and keep their DOM on completion', async () => {
  const one = section(0, '허용된 네트워크 연결을 먼저 확인하세요.');
  const two = section(1, '다운로드 시간대와 **저장 공간**도 확인하세요.');
  const { container, rerender } = render(renderTurn({ narration: [preface] }));
  await waitFor(() => expect(container.querySelector('p')).toHaveTextContent(text));
  const prefaceNode = container.querySelector('p');
  rerender(renderTurn({ narration: [preface], published_sections: [one] }));
  await waitFor(() =>
    expect(container.querySelector('[data-answer-section] p')).toHaveTextContent(one.text),
  );
  const firstSection = container.querySelector('[data-answer-section]');
  const firstParagraph = firstSection?.querySelector('p');
  const firstWord = firstSection?.querySelector('.model-word-passage');
  expect(firstWord).not.toBeNull();
  expect(container.querySelector('.agent-prose')).toHaveAttribute('aria-busy', 'true');
  expect(container.querySelector('p')).toBe(prefaceNode);
  expect(container.querySelectorAll('.agent-answer-basis')).toHaveLength(1);
  rerender(renderTurn({ narration: [preface], published_sections: [{ ...one }, two] }));
  await waitFor(() => expect(container).toHaveTextContent('저장 공간'));
  expect(container.querySelectorAll('[data-answer-section]')).toHaveLength(2);
  expect(container.querySelector('[data-answer-section]')).toBe(firstSection);
  expect(firstSection?.querySelector('p')).toBe(firstParagraph);
  expect(firstSection?.querySelector('.model-word-passage')).toBe(firstWord);
  expect(container.querySelectorAll('.agent-answer-basis')).toHaveLength(1);
  expect(container).not.toHaveTextContent('reference-0');
  rerender(
    renderTurn(
      { status: 'completed', narration: [preface], published_sections: [one, two] },
      completedQuestion(
        `**자료 기준 · 미승인**\n${one.text}\n\n**자료 기준 · 미승인**\n${two.text}`,
      ),
    ),
  );
  expect(container.querySelector('[data-answer-section]')).toBe(firstSection);
  expect(firstSection?.querySelector('p')).toBe(firstParagraph);
  expect(firstSection?.querySelector('.model-word-passage')).toBe(firstWord);
  expect(container.querySelector('p')).toBe(prefaceNode);
  expect(container.querySelectorAll('p')).toHaveLength(3);
  expect(container.querySelector('.agent-prose')).not.toHaveAttribute('aria-busy');
  expect(container.querySelectorAll('.agent-answer-basis')).toHaveLength(1);
  expect(container.textContent?.match(/미승인/g)).toHaveLength(1);
});

test('basis metadata labels each contiguous group once without rewriting model prose', async () => {
  const { container } = render(
    renderTurn({
      published_sections: [
        section(0, '자료 기준이라는 표현도 원문에는 쓰여 있습니다.'),
        section(1, '관리자 가이드의 설명입니다.'),
        section(2, '프로젝트에서 승인한 기준입니다.', 'project'),
        section(3, '계산한 결과입니다.', 'calculation'),
      ],
    }),
  );
  await waitFor(() =>
    expect(container.querySelectorAll('[data-answer-section] p')).toHaveLength(4),
  );
  expect(
    [...container.querySelectorAll('.agent-answer-basis')].map((node) => node.textContent),
  ).toEqual(['자료 기준 · 미승인', '프로젝트 기준', '계산 결과']);
  expect(container).toHaveTextContent('자료 기준이라는 표현도 원문에는 쓰여 있습니다.');
});

test.each([
  { withheld: 'source.access' },
  { cancel_requested: true },
  { status: 'cancelled' as const },
  { status: 'failed' as const },
])('unsafe or stopped turn clears already published sections: %j', async (over) => {
  const published_sections = [section(0, '제한된 자료의 문단')];
  const { container, rerender } = render(renderTurn({ published_sections }));
  await waitFor(() => expect(container).toHaveTextContent('제한된 자료의 문단'));
  rerender(renderTurn({ published_sections, ...over }));
  expect(container.textContent).toBe('');
});

test('a language switch hides original sections and uses the translated final answer', async () => {
  const one = section(0, '허용된 네트워크를 확인하세요.');
  const { container, rerender } = render(
    renderTurn({ published_sections: [one], draft: '한국어 초안' }),
  );
  await waitFor(() => expect(container).toHaveTextContent(one.text));
  await act(() => i18n.changeLanguage('en'));
  expect(container.textContent).toBe('');
  rerender(
    renderTurn(
      { status: 'completed', published_sections: [one] },
      completedQuestion('Check the permitted network.'),
    ),
  );
  await waitFor(() => expect(container).toHaveTextContent('Check the permitted network.'));
  expect(container).not.toHaveTextContent(one.text);
  expect(container.querySelector('[data-answer-section]')).toBeNull();
});

test('completed historical sections render in place without replaying an arrival animation', async () => {
  const one = section(0, '허용된 네트워크를 확인하세요.');
  const { container } = render(
    renderTurn({ status: 'completed', published_sections: [one] }, completedQuestion(one.text)),
  );
  await waitFor(() => expect(container).toHaveTextContent(one.text));
  expect(container.querySelectorAll('[data-answer-section]')).toHaveLength(1);
  expect(container.querySelector('.agent-answer-section-arrived')).toBeNull();
  expect(container.querySelector('.model-word-passage')).toBeNull();
});

test('adding verified document buttons preserves existing paragraph and word nodes', async () => {
  const saved = section(0, '구매 요청의 승인 기준을 확인하세요.');
  const citations: DocumentReferenceSelection = {
    documents: [{ id: 'admin-guide', number: 2, name: 'Approval guide', quotes: [] }],
    selectedId: null,
    dialogId: 'source-popup',
    onSelect: vi.fn(),
  };
  const { container, rerender } = render(renderTurn({ published_sections: [saved] }));
  await waitFor(() => expect(container.querySelector('.model-word-passage')).not.toBeNull());
  const paragraph = container.querySelector('p');
  const word = container.querySelector('.model-word-passage');
  rerender(
    <AgentResponse
      question={question}
      turn={{ ...turn, published_sections: [saved] }}
      citations={citations}
    />,
  );
  expect(container.querySelector('p')).toBe(paragraph);
  expect(container.querySelector('.model-word-passage')).toBe(word);
  expect(container.querySelector('.agent-document-citation')).toHaveTextContent('[2]');
  await act(() => i18n.changeLanguage('en'));
  expect(container.querySelector('.agent-document-citation')).toBeNull();
});

test('a draft stopped at the first letters of its next sentence shows the sentences it finished', async () => {
  const { wholeWords } = await import('./AgentResponse');
  expect(wholeWords('지난달 결제 건수를 다시 확인하겠습니다.\n\n지')).toBe(
    '지난달 결제 건수를 다시 확인하겠습니다.',
  );
  expect(wholeWords('확인했습니다. 다음')).toBe('확인했습니다.');
  // Words within a sentence, and a first word alone, stream as they come.
  expect(wholeWords('제한된 값')).toBe('제한된 값');
  expect(wholeWords('확인했습니다. 다음 단계')).toBe('확인했습니다. 다음 단계');
  expect(wholeWords('지')).toBe('지');
});
