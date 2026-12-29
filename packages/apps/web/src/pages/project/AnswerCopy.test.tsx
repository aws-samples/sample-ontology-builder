import { act as flush, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { vi } from 'vitest';
import i18n from '../../i18n';
import type { AgentTurn } from '../../lib/agentChat';
import { copiedText } from '../../lib/copied-answer';
import type { Note } from '../../lib/notes';
import type { Answer, Question } from '../../lib/questions';
import { markdownReader } from '../../components/ModelMarkdown';
import { AgentExchange } from './AgentExchange';
import { AnswerCopy } from './AnswerCopy';
import { AnswerWordingProject } from './AnswerWording';
import type { Exchange } from './agent-thread';
import { answerTree, hasAnswer, type AnswerParts } from './answer-copy';
import type { SlotActions } from './AnswerSlot';

const note = (code: string, params: Note['params'] = {}, text = ''): Note => ({
  code,
  params,
  text,
});
const answer = (more: Partial<Answer>): Answer => ({
  question: '',
  status: 'answered',
  spec: null,
  sql: 'SELECT 1',
  columns: [],
  rows: [],
  notes: [],
  message: '',
  clarification: null,
  knowledge_version: 1,
  elapsed_ms: {},
  scanned_bytes: 0,
  ...more,
});
const question = (id: string, status: Question['status'], more: Partial<Answer>): Question => ({
  id,
  conversation_id: 'c',
  question: `${id}?`,
  asked_at: '2026-10-23T00:00:00Z',
  finished_at: '2026-10-23T00:00:10Z',
  status,
  error: '',
  term_answer: null,
  knowledge_added: null,
  answer: answer({ status: status as Answer['status'], ...more }),
});
const turn = (more: Partial<AgentTurn> = {}): AgentTurn => ({
  id: 'turn',
  conversation_id: 'c',
  status: 'completed',
  cancel_requested: false,
  created_at: '2026-10-23T00:00:00Z',
  finished_at: '2026-10-23T00:00:10Z',
  model_id: 'test',
  calls: [],
  question_ids: [],
  model_calls: 1,
  input_tokens: 0,
  output_tokens: 0,
  model_usd: 0,
  withheld: '',
  ...more,
});
const measures = (...labels: string[]) => ({
  measures: labels.map((label) => ({ metric: null, label, divide_by: null })),
  dimensions: [],
  period: { start: '2026-08-01', end: '2026-08-31' },
  reason: '',
});
const figure = (id: string, label: string, value: string, more: Partial<Answer> = {}) =>
  question(id, 'answered', {
    columns: [label],
    column_types: ['bigint'],
    rows: [[value]],
    spec: measures(label) as Answer['spec'],
    ...more,
  });
const said = (message: string, results: Question[] = [], more: Partial<Exchange> = {}) => ({
  question: question('turn', 'chat', { message, sql: '' }),
  turn: turn({ question_ids: results.map(({ id }) => id) }),
  results,
  ...more,
});
const whole = (exchange: Exchange): AnswerParts => ({
  exchanges: [exchange],
  results: [exchange.question, ...exchange.results],
});
const text = async (parts: AnswerParts, worded = (one: Question) => one) =>
  copiedText(answerTree(parts, worded, await markdownReader()));
afterEach(() => flush(() => i18n.changeLanguage('ko')));

test('the reply comes first, then its figure, then the period it was counted in', async () => {
  const exchange = said('8월 매출은 **1억 8,420만 원**입니다.', [
    figure('sales', '매출', '184203100'),
  ]);
  expect(await text(whole(exchange))).toBe(
    '8월 매출은 1억 8,420만 원입니다.\n\n매출: 184,203,100\n\n기간: 2026-08-01 ~ 2026-08-31',
  );
});

test.each([
  ['en', 'Period: 2026-08-01 ~ 2026-08-31', 'Sales: 97'],
  ['ja', '期間：2026-08-01 ~ 2026-08-31', 'Sales：97'],
])('its labels are the reader’s in %s', async (language, period, value) => {
  await i18n.changeLanguage(language);
  expect(await text(whole(said('97', [figure('s', 'Sales', '97')])))).toBe(
    `97\n\n${value}\n\n${period}`,
  );
});

test('several figures are lines with one basis; the same label is told apart by its question', async () => {
  const two = [figure('a', '가입자', '1284'), figure('b', '탈퇴자', '97')];
  expect(await text(whole(said('둘입니다.', two)))).toBe(
    '둘입니다.\n\n가입자: 1,284\n탈퇴자: 97\n\n기간: 2026-08-01 ~ 2026-08-31',
  );
  const same = [figure('서울', '주문', '5'), figure('부산', '주문', '7')];
  expect(await text(whole(said('둘입니다.', same)))).toBe(
    '둘입니다.\n\n서울?\n\n주문: 5\n\n부산?\n\n주문: 7\n\n기간: 2026-08-01 ~ 2026-08-31',
  );
});

test('a row of measures is a line each in a message and cells in a spreadsheet', async () => {
  const row = question('row', 'answered', {
    columns: ['비율', '주문'],
    column_types: ['double', 'bigint'],
    column_readings: ['percent', 'number'],
    rows: [['0.184', '-12480']],
    spec: measures('비율', '주문') as Answer['spec'],
  });
  const parts = whole(said('', [row]));
  expect(await text(parts)).toBe('비율: 18.4%\n주문: -12,480\n\n기간: 2026-08-01 ~ 2026-08-31');
});

test('what must be known to read a figure goes with it; how it was made stays behind', async () => {
  const counted = figure('a', '주문', '5', {
    notes: [
      note('answer.catalog_trimmed', {}, '카탈로그의 일부를 줄여 보냈습니다.'),
      note('period.covered_until', { start: '2026-08-01', newest: '2026-08-20' }),
      note('word.read_as', { word: '단골', meaning: '두 번 넘게 산 고객' }),
      note('answer.figure_left_out', { figure: '이익', needs: '원가' }),
    ],
  });
  const own = said('다섯 건입니다.', [
    { ...counted, applied_answer: { term: '활성 고객', meaning: '30일 안에 산 고객' } },
  ]);
  const copied = await text(whole(own));
  expect(copied.split('\n\n').at(-2)!.split('\n')).toEqual([
    '기간: 2026-08-01 ~ 2026-08-31',
    '데이터가 2026-08-20까지만 있어 2026-08-01~2026-08-20의 값입니다.',
    "'단골'은(는) 지식에 정의된 말이 아니어서 다음과 같이 읽었습니다: 두 번 넘게 산 고객",
    "'이익'은(는) 계산하지 않았습니다. 계산에 필요한 것: 원가",
  ]);
  expect(copied.endsWith('활성 고객: 30일 안에 산 고객')).toBe(true);
  expect(copied).not.toMatch(/카탈로그|SELECT/);
});

test.each([
  [
    [note('answer.truncated'), note('answer.rows_counted', { total: '12,345', limit: '2' })],
    '전체 12,345행 가운데 2행만 담았습니다.',
  ],
  [[note('answer.truncated_newest')], '가장 최근 2행만 담았습니다. 그 전의 행이 더 있습니다.'],
  [[note('answer.truncated')], '2행까지만 담았습니다. 전체는 이보다 많습니다.'],
])('a cut table says how many of its rows it holds', async (notes, line) => {
  const rows = question('rows', 'answered', {
    columns: ['매장'],
    rows: [['가'], ['나']],
    notes,
  });
  expect(await text(whole(said('', [rows])))).toBe(`매장\n가\n나\n\n${line}`);
});

test('without a reply the card’s own words are the answer: its reason, or why there is none', async () => {
  const plain = figure('plain', '주문', '5', { reason_shown: '결제일 기준입니다.' });
  expect(await text({ exchanges: [{ question: plain, results: [] }], results: [plain] })).toBe(
    '주문: 5\n\n결제일 기준입니다.\n\n기간: 2026-08-01 ~ 2026-08-31',
  );
  const refused = { ...question('no', 'not_answerable', {}), error: '임대료 자료가 없습니다.' };
  expect(await text({ exchanges: [{ question: refused, results: [] }], results: [refused] })).toBe(
    '임대료 자료가 없습니다.',
  );
  // A reply that says it is enough; the same refusal is not said twice.
  expect(await text(whole(said('임대료를 연결해 주세요.', [refused])))).toBe(
    '임대료를 연결해 주세요.',
  );
  const empty = question('none', 'answered', { columns: ['매장'], rows: [] });
  expect(await text(whole(said('', [empty])))).toBe(
    '선택한 조회 범위에서 일치하는 기록이 없습니다.',
  );
});

test('a reply drawn from documents names them where it cites them', async () => {
  const passage = (id: string, name: string) => ({
    document_id: id,
    document_name: name,
    text: 'quote',
    source_url: '',
    last_modified: '',
  });
  const evidence = [passage('d1', 'guide.docx'), passage('d2', 'faq.pdf')] as never;
  const from = (more: Partial<AgentTurn>) =>
    said('VIP는 200만 원부터입니다.', [], { turn: turn({ document_evidence: evidence, ...more }) });
  expect(await text(whole(from({})))).toBe(
    'VIP는 200만 원부터입니다.\n\n출처: guide.docx · faq.pdf',
  );
  const section = (id: string, words: string, document: string) => ({
    id,
    index: 0,
    text: words,
    kinds: ['source' as const],
    references: [{ id: document, kind: 'source' as const }],
  });
  const published_sections = [section('s1', '첫째.', 'd1'), section('s2', '- 둘째', 'd2')];
  expect(await text(whole(from({ published_sections })))).toBe(
    '첫째. [1]\n\n• 둘째\n\n[2]\n\n출처: [1] guide.docx · [2] faq.pdf',
  );
});

test('a translated reply is copied as it is read', async () => {
  const exchange = said('There are five.', [figure('a', '주문', '5')]);
  const worded = (one: Question) =>
    one.answer ? { ...one, answer: { ...one.answer, message: '다섯 건입니다.' } } : one;
  expect(await text(whole(exchange), worded)).toMatch(/^다섯 건입니다\./);
});

test('nothing is offered for what is asked back, stopped, failed, withheld or empty', () => {
  const asks = question('ask', 'needs_clarification', {});
  const none = (exchange: Exchange) => expect(hasAnswer(whole(exchange))).toBe(false);
  none(said('어느 기준으로 볼까요?', [asks]));
  none(said('어느 기준으로 볼까요?', [{ ...asks, status: 'clarified' }]));
  none(said(''));
  none(said('말', [], { turn: turn({ withheld: 'access' }) }));
  none(said('말', [], { turn: turn({ status: 'cancelled' }) }));
  none({ question: { ...question('f', 'failed', {}), answer: null }, results: [] });
  none(said('', [{ ...figure('a', '주문', '5'), withheld: 'access' } as Question]));
  expect(hasAnswer(whole(said('안녕하세요.')))).toBe(true);
  expect(hasAnswer(whole(said('', [figure('a', '주문', '5')])))).toBe(true);
});

const nothing = () => {};
const actions = Object.fromEntries(
  ['trace', 'untrace', 'openDesk', 'reply', 'remember', 'verify', 'openKnowledge', 'ask'].map(
    (name) => [name, nothing],
  ),
) as unknown as SlotActions;
const thread = (exchange: Exchange, more = {}) => (
  <AgentExchange
    exchange={exchange}
    replying={false}
    canEdit={false}
    suggestions={[]}
    snapshot={undefined}
    act={actions}
    {...more}
  />
);
const copy = () => screen.queryByRole('button', { name: '답변 복사' });

test('the button stands under a settled answer, before the line that says how it went', () => {
  const exchange = said('다섯 건입니다.', [figure('a', '주문', '5')]);
  const { rerender, container } = render(thread(exchange));
  const row = copy()!.closest<HTMLElement>('.current-stage-row')!;
  expect(row.lastElementChild).toHaveClass('current-stage-settled');
  expect(container.querySelector('.agent-exchange')!.lastElementChild).toContainElement(row);
  // A question answered without a turn has no such line; its button stands in the same place.
  const plain = figure('plain', '주문', '5');
  rerender(thread({ question: plain, results: [] }));
  expect(container.querySelector('.agent-exchange')!.lastElementChild).toContainElement(copy());
});

test('there is no button while it is answered, asked back, held or withheld', () => {
  const exchange = said('다섯 건입니다.', [figure('a', '주문', '5')]);
  const running = { ...exchange, turn: turn({ status: 'running', finished_at: null }) };
  const { rerender } = render(
    thread({ ...running, question: { ...exchange.question, status: 'running', answer: null } }),
  );
  expect(copy()).toBeNull();
  rerender(thread({ ...exchange, turn: turn({ status: 'waiting' }) }));
  expect(copy()).toBeNull();
  rerender(thread(exchange, { holdResults: true, ownsRequestProgress: true }));
  expect(copy()).toBeNull();
  rerender(thread({ ...exchange, question: { ...exchange.question, withheld: 'access' } }));
  expect(copy()).toBeNull();
  rerender(thread(exchange));
  expect(copy()).toBeInTheDocument();
});

/** What is said aloud: a live region, not a second `status` beside the finished line. */
const spoken = () => document.querySelector<HTMLElement>('.answer-copy [aria-live="polite"]')!;

test('it says what happened: copied once it is, and not copied when it is not', async () => {
  const user = userEvent.setup();
  const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
  vi.spyOn(navigator.clipboard, 'write').mockRejectedValue(new Error('no'));
  render(<AnswerCopy {...whole(said('다섯 건입니다.'))} />);
  await user.click(copy()!);
  expect(await within(spoken()).findByText('복사했습니다')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith('다섯 건입니다.');
  writeText.mockRejectedValue(new Error('denied'));
  await user.click(screen.getByRole('button'));
  await waitFor(() =>
    expect(spoken()).toHaveTextContent('복사하지 못했습니다. 글을 선택해 복사해 주세요.'),
  );
  expect(screen.getByRole('button')).toHaveAttribute('data-state', 'failed');
  vi.restoreAllMocks();
});

test('it waits for words still being translated, and copies those', async () => {
  const user = userEvent.setup();
  const exchange = said('There are five.');
  let answered!: (response: Response) => void;
  vi.stubGlobal(
    'fetch',
    vi.fn(() => new Promise<Response>((resolve) => (answered = resolve))),
  );
  const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
  vi.spyOn(navigator.clipboard, 'write').mockRejectedValue(new Error('no'));
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AnswerWordingProject.Provider value="p">{thread(exchange)}</AnswerWordingProject.Provider>
    </QueryClientProvider>,
  );
  await waitFor(() => expect(copy()).toBeDisabled());
  answered(
    Response.json({
      language: 'ko',
      original: { message: 'There are five.' },
      translated: { message: '다섯 건입니다.' },
    }),
  );
  await waitFor(() => expect(copy()).toBeEnabled());
  await user.click(copy()!);
  await waitFor(() => expect(writeText).toHaveBeenCalledWith('다섯 건입니다.'));
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

test('the copy keeps the membership warning with its result and omits internal retries', async () => {
  const rows = question('rows', 'answered', {
    columns: ['조', '상자'],
    rows: [
      ['가', '13'],
      ['나', '11'],
    ],
    notes: [
      note('membership.overlap', {}, '여러 소속에 포함될 수 있습니다.'),
      note('answer.retried_empty', {}, '내부 재시도'),
    ],
  });
  const value = await text(whole(said('', [rows])));
  expect(value).toContain('여러 소속');
  expect(value).not.toContain('내부 재시도');
});
