import { render, screen, within } from '@testing-library/react';
import { expect, test } from 'vitest';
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
  compare: nothing,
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

test('the same tool called again right after itself is one step, with how many times', () => {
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
  const steps = screen.getAllByRole('listitem').filter((li) => li.closest('.agent-turn'));
  expect(steps.map((li) => li.textContent)).toEqual([
    '관련 지표 찾기2회1.0s',
    '지표 정의 확인0.5s',
    '관련 지표 찾기0.5s',
    '데이터 설명 자료 확인0.5s',
  ]);
  expect(steps.map((li) => li.dataset.state)).toEqual([
    'completed',
    'completed',
    'failed',
    'completed',
  ]);
});
