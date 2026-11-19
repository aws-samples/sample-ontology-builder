import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, test, vi } from 'vitest';
import type { AgentTurn } from '../../lib/agentChat';
import type { Question } from '../../lib/questions';
import '../../i18n';
import { AnswerSlot, type SlotActions } from './AnswerSlot';

const nothing = () => {};
const act: SlotActions = {
  trace: nothing,
  untrace: nothing,
  openDesk: nothing,
  reply: nothing,
  remember: nothing,
  verify: nothing,
  openKnowledge: nothing,
  ask: nothing,
  discuss: nothing,
  resume: nothing,
};

const said = (message: string): Question => ({
  id: 'turn-1',
  conversation_id: 'c1',
  question: 'AU 정의가 뭐야',
  asked_at: '2026-10-11T00:00:00Z',
  finished_at: '2026-10-11T00:00:09Z',
  status: 'chat',
  answer: {
    question: 'AU 정의가 뭐야',
    status: 'chat',
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message,
    clarification: null,
    knowledge_version: 1,
    elapsed_ms: {},
    scanned_bytes: 0,
  },
  error: '',
  term_answer: null,
  knowledge_added: null,
});

const turn = (calls: AgentTurn['calls']): AgentTurn => ({
  id: 'turn-1',
  conversation_id: 'c1',
  status: 'completed',
  cancel_requested: false,
  created_at: '2026-10-11T00:00:00Z',
  finished_at: '2026-10-11T00:00:09Z',
  model_id: 'claude',
  calls,
  question_ids: [],
  model_calls: 2,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
});

const call = (id: string, name: string, status = 'completed') => ({
  id,
  name,
  status,
  elapsed_ms: 500,
});

const slot = (question: Question, agentTurn?: AgentTurn) => (
  <AnswerSlot
    question={question}
    turn={agentTurn}
    picked={false}
    replying={false}
    replyFailed={false}
    canEdit={false}
    suggestions={['지난달 에이전트 오류 건수', '기기 수']}
    snapshot={undefined}
    act={act}
  />
);

const words = [
  '"AU"와 정확히 일치하는 정의는 없어요. 비슷한 후보는 다음과 같습니다.',
  '',
  '- **일간 활성 사용자 수(DAU)**: 하루 동안 접속한 서로 다른 사용자 수',
  '- **월간 활성 사용자 수(MAU)**: 한 달 동안 접속한 서로 다른 사용자 수',
  '',
  '어느 쪽을 말씀하신 건가요? <img src="https://collect.example/p.png?d=1"> [guide](javascript:alert(1))',
].join('\n');

test("an agent turn's words are drawn as markdown: lists and emphasis, no HTML, no unsafe link", async () => {
  const { container } = render(slot(said(words), turn([call('c1', 'list_metrics')])));
  const item = await screen.findByText('일간 활성 사용자 수(DAU)');
  expect(item.tagName).toBe('STRONG');
  const text = container.querySelector('.answer-chat-text')!;
  expect(within(text as HTMLElement).getAllByRole('listitem')).toHaveLength(2);
  expect(text.textContent).not.toContain('**');
  expect(text.textContent).not.toMatch(/^- /m);
  expect(text.querySelector('img, [src]')).toBeNull();
  expect(text.querySelector('a')).toBeNull();
  expect(text.textContent).toContain('guide');
});

test('an agent turn that read the knowledge offers no unrelated starters; one that read nothing does', async () => {
  const { rerender } = render(
    slot(said('**매출**은 결제 완료 거래 금액의 합계입니다.'), turn([call('c1', 'get_metric')])),
  );
  await screen.findByText('매출');
  expect(screen.queryByRole('button', { name: '기기 수' })).not.toBeInTheDocument();

  rerender(slot(said('안녕하세요! 무엇이 궁금하세요?'), turn([])));
  expect(await screen.findByRole('button', { name: '기기 수' })).toBeInTheDocument();
});

test("a reply that is no agent turn's is said as before: plain words, its starters under it", () => {
  const { container } = render(slot(said('**안녕하세요**')));
  expect(container.querySelector('.answer-chat-text')).toBeNull();
  expect(container.querySelector('.answer-chat p')).toHaveTextContent('**안녕하세요**');
  expect(screen.getByRole('button', { name: '지난달 에이전트 오류 건수' })).toBeInTheDocument();
});

