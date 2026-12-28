import type { Page } from '@playwright/test';
import { routeRuntime } from './runtime';
import { agentChatOn, showcase } from './showcase';

const asked_at = '2026-09-28T10:00:00Z';
const finished_at = '2026-09-28T10:00:24Z';

export type Ask = {
  /** What the calculation asks back about. */
  question: string;
  term: string;
  words: string;
  kind?: 'term' | 'choice';
  options?: string[];
  status?: 'needs_clarification' | 'clarified';
};

/** Numbered points as a question back writes them, the last of them the table it leads to. */
export const POINTS = {
  ko: '"이탈 위험 지수"는 어떻게 계산하나요? 이 이름을 정의한 지표나 용어, 문서가 없으니 어떤 값으로 만들고 어떻게 합치는지 알려 주세요.\n1. 매장 ID: 매장 등록 번호(매장 표의 고유 키)로 읽겠습니다. 매장 코드는 겹치는 값이 있어 쓰지 않습니다. 맞나요?\n2. "해외 주문": 주문한 나라와 받는 나라가 다른 주문으로 읽겠습니다. 맞나요?\n3. 낼 표: 매장마다 한 줄이고, 컬럼은 매장 ID, 이탈 위험 지수, 지난 날수 차례입니다. 지수가 높은 순서로 위에서 10줄만 냅니다. 맞나요?',
  en: 'How is the "churn risk score" computed? No metric, term or document defines it, so please say which values it is built from and how they are combined.\n1. Store ID: I would read it as the store\'s registration number (the store table\'s own key), not the store code, which is not unique. Is that right?\n2. "International": I would read it as orders whose country of origin differs from the country they are sent to. Is that right?\n3. The table: one row per store, with columns Store ID, Churn risk score and Days since the last order, the highest score first and limited to the top 10 rows. Is that right?',
  ja: '「離反リスク指数」はどのように計算しますか? この名前を定義した指標や用語、文書がないため、どの値から作り、どう合わせるかを教えてください。\n1. 店舗ID: 店舗の登録番号(店舗テーブルの固有キー)と読みます。店舗コードは重なる値があるため使いません。よろしいですか?\n2. 「海外注文」: 注文した国と届け先の国が異なる注文と読みます。よろしいですか?\n3. 出す表: 店舗ごとに1行で、カラムは店舗ID、離反リスク指数、最後の注文からの日数の順です。指数の高い順に上から10行だけ出します。よろしいですか?',
};

/** A conversation whose one turn ends asking back, opened. */
export async function askedBack(
  page: Page,
  id: string,
  request: string,
  asks: Ask[],
  { agent = true } = {},
) {
  const shared = {
    conversation_id: 'c1',
    asked_at,
    finished_at,
    error: '',
    term_answer: null,
    knowledge_added: null,
    remembered: [],
  };
  const answer = {
    spec: null,
    sql: '',
    columns: [],
    rows: [],
    notes: [],
    message: '',
    clarification: null,
    scope_selection: null,
    knowledge_version: 12,
    elapsed_ms: {},
    scanned_bytes: 0,
  };
  const results = asks.map(({ question, term, words, kind = 'term', options = [], status }, i) => ({
    ...shared,
    id: `ask-${i + 1}`,
    ...(agent ? { agent_turn_id: 'turn-1' } : {}),
    question,
    status: status ?? 'needs_clarification',
    answer: {
      ...answer,
      question,
      status: 'needs_clarification',
      clarification: {
        kind,
        term,
        question: words,
        options: options.map((label) => ({ label, description: '', meaning: label, refers: [] })),
      },
    },
  }));
  const reply = {
    ...shared,
    id: 'turn-1',
    question: request,
    status: 'chat',
    parts: results.map((result) => result.id),
    answer: { ...answer, question: request, status: 'chat' },
  };
  const turn = {
    id: 'turn-1',
    conversation_id: 'c1',
    status: 'completed',
    cancel_requested: false,
    created_at: asked_at,
    finished_at,
    model_id: 'claude',
    calls: [{ id: 'call-1', name: 'ask', status: 'completed', elapsed_ms: 900 }],
    question_ids: results.map((result) => result.id),
    model_calls: 2,
    input_tokens: 0,
    output_tokens: 0,
    model_usd: 0,
    withheld: '',
    revision: 2,
  };
  await showcase(page, id);
  if (agent) await agentChatOn(page, id);
  await routeRuntime(page, (route) => route.abort());
  const at = (path: string) => `**/api/projects/${id}/chat/conversations${path}`;
  await page.route(at(''), (route) =>
    route.fulfill({
      json: {
        conversations: [
          { id: 'c1', title: request, created_at: asked_at, updated_at: finished_at },
        ],
      },
    }),
  );
  await page.route(at('/c1/questions'), (route) =>
    route.fulfill({ json: { questions: agent ? [reply, ...results] : results } }),
  );
  await page.route(at('/c1/turns'), (route) =>
    route.fulfill({ json: { turns: agent ? [turn] : [] } }),
  );
  await page.goto(`/projects/${id}?conversation=c1`);
}