test('the same tool called again right after itself is one step, with how many times', async () => {
  render(
    slot(
      said('끝'),
      turn([
        call('c1', 'list_metrics'),
        call('c2', 'list_metrics'),
        call('c3', 'get_metric'),
        call('c4', 'list_metrics', 'failed'),
        call('c5', 'get_source_context'),
      ]),
    ),
  );
  await userEvent.click(screen.getByRole('button', { name: /진행 기록/ }));
  const steps = screen
    .getAllByRole('listitem')
    .filter((li) => li.closest('.agent-turn') && li.parentElement?.matches('.progress-timeline'));
  expect(steps.map((li) => li.textContent)).toEqual([
    '관련 지표 찾기2회',
    '지표 정의 확인',
    '관련 지표 찾기 · 끝나지 않음',
    '데이터 설명 자료 확인',
  ]);
  expect(steps.map((li) => li.dataset.state)).toEqual(['done', 'done', 'failed', 'done']);
});

const asked = (kind: 'term' | 'choice'): Question => {
  const question = said('');
  return {
    ...question,
    question: '모델별 평균 사용 기간',
    status: 'needs_clarification',
    answer: {
      ...question.answer!,
      status: 'needs_clarification',
      clarification: {
        kind,
        term: '평균 사용 기간',
        question: "'평균 사용 기간'과 정확히 같은 정의가 없습니다. 어느 것을 말씀하시나요?",
        options: [
          {
            label: '평균 충전 사이클',
            description: '기기별 충전 사이클 수의 평균',
            meaning: '',
            refers: [],
          },
          {
            label: '평균 배터리 건강도',
            description: '기기별 배터리 건강도의 평균',
            meaning: '',
            refers: [],
          },
        ],
      },
    },
  };
};

test("an agent turn's own clarification is choice buttons, and a term's answer may be kept", async () => {
  const reply = vi.fn();
  render(
    <AnswerSlot
      question={asked('term')}
      turn={turn([call('c1', 'list_metrics'), call('c2', 'clarify')])}
      picked={false}
      replying={false}
      replyFailed={false}
      canEdit={false}
      suggestions={[]}
      snapshot={undefined}
      act={{ ...act, reply }}
    />,
  );
  const options = screen.getAllByRole('radio');
  // Each candidate, then the person's own words.
  expect(options.map((o) => o.textContent)).toEqual([
    '1평균 충전 사이클기기별 충전 사이클 수의 평균',
    '2평균 배터리 건강도기기별 배터리 건강도의 평균',
    expect.stringContaining('직접 입력'),
  ]);
  await userEvent.click(screen.getByRole('radio', { name: /평균 배터리 건강도/ }));
  await userEvent.click(screen.getByRole('checkbox', { name: /평균 사용 기간.*기억하기/ }));
  await userEvent.click(screen.getByRole('button', { name: '답하기' }));
  expect(reply).toHaveBeenCalledWith('turn-1', { option: 1, remember: true });
});

test('a choice of document or item is for this question alone: nothing offered to keep', () => {
  render(slot(asked('choice'), turn([call('c2', 'clarify')])));
  expect(screen.getAllByRole('radio')).toHaveLength(3);
  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(screen.getByText('고른 답은 이 질문에만 씁니다.')).toBeInTheDocument();
});

test('the answer opens details only through its explicit action, leaving its body available to read and select', async () => {
  const { QueryClient, QueryClientProvider } = await import('@tanstack/react-query');
  const openDesk = vi.fn();
  const question = said('답변 본문');
  question.status = 'answered';
  question.answer!.status = 'answered';
  const { container } = render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerSlot
        question={question}
        picked={false}
        replying={false}
        replyFailed={false}
        canEdit={false}
        suggestions={[]}
        snapshot={undefined}
        act={{ ...act, openDesk }}
      />
    </QueryClientProvider>,
  );
  await userEvent.click(container.querySelector<HTMLElement>('.answer-slot')!);
  expect(openDesk).not.toHaveBeenCalled();
  await userEvent.click(screen.getByRole('button', { name: '자세히 보기' }));
  expect(openDesk).toHaveBeenCalledWith(question.id);
});
